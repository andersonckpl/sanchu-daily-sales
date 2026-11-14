#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
if [ ! -x .venv-vetbuddy/bin/python ]; then
  echo "Run bash setup_vetbuddy.sh in this folder first."
  exit 1
fi
.venv-vetbuddy/bin/python vetbuddy_download.py "$@"
