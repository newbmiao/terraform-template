#!/bin/bash
# Terraform entrypoint with a repository-local router.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
if [ "${1:-}" = dashboard ]; then
  shift
  exec python3 -B "${ROOT}/tf/dashboard/render.py" "$@"
fi

if [ "${1:-}" = review ]; then
  case "${2:-}" in
    *.tfplan) ;; # Saved binaries require the checkout's workspace routing.
    *)
      shift
      exec python3 "${ROOT}/tf/plan-review/render.py" "$@"
      ;;
  esac
fi

ROUTER="${ROOT}/tf/customize/router.sh"
if [ ! -f "${ROUTER}" ]; then
  echo "Error: no Terraform repository adapter found at ${ROUTER}" >&2
  exit 1
fi

exec "${ROUTER}" "$@"
