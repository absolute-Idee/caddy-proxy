#!/bin/sh
# Run focused local checks for the optional tproxy module (no deployment).
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHONDONTWRITEBYTECODE=1
export PYTHONDONTWRITEBYTECODE
exec python3 -B "$here/check.py"
