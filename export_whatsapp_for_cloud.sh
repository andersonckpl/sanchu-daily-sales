#!/bin/bash
set -euo pipefail
TASK_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
LINK_ENV="$HOME/Library/Application Support/SanchuCloudWhatsAppLink/.venv"
if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Run this helper on your Mac. Nothing started."
  exit 1
fi
umask 077
if [[ ! -x "$LINK_ENV/bin/python" ]]; then
  python3 -m venv "$LINK_ENV"
fi
"$LINK_ENV/bin/python" -m pip install --disable-pip-version-check 'playwright==1.56.0' 'cryptography==50.0.2'
exec "$LINK_ENV/bin/python" "$TASK_ROOT/whatsapp_portable_check.py" export
