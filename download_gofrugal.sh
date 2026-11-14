#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [ ! -x .venv-vetbuddy/bin/python ]; then
  echo "Run this in Daily Sales WhatsApp with the existing Vetbuddy Python environment."
  exit 1
fi
exec .venv-vetbuddy/bin/python gofrugal_download.py "$@"
