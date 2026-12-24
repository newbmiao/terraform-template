#!/usr/bin/env bash
# Check the tools used by the template. See README.md.
set -euo pipefail

case "${1:-}" in
  -h | --help)
    printf '%s\n' 'Usage: tfgo ops tools status'
    exit 0
    ;;
esac

status=0
for tool in bash terraform tfgo python3 dig; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '%s: available\n' "$tool"
    continue
  fi
  case "$tool" in
    python3) reason="needed for Python scripts" ;;
    dig) reason="needed for DNS checks" ;;
    *) reason="required"; status=1 ;;
  esac
  printf '%s: missing (%s)\n' "$tool" "$reason"
done
exit "$status"
