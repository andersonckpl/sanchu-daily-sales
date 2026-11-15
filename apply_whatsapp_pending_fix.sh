#!/bin/bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_PYTHON="$HOME/Library/Application Support/SanchuDailySalesWhatsApp/.venv-vetbuddy/bin/python"
exec "$RUNTIME_PYTHON" "$PROJECT_ROOT/install_whatsapp_pending_fix.py" "$@"
