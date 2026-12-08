#!/usr/bin/env bash
# Requires: log() if set; TF_BASE_DIR or TF_WRAPPER_LIB_DIR pointing at tf/.
set -euo pipefail

_tf_wrapper_lib_dir() {
  if [ -n "${TF_WRAPPER_LIB_DIR:-}" ]; then
    printf '%s' "${TF_WRAPPER_LIB_DIR}"
    return 0
  fi
  if [ -n "${TF_BASE_DIR:-}" ]; then
    printf '%s' "${TF_BASE_DIR}"
    return 0
  fi
  printf '%s' "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
}

_TF_LIB_ROOT="$(_tf_wrapper_lib_dir)"

_TF_BUNDLE="${_TF_LIB_ROOT}/portable.bundle"
if [ ! -f "${_TF_BUNDLE}" ]; then
  echo "Error: portable feature registry not found: ${_TF_BUNDLE}" >&2
  return 1
fi

while IFS=' ' read -r role name extra || [ -n "${role:-}" ]; do
  case "${role:-}" in
    '' | \#*) continue ;;
  esac
  if [ -z "${name:-}" ] || [ -n "${extra:-}" ]; then
    echo "Error: malformed portable registry row: ${role} ${name:-}" >&2
    return 1
  fi
  case "${role}" in
    source)
      if [ ! -f "${_TF_LIB_ROOT}/${name}" ]; then
        echo "Error: portable module not found: ${_TF_LIB_ROOT}/${name}" >&2
        return 1
      fi
      # shellcheck disable=SC1090
      source "${_TF_LIB_ROOT}/${name}"
      ;;
    entry | loader | command | data) ;;
    *)
      echo "Error: unknown portable registry role '${role}'" >&2
      return 1
      ;;
  esac
done <"${_TF_BUNDLE}"
