[CmdletBinding()]
param(
  [string]$QueueName = $(if ($env:OUTBOX_QUEUE_NAME) { $env:OUTBOX_QUEUE_NAME } else { "internship-outbox-events" }),
  [string]$DlqName = $(if ($env:OUTBOX_DLQ_NAME) { $env:OUTBOX_DLQ_NAME } else { "$QueueName-dlq" }),
  [string]$Region = $(if ($env:AWS_REGION) { $env:AWS_REGION } else { "ap-southeast-1" }),
  [int]$MaxReceiveCount = $(if ($env:OUTBOX_SQS_MAX_RECEIVE_COUNT) { [int]$env:OUTBOX_SQS_MAX_RECEIVE_COUNT } else { 5 })
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if (-not (Get-Command aws -ErrorAction SilentlyContinue)) {
  throw "aws CLI is required."
}

function Invoke-AwsText {
  param(
    [Parameter(Mandatory = $true)]
    [string[]]$Arguments
  )

  $output = & aws @Arguments --output text
  if ($LASTEXITCODE -ne 0) {
    throw "aws $($Arguments -join ' ') failed with exit code $LASTEXITCODE"
  }
  return $output
}

$tmpFiles = @()
try {
  $dlqAttributesFile = New-TemporaryFile
  $tmpFiles += $dlqAttributesFile
  @{
    SqsManagedSseEnabled = "true"
    MessageRetentionPeriod = "1209600"
  } | ConvertTo-Json -Compress | Set-Content -LiteralPath $dlqAttributesFile -Encoding ascii

  $dlqUrl = Invoke-AwsText @(
    "sqs", "create-queue",
    "--queue-name", $DlqName,
    "--region", $Region,
    "--attributes", "file://$($dlqAttributesFile.FullName)",
    "--query", "QueueUrl"
  )

  $dlqArn = Invoke-AwsText @(
    "sqs", "get-queue-attributes",
    "--queue-url", $dlqUrl,
    "--region", $Region,
    "--attribute-names", "QueueArn",
    "--query", "Attributes.QueueArn"
  )

  $redrivePolicy = @{
    deadLetterTargetArn = $dlqArn
    maxReceiveCount = "$MaxReceiveCount"
  } | ConvertTo-Json -Compress

  $queueAttributesFile = New-TemporaryFile
  $tmpFiles += $queueAttributesFile
  @{
    SqsManagedSseEnabled = "true"
    VisibilityTimeout = "60"
    MessageRetentionPeriod = "345600"
    ReceiveMessageWaitTimeSeconds = "20"
    RedrivePolicy = $redrivePolicy
  } | ConvertTo-Json -Compress | Set-Content -LiteralPath $queueAttributesFile -Encoding ascii

  $queueUrl = Invoke-AwsText @(
    "sqs", "create-queue",
    "--queue-name", $QueueName,
    "--region", $Region,
    "--attributes", "file://$($queueAttributesFile.FullName)",
    "--query", "QueueUrl"
  )

  $queueArn = Invoke-AwsText @(
    "sqs", "get-queue-attributes",
    "--queue-url", $queueUrl,
    "--region", $Region,
    "--attribute-names", "QueueArn",
    "--query", "Attributes.QueueArn"
  )

  & aws sqs tag-queue `
    --queue-url $queueUrl `
    --region $Region `
    --tags Service=internship-platform Component=outbox | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "aws sqs tag-queue for $QueueName failed with exit code $LASTEXITCODE"
  }

  & aws sqs tag-queue `
    --queue-url $dlqUrl `
    --region $Region `
    --tags Service=internship-platform Component=outbox-dlq | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "aws sqs tag-queue for $DlqName failed with exit code $LASTEXITCODE"
  }

  "OUTBOX_QUEUE_URL=$queueUrl"
  "OUTBOX_QUEUE_ARN=$queueArn"
  "OUTBOX_DLQ_URL=$dlqUrl"
  "OUTBOX_DLQ_ARN=$dlqArn"
}
finally {
  foreach ($file in $tmpFiles) {
    Remove-Item -LiteralPath $file -Force -ErrorAction SilentlyContinue
  }
}
