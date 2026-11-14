#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [ ! -x .venv-vetbuddy/bin/python ]; then
  echo "Existing browser Python environment not found in this folder."
  exit 1
fi
exec .venv-vetbuddy/bin/python run_daily_sales.py "$@"
