import os
import sys

def main():
    print("==> Evaluating required checks...")
    results = {
        "backend": os.environ.get("BACKEND_RESULT"),
        "chat_service": os.environ.get("CHAT_SERVICE_RESULT"),
        "repository_quality": os.environ.get("REPOSITORY_QUALITY_RESULT"),
        "infrastructure": os.environ.get("INFRASTRUCTURE_RESULT"),
        "smoke_test": os.environ.get("SMOKE_TEST_RESULT"),
        "security": os.environ.get("SECURITY_RESULT"),
    }
    
    failed = False
    for job, result in results.items():
        if result and result.lower() not in ["success", "skipped"]:
            print(f"Error: Job '{job}' failed with result '{result}'")
            failed = True
            
    if failed:
        print("Required gate failed.")
        sys.exit(1)
        
    print("All required checks passed successfully.")

if __name__ == "__main__":
    main()
