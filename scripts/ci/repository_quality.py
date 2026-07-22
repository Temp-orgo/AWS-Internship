import os
import sys

def main():
    print("==> Checking repository quality...")
    required_files = ["README.md", ".gitignore"]
    for f in required_files:
        if not os.path.exists(f):
            print(f"Error: Missing required file: {f}")
            sys.exit(1)
    print("Repository quality checks passed.")

if __name__ == "__main__":
    main()
