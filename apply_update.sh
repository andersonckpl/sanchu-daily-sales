#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
sales_runtime="$HOME/Library/Application Support/SanchuDailySalesWhatsApp"
if [ ! -x "$sales_runtime/.venv-vetbuddy/bin/python" ]; then
  echo "Existing Daily Sales runtime not found. Nothing changed."
  exit 1
fi
exec "$sales_runtime/.venv-vetbuddy/bin/python" deploy_local_update.py
