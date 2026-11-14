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
echo "Preparing prebuilt dependencies in the separate WhatsApp-link environment..."
"$LINK_ENV/bin/python" -m pip install --disable-pip-version-check --only-binary=:all: 'pip==25.3'
# 50.x no longer publishes Intel macOS wheels. Keep the Linux cloud pin unchanged.
LINK_CRYPTO='50.0.2'
if [[ "$(uname -m)" == "x86_64" ]]; then
  LINK_CRYPTO='48.0.1'
fi
"$LINK_ENV/bin/python" -m pip install --disable-pip-version-check --only-binary=:all: 'playwright==1.56.0' "cryptography==$LINK_CRYPTO"
exec "$LINK_ENV/bin/python" "$TASK_ROOT/whatsapp_portable_check.py" export
