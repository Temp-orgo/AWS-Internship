from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]


def capture(command: list[str], output_file: Path) -> None:
    result = subprocess.run(
        command,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    output_file.write_text(
        result.stdout + result.stderr,
        encoding="utf-8",
    )
    if result.returncode != 0:
        print(
            f"Diagnostic command failed with exit code {result.returncode}: {' '.join(command)}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Collect Docker Compose diagnostics.")
    parser.add_argument(
        "--output",
        default=os.environ.get("COMPOSE_DIAGNOSTICS_DIR", "compose-diagnostics"),
    )
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    capture(["docker", "compose", "ps"], output_dir / "compose-ps.txt")
    capture(
        ["docker", "compose", "logs", "--no-color"], output_dir / "compose-logs.txt"
    )
    print(f"Compose diagnostics written to {output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
