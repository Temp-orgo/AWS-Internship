from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError as exc:  # pragma: no cover - exercised in CI setup errors
    raise SystemExit(
        "PyYAML is required. Install PyYAML==6.0.3 before running this script."
    ) from exc


REPO_ROOT = Path(__file__).resolve().parents[2]
TEXT_SUFFIXES = {
    ".cfg",
    ".css",
    ".csv",
    ".dockerfile",
    ".env",
    ".html",
    ".ini",
    ".js",
    ".json",
    ".jsx",
    ".md",
    ".mjs",
    ".py",
    ".sh",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
PRIVATE_KEY_MARKERS = (
    "-----BEGIN DSA PRIVATE KEY-----",
    "-----BEGIN EC PRIVATE KEY-----",
    "-----BEGIN OPENSSH PRIVATE KEY-----",
    "-----BEGIN PRIVATE KEY-----",
    "-----BEGIN RSA PRIVATE KEY-----",
)
TRAILING_WHITESPACE_EXCLUDES = {"repomix-output.xml"}


def run_git_ls_files() -> list[Path]:
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
    )
    raw_paths = result.stdout.decode("utf-8").split("\0")
    return [REPO_ROOT / raw_path for raw_path in raw_paths if raw_path]


def is_probably_text(path: Path, data: bytes) -> bool:
    if b"\0" in data:
        return False
    if path.suffix.lower() in TEXT_SUFFIXES:
        return True
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def check_json(path: Path, text: str, errors: list[str]) -> None:
    if path.suffix.lower() != ".json":
        return
    try:
        json.loads(text)
    except json.JSONDecodeError as exc:
        errors.append(
            f"{relative(path)}:{exc.lineno}:{exc.colno}: invalid JSON: {exc.msg}"
        )


def check_yaml(path: Path, text: str, errors: list[str]) -> None:
    if path.suffix.lower() not in {".yaml", ".yml"}:
        return
    try:
        list(yaml.safe_load_all(text))
    except yaml.YAMLError as exc:
        errors.append(f"{relative(path)}: invalid YAML: {exc}")


def check_text_file(path: Path, text: str, errors: list[str]) -> None:
    rel = relative(path)
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines, start=1):
        stripped_newline = line.rstrip("\r\n")
        if (
            rel not in TRAILING_WHITESPACE_EXCLUDES
            and stripped_newline.rstrip(" \t") != stripped_newline
        ):
            errors.append(f"{rel}:{index}: trailing whitespace")
        if stripped_newline.startswith(("<<<<<<< ", "=======", ">>>>>>> ")):
            errors.append(f"{rel}:{index}: possible merge conflict marker")

    for marker in PRIVATE_KEY_MARKERS:
        if marker in text:
            errors.append(f"{rel}: contains private key marker {marker}")

    check_json(path, text, errors)
    check_yaml(path, text, errors)


def check_tracked_env_files(files: list[Path], errors: list[str]) -> None:
    for path in files:
        rel = relative(path)
        if path.name == ".env":
            errors.append(f"{rel}: real .env files must not be tracked")


def main() -> int:
    errors: list[str] = []
    files = run_git_ls_files()

    check_tracked_env_files(files, errors)

    for path in files:
        if not path.is_file():
            continue
        data = path.read_bytes()
        if not is_probably_text(path, data):
            continue
        text = data.decode("utf-8", errors="replace")
        check_text_file(path, text, errors)

    if errors:
        print("Repository quality checks failed:")
        for error in errors:
            print(f"  - {error}")
        return 1

    print("Repository quality checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
