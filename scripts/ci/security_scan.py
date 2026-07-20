from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SKIP_DIRS = [
    ".agents",
    ".codex",
    ".git",
    ".pytest_cache",
    ".test_uploads",
    "backend/backend",
    "backend/uploads",
    "chat-service/coverage",
    "chat-service/dist",
    "chat-service/logs",
    "chat-service/node_modules",
    "frontend/dist",
    "frontend/logs",
    "frontend/node_modules",
]
SKIP_FILES = [
    ".env",
    "backend/.env",
    "chat-service/.env",
    "ai_internship_application_tracker_overview.pdf",
    "ai_powered_internship_tracker_aws.pdf",
    "k8s/app/secret.local.yaml",
    "repomix-output.xml",
    "test.db",
]


def run(command: list[str]) -> None:
    print(f"$ {' '.join(command)}")
    subprocess.run(command, cwd=REPO_ROOT, check=True)


def docker_run(image: str, args: list[str], *, writable_cache: bool = False) -> None:
    command = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{REPO_ROOT}:/repo:ro",
        "-w",
        "/repo",
    ]
    if writable_cache:
        command.extend(["-v", "trivy-cache:/root/.cache/"])
    command.extend([image, *args])
    run(command)


def run_gitleaks() -> None:
    image = os.environ.get("GITLEAKS_IMAGE", "ghcr.io/gitleaks/gitleaks:v8.30.1")
    docker_run(
        image,
        [
            "detect",
            "--source",
            ".",
            "--no-git",
            "--redact",
            "--no-banner",
            "--log-level",
            "warn",
        ],
    )


def run_trivy() -> None:
    image = os.environ.get("TRIVY_IMAGE", "aquasec/trivy:0.72.0")
    base_args = [
        "fs",
        "--scanners",
        "vuln,secret,misconfig",
        "--severity",
        "HIGH,CRITICAL",
        "--exit-code",
        "1",
        "--timeout",
        "10m",
    ]
    for skipped in SKIP_DIRS:
        base_args.extend(["--skip-dirs", skipped])
    for skipped in SKIP_FILES:
        base_args.extend(["--skip-files", skipped])

    targets = [
        "backend/requirements.txt",
        "backend/Dockerfile",
        "chat-service/package-lock.json",
        "chat-service/Dockerfile",
        "frontend/package-lock.json",
        "frontend/Dockerfile",
        "docker-compose.yml",
        "docker-compose.observability.yml",
        ".github",
        "k8s",
        "scripts/ci",
    ]

    for target in targets:
        if (REPO_ROOT / target).exists():
            docker_run(image, [*base_args, target], writable_cache=True)


def main() -> int:
    run_gitleaks()
    run_trivy()
    print("Security scans passed.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
