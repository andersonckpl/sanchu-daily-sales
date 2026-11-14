#!/bin/bash
set -euo pipefail
TASK_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
LINK_PYTHON="$HOME/Library/Application Support/SanchuCloudWhatsAppLink/.venv/bin/python"
if [[ "$(uname -s)" != "Darwin" || ! -x "$LINK_PYTHON" ]]; then
  echo "Run this on the Mac where the WhatsApp export helper was installed."
  exit 1
fi
exec "$LINK_PYTHON" "$TASK_ROOT/check_whatsapp_export.py"
