#!/usr/bin/env bash
# Wrapper features — plan/apply flags, menu presets, save-plan (sourced after tf-feature.config.sh + tf-lock-policy.sh).
# Requires: log(); optional print_terraform_cmd() (fallback defined below).
# Globals: PREPARED_FLAGS, TF_PLAN_OUTPUT

: "${TF_FEATURE_PLAN_DIR:?source tf-feature.config.sh first}"

PREPARED_FLAGS=()
TF_PLAN_OUTPUT=""

if ! declare -F _tf_conftest_maybe_run >/dev/null 2>&1; then
	_tf_conftest_maybe_run() {
		return 0
	}
fi
if ! declare -F _tf_conftest_maybe_cleanup >/dev/null 2>&1; then
	_tf_conftest_maybe_cleanup() {
		return 0
	}
fi
if ! declare -F _tf_conftest_apply_if_gated >/dev/null 2>&1; then
	_tf_conftest_apply_if_gated() {
		return 2
	}
fi

tf_wrapper_repo_root() {
  if [ -n "${TF_WRAPPER_REPO_ROOT:-}" ]; then
    printf '%s' "${TF_WRAPPER_REPO_ROOT}"
    return 0
  fi
  if [ -n "${TF_CONFIG_REPO_ROOT:-}" ]; then
    printf '%s' "${TF_CONFIG_REPO_ROOT}"
    return 0
  fi
  if [ -n "${TEMPLATE_WRAPPER_ROOT:-}" ]; then
    printf '%s' "${TEMPLATE_WRAPPER_ROOT}"
    return 0
  fi
  log "Error: set TF_WRAPPER_REPO_ROOT or TF_CONFIG_REPO_ROOT"
  exit 1
}

tf_feature_print_cmd() {
  if declare -F print_terraform_cmd >/dev/null 2>&1; then
    print_terraform_cmd "$@"
    return 0
  fi
  local chdir=$1
  shift
  local -a args=("$@")
  local rendered="" arg
  for arg in "${args[@]}"; do
    rendered+="$(printf ' %q' "${arg}")"
  done
  log "> terraform -chdir=${chdir}${rendered}"
}

menu_flags_from_preset() {
  local preset=$1
  case "${preset}" in
    "-refresh=false (default)" | "-refresh=false")
      printf '%s\n' -refresh=false
      ;;
    "-refresh=false -lock=false")
      printf '%s\n' -refresh=false
      printf '%s\n' -lock=false
      ;;
    "-refresh=false -parallelism=1")
      printf '%s\n' -refresh=false
      printf '%s\n' -parallelism=1
      ;;
    "-refresh=false --save-plan (review before apply)")
      printf '%s\n' -refresh=false
      printf '%s\n' --save-plan
      ;;
    "-refresh=false --save-plan (review then apply)")
      printf '%s\n' -refresh=false
      printf '%s\n' --save-plan
      ;;
    "-refresh-only -detailed-exitcode (drift check)")
      printf '%s\n' -refresh-only
      printf '%s\n' -detailed-exitcode
      ;;
    "-refresh-only (sync state, no config apply)")
      printf '%s\n' -refresh-only
      ;;
    "-parallelism=1")
      printf '%s\n' -parallelism=1
      ;;
    "-json")
      printf '%s\n' -json
      ;;
    "none" | "none (default)" | none* | "") ;;
    *) ;;
  esac
}

menu_pick_flag_preset() {
  local command=$1
  local -a choices=()
  local item

  case "${command}" in
    plan)
      for item in "${TF_FEATURE_MENU_PLAN[@]}"; do
        choices+=("${item}")
        if [ "${item}" = "-refresh=false (default)" ] && [ "${TF_FEATURE_MENU_PLAN_WITH_LOCK}" = "1" ]; then
          choices+=("-refresh=false -lock=false")
        fi
      done
      menu_fzf_one "flags (then run)" "${choices[@]}"
      ;;
    apply | destroy | refresh)
      menu_fzf_one "flags (then run)" "${TF_FEATURE_MENU_APPLY_DESTROY_REFRESH[@]}"
      ;;
    output)
      menu_fzf_one "flags (then run)" "${TF_FEATURE_MENU_OUTPUT[@]}"
      ;;
    *)
      menu_fzf_one "flags (then run)" "${TF_FEATURE_MENU_DEFAULT[@]}"
      ;;
  esac
}

flags_has_detailed_exitcode() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -detailed-exitcode) return 0 ;;
    esac
  done
  return 1
}

flags_has_plan_out() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -out | -out=*) return 0 ;;
    esac
  done
  return 1
}

# Bash 3.2: sets WRAPPER_PLAN_TAIL with -out/-no-color once when TF_PLAN_OUTPUT is set.
wrapper_plan_tail_flags() {
  WRAPPER_PLAN_TAIL=()
  if [ -n "${TF_PLAN_OUTPUT:-}" ] && ! flags_has_plan_out "$@"; then
    WRAPPER_PLAN_TAIL=("-out=${TF_PLAN_OUTPUT}" -no-color)
  fi
}

flags_has_refresh_only() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -refresh-only) return 0 ;;
    esac
  done
  return 1
}

prepare_plan_flags() {
  local command=$1
  local label=$2
  shift 2
  local -a args=()
  local arg plan_path
  local repo_root plan_root mode_key

  TF_PLAN_OUTPUT=""
  repo_root="$(tf_wrapper_repo_root)"
  mode_key="${TF_WRAPPER_MODE:-wrapper}"
  plan_root="${repo_root}/${TF_FEATURE_PLAN_DIR}"

  while [ $# -gt 0 ]; do
    arg=$1
    shift
    case "${arg}" in
      --save-plan)
        if [ "${command}" != "plan" ] && [ "${command}" != "apply" ]; then
          log "Error: --save-plan is valid only with plan or apply"
          exit 1
        fi
        plan_path="${plan_root}/${mode_key}-${label}-$(date +%Y%m%d-%H%M%S).tfplan"
        ;;
      --save-plan=*)
        if [ "${command}" != "plan" ] && [ "${command}" != "apply" ]; then
          log "Error: --save-plan is valid only with plan or apply"
          exit 1
        fi
        plan_path="${arg#--save-plan=}"
        ;;
      *)
        args+=("${arg}")
        continue
        ;;
    esac

    mkdir -p "$(dirname "${plan_path}")"
    chmod 700 "$(dirname "${plan_path}")"
    : >"${plan_path}"
    chmod 600 "${plan_path}"
    TF_PLAN_OUTPUT="${plan_path}"
    if [ "${command}" = "plan" ]; then
      args+=("-out=${plan_path}" -no-color)
    fi
  done

  PREPARED_FLAGS=()
  if [ ${#args[@]} -gt 0 ]; then
    PREPARED_FLAGS=("${args[@]}")
  fi

  if flags_has_detailed_exitcode ${args[@]+"${args[@]}"} && [ -n "${TF_PLAN_OUTPUT}" ]; then
    log "Error: -detailed-exitcode cannot be used with --save-plan"
    exit 1
  fi
}

run_plan_detailed_exitcode() {
  local chdir=$1
  shift
  local -a args=("$@")
  local -a tail=()
  local ec=0

  wrapper_plan_tail_flags "${args[@]}"
  tail=(${WRAPPER_PLAN_TAIL[@]+"${WRAPPER_PLAN_TAIL[@]}"})
  tf_feature_print_cmd "${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"}
  set +e
  terraform -chdir="${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"}
  ec=$?
  set -e
  if [ "${ec}" -eq 0 ] || [ "${ec}" -eq 2 ]; then
    if [ -n "${TF_PLAN_OUTPUT:-}" ]; then
      if ! _tf_conftest_maybe_run "${chdir}" "${TF_PLAN_OUTPUT}"; then
        ec=1
      fi
    fi
    _tf_conftest_maybe_cleanup
  fi
  if flags_has_refresh_only "${args[@]}"; then
    case "${ec}" in
      0) log "No remote/state differences (refresh-only)" ;;
      1) log "Terraform plan failed" ;;
      2) log "Remote differs from state — apply -refresh-only updates state only (no config apply)" ;;
      *) log "Terraform plan exited with code ${ec}" ;;
    esac
  else
    case "${ec}" in
      0) log "No changes" ;;
      1) log "Terraform plan failed" ;;
      2) log "Plan has changes (detailed-exitcode 2)" ;;
      *) log "Terraform plan exited with code ${ec}" ;;
    esac
  fi
  return "${ec}"
}

run_plan_with_summary() {
  local chdir=$1
  shift
  local -a args=("$@")
  local -a tail=()
  local report_path

  wrapper_plan_tail_flags "${args[@]}"
  tail=(${WRAPPER_PLAN_TAIL[@]+"${WRAPPER_PLAN_TAIL[@]}"})

  if [ -z "${TF_PLAN_OUTPUT}" ]; then
    tf_feature_print_cmd "${chdir}" "${args[@]}"
    if ! terraform -chdir="${chdir}" "${args[@]}"; then
      return 1
    fi
    _tf_conftest_maybe_cleanup
    return 0
  fi

  report_path="${TF_PLAN_OUTPUT%.tfplan}.txt"
  : >"${report_path}"
  chmod 600 "${report_path}"
  tf_feature_print_cmd "${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"}
  log "Full plan report: ${report_path}"
  if ! terraform -chdir="${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"} >"${report_path}" 2>&1; then
    cat "${report_path}" >&2
    _tf_conftest_maybe_cleanup
    return 1
  fi
  log "Saved plan file: ${TF_PLAN_OUTPUT}"
  log "Changed resources:"
  rg -e '^  # |^Plan:|^No changes' "${report_path}" >&2 || true
  if rg -q -e '^No changes' "${report_path}"; then
    log "No changes; skipping conftest."
    _tf_conftest_maybe_cleanup
    return 0
  fi
  if ! _tf_conftest_maybe_run "${chdir}" "${TF_PLAN_OUTPUT}"; then
    _tf_conftest_maybe_cleanup
    return 1
  fi
  _tf_conftest_maybe_cleanup
}

run_apply_with_review() {
  local chdir=$1
  shift
  local -a extra=("$@")
  local -a plan_args=(plan -compact-warnings)
  local report_path="${TF_PLAN_OUTPUT%.tfplan}.txt"
  local answer

  wrapper_plan_tail_flags "${extra[@]}"
  if [ ${#WRAPPER_PLAN_TAIL[@]} -gt 0 ]; then
    plan_args+=("${WRAPPER_PLAN_TAIL[@]}")
  elif [ -n "${TF_PLAN_OUTPUT:-}" ]; then
    plan_args+=("-out=${TF_PLAN_OUTPUT}" -no-color)
  fi
  plan_args+=("${extra[@]}")

  : >"${report_path}"
  chmod 600 "${report_path}"
  tf_feature_print_cmd "${chdir}" "${plan_args[@]}"
  log "Full plan report: ${report_path}"
  if ! terraform -chdir="${chdir}" "${plan_args[@]}" >"${report_path}" 2>&1; then
    cat "${report_path}" >&2
    return 1
  fi
  log "Saved plan file: ${TF_PLAN_OUTPUT}"
  log "Changed resources:"
  rg -e '^  # |^Plan:|^No changes' "${report_path}" >&2 || true
  if rg -q -e '^No changes' "${report_path}"; then
    log "No changes; skipping conftest and apply."
    return 0
  fi
  if ! _tf_conftest_maybe_run "${chdir}" "${TF_PLAN_OUTPUT}"; then
    return 1
  fi
  printf 'Apply this saved plan? [y/N] ' >&2
  if ! read -r answer </dev/tty 2>/dev/null; then
    answer=""
  fi
  case "${answer}" in
    y | Y | yes | YES)
      tf_feature_print_cmd "${chdir}" apply -compact-warnings "${TF_PLAN_OUTPUT}"
      terraform -chdir="${chdir}" apply -compact-warnings "${TF_PLAN_OUTPUT}"
      ;;
    *)
      log "Apply cancelled. Saved plan remains at ${TF_PLAN_OUTPUT}"
      ;;
  esac
}

normalize_plan_file_args() {
  local command=$1
  shift
  local -a args=()
  local arg plan_path
  local repo_root

  repo_root="$(tf_wrapper_repo_root)"
  while [ $# -gt 0 ]; do
    arg=$1
    shift
    case "${command}:${arg}" in
      show:*.tfplan | apply:*.tfplan)
        if [[ "${arg}" = /* ]]; then
          plan_path="${arg}"
        elif [ -f "${arg}" ]; then
          plan_path="$(cd "$(dirname "${arg}")" && pwd)/$(basename "${arg}")"
        else
          plan_path="${repo_root}/${arg}"
        fi
        args+=("${plan_path}")
        ;;
      *)
        args+=("${arg}")
        ;;
    esac
  done

  PREPARED_FLAGS=()
  if [ ${#args[@]} -gt 0 ]; then
    PREPARED_FLAGS=("${args[@]}")
  fi
}

# plan | apply with optional extra args (e.g. -var-file); returns non-zero on terraform failure.
wrapper_feature_run_plan_apply() {
  local chdir=$1
  local command=$2
  shift 2
  local -a extra=("$@")
  local -a compact=()

  # Keep portable callers safe when plan/apply bypass their generic runner.
  if declare -F reject_unsupported_cli_flags >/dev/null 2>&1; then
    reject_unsupported_cli_flags ${extra[@]+"${extra[@]}"}
  fi
  if declare -F enforce_tf_policy >/dev/null 2>&1; then
    enforce_tf_policy "${command}" ${extra[@]+"${extra[@]}"}
  fi

  if [[ "${command}" == plan || "${command}" == apply ]]; then
    compact=(-compact-warnings)
  fi

  case "${command}" in
    plan)
      if flags_has_detailed_exitcode ${extra[@]+"${extra[@]}"}; then
        run_plan_detailed_exitcode "${chdir}" plan ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      else
        run_plan_with_summary "${chdir}" plan ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      fi
      ;;
    apply)
      local gated_ec=2
      if [ -n "${TF_PLAN_OUTPUT}" ]; then
        run_apply_with_review "${chdir}" ${extra[@]+"${extra[@]}"}
      else
        # set -e: return 2 = run normal apply — must use || gated_ec=$?
        gated_ec=0
        _tf_conftest_apply_if_gated "${chdir}" ${extra[@]+"${extra[@]}"} || gated_ec=$?
        if [ "${gated_ec}" -eq 0 ] || [ "${gated_ec}" -eq 1 ]; then
          return "${gated_ec}"
        fi
        tf_feature_print_cmd "${chdir}" apply ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
        terraform -chdir="${chdir}" apply ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      fi
      ;;
    *)
      log "Error: wrapper_feature_run_plan_apply — unsupported command ${command}"
      return 1
      ;;
  esac
}
