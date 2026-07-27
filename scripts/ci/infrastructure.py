from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def run(
    command: list[str], *, input_text: str | None = None, timeout: int | None = None
) -> None:
    print(f"$ {' '.join(command)}")
    subprocess.run(
        command,
        cwd=REPO_ROOT,
        input=input_text,
        text=True,
        check=True,
        timeout=timeout,
    )


def git_files(*pathspecs: str) -> list[str]:
    result = subprocess.run(
        ["git", "ls-files", "--", *pathspecs],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def docker_image(name: str, default: str) -> str:
    return os.environ.get(name, default)


def executable(env_name: str, command_name: str) -> str | None:
    configured = os.environ.get(env_name)
    if configured:
        return configured
    return shutil.which(command_name)


def docker_run(image: str, args: list[str], *, input_text: str | None = None) -> None:
    run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "-v",
            f"{REPO_ROOT}:/repo:ro",
            "-w",
            "/repo",
            image,
            *args,
        ],
        input_text=input_text,
        timeout=int(os.environ.get("DOCKER_RUN_TIMEOUT_SECONDS", "300")),
    )


def validate_compose() -> None:
    compose_files = git_files("docker-compose*.yml", "docker-compose*.yaml")
    if "docker-compose.yml" in compose_files:
        run(["docker", "compose", "config", "-q"])
    if "docker-compose.observability.yml" in compose_files:
        run(
            [
                "docker",
                "compose",
                "-f",
                "docker-compose.yml",
                "-f",
                "docker-compose.observability.yml",
                "config",
                "-q",
            ]
        )


def lint_dockerfiles() -> None:
    dockerfiles = git_files(
        "Dockerfile*",
        ":(glob)**/Dockerfile",
        ":(glob)**/Dockerfile.*",
        ":(glob)**/*.Dockerfile",
    )
    if not dockerfiles:
        print("No Dockerfiles found.")
        return

    hadolint = executable("HADOLINT_BIN", "hadolint")
    if hadolint:
        run([hadolint, *dockerfiles])
        return

    image = docker_image("HADOLINT_IMAGE", "hadolint/hadolint:v2.14.0")
    for dockerfile in dockerfiles:
        print(f"Linting Dockerfile: {dockerfile}")
        content = (REPO_ROOT / dockerfile).read_text(encoding="utf-8")
        run(["docker", "run", "--rm", "-i", image, "hadolint", "-"], input_text=content)


def validate_kubernetes() -> None:
    manifests = [
        path
        for path in git_files(":(glob)k8s/**/*.yaml", ":(glob)k8s/**/*.yml")
        if not path.startswith("k8s/cluster/")
        and not path.startswith("k8s/platform/")
        and not path.endswith("-values.yaml")
        and path != "k8s/app/secret.local.yaml"
    ]

    if manifests:
        kubeconform = executable("KUBECONFORM_BIN", "kubeconform")
        args = ["-strict", "-summary", "-ignore-missing-schemas", *manifests]
        if kubeconform:
            run([kubeconform, *args])
        else:
            docker_run(
                docker_image("KUBECONFORM_IMAGE", "ghcr.io/yannh/kubeconform:v0.8.0"),
                args,
            )
    else:
        print("No Kubernetes manifests found.")

    kustomizations = git_files(
        ":(glob)**/kustomization.yaml", ":(glob)**/kustomization.yml"
    )
    if kustomizations:
        raise RuntimeError(
            "Kustomize manifests exist but this CI helper does not render them without kubectl. "
            "Add a pinned kubectl setup before enabling Kustomize validation."
        )
    print("No kustomization.yaml files found.")

    charts = git_files(":(glob)**/Chart.yaml")
    if charts:
        raise RuntimeError(
            "Helm charts exist but this CI helper does not run helm without a pinned setup. "
            "Add a pinned Helm setup before enabling Helm validation."
        )
    print("No Helm charts found.")


def lint_workflows() -> None:
    workflows = git_files(
        ":(glob).github/workflows/*.yml", ":(glob).github/workflows/*.yaml"
    )
    if not workflows:
        print("No GitHub Actions workflows found.")
        return
    actionlint = executable("ACTIONLINT_BIN", "actionlint")
    args = ["-color=false", *workflows]
    if actionlint:
        run([actionlint, *args])
    else:
        docker_run(
            docker_image("ACTIONLINT_IMAGE", "rhysd/actionlint:1.7.12"),
            args,
        )


def main() -> int:
    validate_compose()
    lint_dockerfiles()
    validate_kubernetes()
    lint_workflows()
    print("Infrastructure checks passed.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except Exception as exc:
        print(f"Infrastructure checks failed: {exc}", file=sys.stderr)
        sys.exit(1)
