import os
import sys


REQUIRED_RESULTS = {
    "backend": "BACKEND_RESULT",
    "chat-service": "CHAT_SERVICE_RESULT",
    "frontend": "FRONTEND_RESULT",
    "repository-quality": "REPOSITORY_QUALITY_RESULT",
    "infrastructure": "INFRASTRUCTURE_RESULT",
    "smoke-test": "SMOKE_TEST_RESULT",
    "security": "SECURITY_RESULT",
}

DEPENDABOT_SKIPPABLE_RESULTS = {
    "chat-service",
    "infrastructure",
    "smoke-test",
    "security",
}


def main() -> int:
    is_dependabot = os.environ.get("GITHUB_ACTOR") == "dependabot[bot]"
    failed: list[tuple[str, str]] = []
    for job_name, env_name in REQUIRED_RESULTS.items():
        result = os.environ.get(env_name, "")
        print(f"{job_name}: {result or 'missing'}")
        if (
            is_dependabot
            and job_name in DEPENDABOT_SKIPPABLE_RESULTS
            and result == "skipped"
        ):
            continue
        if result != "success":
            failed.append((job_name, result or "missing"))

    optional_postgres = os.environ.get("BACKEND_POSTGRES_RESULT")
    if optional_postgres:
        print(f"backend-postgres: {optional_postgres}")
        if optional_postgres != "success":
            failed.append(("backend-postgres", optional_postgres))

    if failed:
        print("Required CI checks did not pass:")
        for job_name, result in failed:
            print(f"  - {job_name}: {result}")
        return 1

    print("All required CI checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
