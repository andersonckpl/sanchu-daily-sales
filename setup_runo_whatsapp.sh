#!/bin/bash
set -euo pipefail
PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
RUNTIME_PYTHON="$HOME/Library/Application Support/SanchuDailySalesWhatsApp/.venv-vetbuddy/bin/python"
exec "$RUNTIME_PYTHON" "$PROJECT_ROOT/runo_daily/install_whatsapp_document.py" "$@"
