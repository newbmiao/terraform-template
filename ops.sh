#!/usr/bin/env bash
# Route repository operational scripts.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
OPS_COMMAND="${OPS_COMMAND:-${0##*/}}" exec python3 "${ROOT}/ops/route.py" "$@"
