#!/usr/bin/env bash
set -euo pipefail

cd backend

echo "==> Installing backend dependencies"
python -m pip install -r requirements.txt

echo "==> Formatting backend"
python -m ruff format backend

echo "==> Checking backend formatting"
python -m ruff format --check .

echo "==> Linting backend"
python -m ruff check . --fix

echo "==> Type checking backend"
python -m mypy app tests

echo "==> Testing backend"
python -m pytest
