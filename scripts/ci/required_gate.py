from __future__ import annotations

import os
import sys


REQUIRED_RESULTS = {
    "backend": "BACKEND_RESULT",
    "chat-service": "CHAT_SERVICE_RESULT",
    "repository-quality": "REPOSITORY_QUALITY_RESULT",
    "infrastructure": "INFRASTRUCTURE_RESULT",
    "smoke-test": "SMOKE_TEST_RESULT",
    "security": "SECURITY_RESULT",
}


def main() -> int:
    failed = []
    for job_name, env_name in REQUIRED_RESULTS.items():
        result = os.environ.get(env_name, "")
        print(f"{job_name}: {result or 'missing'}")
        if result != "success":
            failed.append((job_name, result or "missing"))

    if failed:
        print("Required CI checks did not pass:")
        for job_name, result in failed:
            print(f"  - {job_name}: {result}")
        return 1

    print("All required CI checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
