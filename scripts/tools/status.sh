#!/usr/bin/env bash
# Check the tools used by the template. See README.md.
set -euo pipefail

case "${1:-}" in
  -h | --help)
    printf '%s\n' 'Usage: ./ops.sh tools status'
    exit 0
    ;;
esac

status=0
for tool in bash python3 terraform; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '%s: available\n' "$tool"
  else
    printf '%s: missing\n' "$tool"
    status=1
  fi
done

if command -v fzf >/dev/null 2>&1; then
  printf '%s\n' 'fzf: available'
else
  printf '%s\n' 'fzf: optional (numbered menu available)'
fi
if command -v dig >/dev/null 2>&1; then
  printf '%s\n' 'dig: available'
else
  printf '%s\n' 'dig: optional (required for DNS checks)'
fi
exit "$status"
