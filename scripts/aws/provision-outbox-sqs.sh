#!/usr/bin/env bash
set -euo pipefail

queue_name="${OUTBOX_QUEUE_NAME:-internship-outbox-events}"
dlq_name="${OUTBOX_DLQ_NAME:-${queue_name}-dlq}"
region="${AWS_REGION:-ap-southeast-1}"
max_receive_count="${OUTBOX_SQS_MAX_RECEIVE_COUNT:-5}"

tmp_dir="$(mktemp -d)"
trap 'rm -rf "${tmp_dir}"' EXIT

require_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "$1 is required." >&2
    exit 1
  fi
}

require_command aws

dlq_attributes="${tmp_dir}/dlq-attributes.json"
cat >"${dlq_attributes}" <<'JSON'
{
  "SqsManagedSseEnabled": "true",
  "MessageRetentionPeriod": "1209600"
}
JSON

dlq_url="$(
  aws sqs create-queue \
    --queue-name "${dlq_name}" \
    --region "${region}" \
    --attributes "file://${dlq_attributes}" \
    --query QueueUrl \
    --output text
)"

dlq_arn="$(
  aws sqs get-queue-attributes \
    --queue-url "${dlq_url}" \
    --region "${region}" \
    --attribute-names QueueArn \
    --query 'Attributes.QueueArn' \
    --output text
)"

redrive_policy="$(
  printf '{"deadLetterTargetArn":"%s","maxReceiveCount":"%s"}' \
    "${dlq_arn}" \
    "${max_receive_count}"
)"

queue_attributes="${tmp_dir}/queue-attributes.json"
cat >"${queue_attributes}" <<JSON
{
  "SqsManagedSseEnabled": "true",
  "VisibilityTimeout": "60",
  "MessageRetentionPeriod": "345600",
  "ReceiveMessageWaitTimeSeconds": "20",
  "RedrivePolicy": "${redrive_policy//\"/\\\"}"
}
JSON

queue_url="$(
  aws sqs create-queue \
    --queue-name "${queue_name}" \
    --region "${region}" \
    --attributes "file://${queue_attributes}" \
    --query QueueUrl \
    --output text
)"

queue_arn="$(
  aws sqs get-queue-attributes \
    --queue-url "${queue_url}" \
    --region "${region}" \
    --attribute-names QueueArn \
    --query 'Attributes.QueueArn' \
    --output text
)"

aws sqs tag-queue \
  --queue-url "${queue_url}" \
  --region "${region}" \
  --tags Service=internship-platform Component=outbox >/dev/null

aws sqs tag-queue \
  --queue-url "${dlq_url}" \
  --region "${region}" \
  --tags Service=internship-platform Component=outbox-dlq >/dev/null

cat <<OUTPUT
OUTBOX_QUEUE_URL=${queue_url}
OUTBOX_QUEUE_ARN=${queue_arn}
OUTBOX_DLQ_URL=${dlq_url}
OUTBOX_DLQ_ARN=${dlq_arn}
OUTPUT
