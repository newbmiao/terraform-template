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

# shellcheck source=tf-lock-policy.sh
source "${_TF_LIB_ROOT}/tf-lock-policy.sh"
# shellcheck source=tf-feature.config.sh
source "${_TF_LIB_ROOT}/tf-feature.config.sh"
# shellcheck source=tf-conftest-plan.sh
source "${_TF_LIB_ROOT}/tf-conftest-plan.sh"
# shellcheck source=tf-wrapper-features.sh
source "${_TF_LIB_ROOT}/tf-wrapper-features.sh"
