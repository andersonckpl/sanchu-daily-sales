#!/bin/bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_PYTHON="$HOME/Library/Application Support/SanchuDailySalesWhatsApp/.venv-vetbuddy/bin/python"
if [[ "$(uname -s)" != "Darwin" || ! -x "$RUNTIME_PYTHON" ]]; then
  echo "Run this on the Mac with the existing Daily Sales WhatsApp Python environment."
  exit 1
fi
exec "$RUNTIME_PYTHON" "$PROJECT_ROOT/runo_daily/install_mac_download.py" "$@"
