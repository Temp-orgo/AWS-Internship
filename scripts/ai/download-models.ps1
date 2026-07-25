param(
    [switch]$WithParser
)

$ErrorActionPreference = "Stop"

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$ModelsRoot = Join-Path $RepoRoot "models"

$RerankerPath = Join-Path $ModelsRoot "qwen3-reranker-0.6b"
$ParserPath = Join-Path $ModelsRoot "qwen3-4b-instruct"

function Assert-Command {
    param([string]$Command)

    if (-not (Get-Command $Command -ErrorAction SilentlyContinue)) {
        throw "Không tìm thấy command '$Command'. Cài bằng: python -m pip install --upgrade huggingface_hub"
    }
}

function Assert-Model {
    param(
        [string]$Name,
        [string]$Path
    )

    if (-not (Test-Path (Join-Path $Path "config.json"))) {
        throw "$Name thiếu config.json tại $Path"
    }

    $Weights = Get-ChildItem `
        -Path $Path `
        -Filter "*.safetensors" `
        -File `
        -ErrorAction SilentlyContinue

    if (-not $Weights) {
        throw "$Name không có model weights dạng safetensors tại $Path"
    }

    Write-Host "$Name ready: $Path" -ForegroundColor Green
}

Assert-Command "hf"

New-Item -ItemType Directory -Force -Path $RerankerPath | Out-Null
New-Item -ItemType Directory -Force -Path $ParserPath | Out-Null

Write-Host "Downloading Qwen3 reranker..." -ForegroundColor Cyan

hf download Qwen/Qwen3-Reranker-0.6B `
    --local-dir $RerankerPath

if ($LASTEXITCODE -ne 0) {
    throw "Tải reranker thất bại với exit code $LASTEXITCODE"
}

Assert-Model `
    -Name "Qwen3-Reranker-0.6B" `
    -Path $RerankerPath

if ($WithParser) {
    Write-Host "Downloading optional Qwen3 parser..." -ForegroundColor Cyan

    hf download Qwen/Qwen3-4B-Instruct-2507 `
        --local-dir $ParserPath

    if ($LASTEXITCODE -ne 0) {
        throw "Tải parser thất bại với exit code $LASTEXITCODE"
    }

    Assert-Model `
        -Name "Qwen3-4B-Instruct-2507" `
        -Path $ParserPath
}
else {
    Write-Host "Parser skipped. Dùng -WithParser để tải parser local." `
        -ForegroundColor Yellow
}
