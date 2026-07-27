[CmdletBinding()]
param(
    [ValidateSet("Staged", "GitDiff", "Filesystem", "GitHistory")]
    [string]$SecretsMode = "Staged",
    [switch]$SkipSecurityScans,
    [switch]$NoDockerFallback
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

function Get-EnvOrDefault {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [string]$Default
    )

    $value = [Environment]::GetEnvironmentVariable($Name)
    if ([string]::IsNullOrWhiteSpace($value)) {
        return $Default
    }

    return $value
}

$Images = @{
    Hadolint    = Get-EnvOrDefault -Name "HADOLINT_IMAGE" -Default "hadolint/hadolint:latest"
    ShellCheck  = Get-EnvOrDefault -Name "SHELLCHECK_IMAGE" -Default "koalaman/shellcheck:stable"
    Kubeconform = Get-EnvOrDefault -Name "KUBECONFORM_IMAGE" -Default "ghcr.io/yannh/kubeconform:latest"
    Actionlint  = Get-EnvOrDefault -Name "ACTIONLINT_IMAGE" -Default "rhysd/actionlint:latest"
    Trivy       = Get-EnvOrDefault -Name "TRIVY_IMAGE" -Default "aquasec/trivy:latest"
    Gitleaks    = Get-EnvOrDefault -Name "GITLEAKS_IMAGE" -Default "zricethezav/gitleaks:latest"
}

function Write-Step {
    param([Parameter(Mandatory = $true)][string]$Name)

    Write-Host ""
    Write-Host "==> $Name"
}

function Invoke-External {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$Arguments = @()
    )

    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE`: $FilePath $($Arguments -join ' ')"
    }
}

function Invoke-Tool {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Tool,
        [Parameter(Mandatory = $true)]
        [string]$Image,
        [string[]]$Arguments = @()
    )

    $command = Get-Command $Tool -ErrorAction SilentlyContinue
    if ($command) {
        Invoke-External -FilePath $command.Source -Arguments $Arguments
        return
    }

    if ($NoDockerFallback) {
        throw "$Tool is required. Install it or remove -NoDockerFallback."
    }

    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        throw "$Tool is required, and Docker is not available for fallback image $Image."
    }

    $dockerArgs = @(
        "run",
        "--rm",
        "-v",
        "${RepoRoot}:/repo:ro",
        "-w",
        "/repo",
        $Image
    ) + $Arguments

    Invoke-External -FilePath $docker.Source -Arguments $dockerArgs
}

function Invoke-ToolWithInput {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Tool,
        [Parameter(Mandatory = $true)]
        [string]$Image,
        [Parameter(Mandatory = $true)]
        [AllowEmptyString()]
        [string]$StandardInput,
        [string[]]$Arguments = @()
    )

    $command = Get-Command $Tool -ErrorAction SilentlyContinue
    if ($command) {
        $StandardInput | & $command.Source @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "Command failed with exit code $LASTEXITCODE`: $Tool $($Arguments -join ' ')"
        }
        return
    }

    if ($NoDockerFallback) {
        throw "$Tool is required. Install it or remove -NoDockerFallback."
    }

    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        throw "$Tool is required, and Docker is not available for fallback image $Image."
    }

    $dockerArgs = @(
        "run",
        "--rm",
        "-i",
        "-v",
        "${RepoRoot}:/repo:ro",
        "-w",
        "/repo",
        $Image
    ) + $Arguments

    $StandardInput | & $docker.Source @dockerArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code $LASTEXITCODE`: docker $($dockerArgs -join ' ')"
    }
}

function Invoke-Hadolint {
    param([string[]]$Arguments = @())

    $command = Get-Command hadolint -ErrorAction SilentlyContinue
    if ($command) {
        Invoke-External -FilePath $command.Source -Arguments $Arguments
        return
    }

    if ($NoDockerFallback) {
        throw "hadolint is required. Install it or remove -NoDockerFallback."
    }

    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        throw "hadolint is required, and Docker is not available for fallback image $($Images.Hadolint)."
    }

    $dockerArgs = @(
        "run",
        "--rm",
        "-v",
        "${RepoRoot}:/repo:ro",
        "-w",
        "/repo",
        $Images.Hadolint,
        "hadolint"
    ) + $Arguments

    Invoke-External -FilePath $docker.Source -Arguments $dockerArgs
}

function Invoke-Trivy {
    param([string[]]$Arguments = @())

    $command = Get-Command trivy -ErrorAction SilentlyContinue
    if ($command) {
        Invoke-External -FilePath $command.Source -Arguments $Arguments
        return
    }

    if ($NoDockerFallback) {
        throw "trivy is required. Install it or remove -NoDockerFallback."
    }

    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        throw "trivy is required, and Docker is not available for fallback image $($Images.Trivy)."
    }

    $dockerArgs = @(
        "run",
        "--rm",
        "-v",
        "${RepoRoot}:/repo:ro",
        "-v",
        "trivy-cache:/root/.cache/",
        "-w",
        "/repo",
        $Images.Trivy
    ) + $Arguments

    Invoke-External -FilePath $docker.Source -Arguments $dockerArgs
}

function Get-TrackedFiles {
    param([string[]]$Pathspecs)

    $git = Get-Command git -ErrorAction SilentlyContinue
    if (-not $git) {
        throw "git is required to discover tracked infra files."
    }

    $gitArgs = @("ls-files", "--") + $Pathspecs
    $files = @(& $git.Source @gitArgs)
    if ($LASTEXITCODE -ne 0) {
        throw "git ls-files failed for pathspecs: $($Pathspecs -join ', ')"
    }

    return $files | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
}

Write-Step "Dockerfile lint (Hadolint)"
$dockerfiles = @(Get-TrackedFiles -Pathspecs @("Dockerfile*", ":(glob)**/Dockerfile", ":(glob)**/Dockerfile.*", ":(glob)**/*.Dockerfile"))
if ($dockerfiles.Count -gt 0) {
    Invoke-Hadolint -Arguments $dockerfiles
}
else {
    Write-Host "No Dockerfiles found."
}

Write-Step "Shell scripts (ShellCheck)"
$shellScripts = @(Get-TrackedFiles -Pathspecs @(":(glob)**/*.sh"))
if ($shellScripts.Count -gt 0) {
    Invoke-Tool -Tool "shellcheck" -Image $Images.ShellCheck -Arguments $shellScripts
}
else {
    Write-Host "No shell scripts found."
}

Write-Step "Docker Compose config"
$dockerCommand = Get-Command docker -ErrorAction SilentlyContinue
if (-not $dockerCommand) {
    throw "docker is required for Docker Compose validation."
}
Invoke-External -FilePath $dockerCommand.Source -Arguments @("compose", "config", "-q")
if (Test-Path "docker-compose.observability.yml") {
    Invoke-External -FilePath $dockerCommand.Source -Arguments @(
        "compose",
        "-f",
        "docker-compose.yml",
        "-f",
        "docker-compose.observability.yml",
        "config",
        "-q"
    )
}

Write-Step "Kubernetes manifests (Kubeconform)"
$kubernetesFiles = @(
    Get-TrackedFiles -Pathspecs @(":(glob)k8s/**/*.yaml", ":(glob)k8s/**/*.yml") |
        Where-Object {
            $_ -notlike "k8s/cluster/*" -and
            $_ -notlike "k8s/platform/*" -and
            $_ -notlike "*-values.yaml" -and
            $_ -ne "k8s/app/secret.local.yaml"
        }
)

if ($kubernetesFiles.Count -gt 0) {
    Invoke-Tool -Tool "kubeconform" -Image $Images.Kubeconform -Arguments (@(
        "-strict",
        "-summary",
        "-ignore-missing-schemas"
    ) + $kubernetesFiles)
}
else {
    Write-Host "No Kubernetes manifests found."
}

Write-Step "Kustomize build"
$kustomizeDirs = @(
    Get-TrackedFiles -Pathspecs @(":(glob)**/kustomization.yaml", ":(glob)**/kustomization.yml") |
        ForEach-Object { Split-Path $_ -Parent } |
        Sort-Object -Unique
)

if ($kustomizeDirs.Count -gt 0) {
    foreach ($dir in $kustomizeDirs) {
        Write-Host "Validating kustomize build: $dir"
        $kubectl = Get-Command kubectl -ErrorAction SilentlyContinue
        $kustomize = Get-Command kustomize -ErrorAction SilentlyContinue

        if ($kubectl) {
            $manifest = @(& $kubectl.Source "kustomize" $dir)
            if ($LASTEXITCODE -ne 0) {
                throw "kubectl kustomize failed for $dir"
            }
        }
        elseif ($kustomize) {
            $manifest = @(& $kustomize.Source "build" $dir)
            if ($LASTEXITCODE -ne 0) {
                throw "kustomize build failed for $dir"
            }
        }
        else {
            throw "kubectl or kustomize is required to validate $dir."
        }

        Invoke-ToolWithInput `
            -Tool "kubeconform" `
            -Image $Images.Kubeconform `
            -StandardInput ($manifest -join [Environment]::NewLine) `
            -Arguments @("-strict", "-summary", "-ignore-missing-schemas", "-")
    }
}
else {
    Write-Host "No kustomization.yaml files found."
}

Write-Step "Helm charts"
$chartDirs = @(
    Get-TrackedFiles -Pathspecs @(":(glob)**/Chart.yaml") |
        ForEach-Object { Split-Path $_ -Parent }
)

if ($chartDirs.Count -gt 0) {
    $helm = Get-Command helm -ErrorAction SilentlyContinue
    if (-not $helm) {
        throw "helm is required to lint charts."
    }

    foreach ($dir in $chartDirs) {
        Invoke-External -FilePath $helm.Source -Arguments @("lint", $dir)
    }
}
else {
    Write-Host "No Helm charts found."
}

Write-Step "GitHub Actions workflows (actionlint)"
$workflowFiles = @(Get-TrackedFiles -Pathspecs @(":(glob).github/workflows/*.yml", ":(glob).github/workflows/*.yaml"))
if ($workflowFiles.Count -gt 0) {
    Invoke-Tool -Tool "actionlint" -Image $Images.Actionlint -Arguments (@("-color=false") + $workflowFiles)
}
else {
    Write-Host "No GitHub Actions workflows found."
}

if ($SkipSecurityScans) {
    Write-Step "Security scans"
    Write-Host "Skipped Trivy and Gitleaks."
}
else {
    Write-Step "Misconfiguration/security scan (Trivy)"
    $trivyArgs = @(
        "fs",
        "--scanners",
        "vuln,secret,misconfig",
        "--severity",
        "HIGH,CRITICAL",
        "--exit-code",
        "1",
        "--timeout",
        "10m",
        "--skip-dirs",
        ".git",
        "--skip-dirs",
        ".agents",
        "--skip-dirs",
        ".codex",
        "--skip-dirs",
        ".pytest_cache",
        "--skip-dirs",
        ".test_uploads",
        "--skip-dirs",
        ".venv",
        "--skip-dirs",
        "venv",
        "--skip-dirs",
        "backend/.venv",
        "--skip-dirs",
        "backend/backend",
        "--skip-dirs",
        "backend/uploads",
        "--skip-dirs",
        "chat-service/coverage",
        "--skip-dirs",
        "chat-service/node_modules",
        "--skip-dirs",
        "design-system",
        "--skip-dirs",
        "docs",
        "--skip-dirs",
        "frontend/dist",
        "--skip-dirs",
        "frontend/logs",
        "--skip-dirs",
        "frontend/node_modules",
        "--skip-dirs",
        "infra",
        "--skip-files",
        ".env",
        "--skip-files",
        "backend/.env",
        "--skip-files",
        "chat-service/.env",
        "--skip-files",
        "ai_internship_application_tracker_overview.pdf",
        "--skip-files",
        "ai_powered_internship_tracker_aws.pdf",
        "--skip-files",
        "app/secret.local.yaml",
        "--skip-files",
        "k8s/app/secret.local.yaml",
        "--skip-files",
        "repomix-output.xml",
        "--skip-files",
        "test.db"
    )
    $trivyTargets = @(
        "backend/requirements.txt",
        "Dockerfile.ai-service",
        "backend/Dockerfile",
        "chat-service/package-lock.json",
        "chat-service/Dockerfile",
        "frontend/package-lock.json",
        "frontend/Dockerfile",
        "k8s",
        "observability",
        ".github",
        "scripts",
        "docker-compose.yml",
        "docker-compose.observability.yml"
    )

    foreach ($target in $trivyTargets) {
        if (Test-Path $target) {
            Write-Host "Trivy target: $target"
            Invoke-Trivy -Arguments ($trivyArgs + @($target))
        }
    }

    Write-Step "Secret scan (Gitleaks)"
    switch ($SecretsMode) {
        "Staged" {
            Invoke-Tool -Tool "gitleaks" -Image $Images.Gitleaks -Arguments @(
                "protect",
                "--staged",
                "--redact",
                "--no-banner",
                "--log-level",
                "warn"
            )
        }
        "GitDiff" {
            $diffRange = [Environment]::GetEnvironmentVariable("GITLEAKS_DIFF_RANGE")
            $git = Get-Command git -ErrorAction Stop
            if ([string]::IsNullOrWhiteSpace($diffRange)) {
                $diff = @(& $git.Source "diff" "--cached" "--unified=0")
            }
            else {
                $diff = @(& $git.Source "diff" "--unified=0" $diffRange)
            }
            if ($LASTEXITCODE -ne 0) {
                throw "git diff failed for Gitleaks."
            }

            $diffText = $diff -join [Environment]::NewLine
            if ([string]::IsNullOrWhiteSpace($diffText)) {
                Write-Host "No git diff content to scan."
                break
            }

            Invoke-ToolWithInput `
                -Tool "gitleaks" `
                -Image $Images.Gitleaks `
                -StandardInput $diffText `
                -Arguments @("detect", "--pipe", "--redact", "--no-banner", "--log-level", "warn")
        }
        "Filesystem" {
            Invoke-Tool -Tool "gitleaks" -Image $Images.Gitleaks -Arguments @(
                "detect",
                "--source",
                ".",
                "--redact",
                "--no-banner",
                "--no-git",
                "--log-level",
                "warn"
            )
        }
        "GitHistory" {
            $gitleaksArgs = @("detect", "--source", ".", "--redact", "--no-banner", "--log-level", "warn")
            $logOpts = [Environment]::GetEnvironmentVariable("GITLEAKS_LOG_OPTS")
            if (-not [string]::IsNullOrWhiteSpace($logOpts)) {
                $gitleaksArgs += @("--log-opts", $logOpts)
            }
            Invoke-Tool -Tool "gitleaks" -Image $Images.Gitleaks -Arguments $gitleaksArgs
        }
        default {
            throw "Unknown secrets mode: $SecretsMode"
        }
    }
}

Write-Host ""
Write-Host "Infrastructure checks passed."
