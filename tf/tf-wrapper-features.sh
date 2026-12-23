#!/usr/bin/env bash
# Plan/apply flags, menu presets, and saved-plan review.
# Requires: log(), policy, feature config, and Conftest helpers loaded by tf-wrapper-lib.sh.
# Globals: PREPARED_FLAGS, TF_PLAN_OUTPUT

: "${TF_FEATURE_PLAN_DIR:?source tf-feature.config.sh first}"

PREPARED_FLAGS=()
TF_PLAN_OUTPUT=""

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
    "-refresh=false --save-plan (review before apply)" | "-refresh=false --save-plan (review then apply)")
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
      menu_fzf_one "flags (then run with -input=false by default)" "${choices[@]}"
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
        case "${plan_path}" in
          "") log "Error: --save-plan requires a nonempty path after ="; exit 1 ;;
          /*) ;;
          *) plan_path="${PWD}/${plan_path}" ;;
        esac
        ;;
      *)
        args+=("${arg}")
        continue
        ;;
    esac

    mkdir -p "$(dirname "${plan_path}")"
    chmod 700 "$(dirname "${plan_path}")"
    rm -f "${plan_path%.tfplan}.review.html"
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
      tf_review_saved_plan "${chdir}" "${TF_PLAN_OUTPUT}"
      if ! tf_conftest_run_plan "${chdir}" "${TF_PLAN_OUTPUT}"; then
        ec=1
      fi
    fi
    tf_conftest_cleanup_tmp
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

tf_plan_report_has_changes() {
  local report_path=$1
  log "Changed resources:"
  rg -e '^  # |^Plan:|^No changes' "${report_path}" >&2 || true
  ! rg -q -e '^No changes' "${report_path}"
}

tf_open_plan_review() {
  local review=$1
  [ "${TF_FEATURE_OPEN_PLAN_REVIEW:-0}" = 1 ] || return 0

  case "$(uname -s)" in
    Darwin) open "${review}" >/dev/null 2>&1 ;;
    Linux) xdg-open "${review}" >/dev/null 2>&1 ;;
    *) return 0 ;;
  esac
}

# Run after Terraform successfully writes a plan file.
tf_review_saved_plan() {
  local chdir=$1 plan=$2
  [ -f "${plan}" ] && [ -s "${plan}" ] || return 0

  local output="${plan%.tfplan}.review.html"
  if [ "${3:-}" = temporary ] || [ "${plan}" = "${TF_CONFTEST_TMP_PLAN:-}" ]; then
    local plan_name="${plan##*/}"
    output="$(tf_wrapper_repo_root)/${TF_FEATURE_PLAN_DIR}/${chdir##*/}-${plan_name%.tfplan}.review.html"
  fi

  local rendered
  if mkdir -p "$(dirname "${output}")" && rendered="$(set -o pipefail
      terraform -chdir="${chdir}" show -json "${plan}" |
        python3 "${_TF_LIB_ROOT}/plan-review/render.py" --skip-empty -o "${output}")"; then
    if [ -n "${rendered}" ]; then
      log "Plan review: ${rendered}"
      tf_open_plan_review "${rendered}" || log "Warning: could not open the HTML plan review in the default browser."
    else
      log "Plan review skipped: no changes."
    fi
  else
    rm -f "${output}" || true
    log "Warning: HTML review generation failed for this plan."
  fi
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
    tf_conftest_cleanup_tmp
    return 0
  fi

  report_path="${TF_PLAN_OUTPUT%.tfplan}.txt"
  : >"${report_path}"
  chmod 600 "${report_path}"
  tf_feature_print_cmd "${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"}
  log "Full plan report: ${report_path}"
  if ! terraform -chdir="${chdir}" "${args[@]}" ${tail[@]+"${tail[@]}"} >"${report_path}" 2>&1; then
    cat "${report_path}" >&2
    tf_conftest_cleanup_tmp
    return 1
  fi
  log "Saved plan file: ${TF_PLAN_OUTPUT}"
  tf_review_saved_plan "${chdir}" "${TF_PLAN_OUTPUT}"
  if ! tf_plan_report_has_changes "${report_path}"; then
    log "No changes; skipping conftest."
    tf_conftest_cleanup_tmp
    return 0
  fi
  if ! tf_conftest_run_plan "${chdir}" "${TF_PLAN_OUTPUT}"; then
    tf_conftest_cleanup_tmp
    return 1
  fi
  tf_conftest_cleanup_tmp
}

run_apply_with_review() {
  local chdir=$1
  shift
  local -a extra=("$@")
  local -a plan_args=(plan -input=false -compact-warnings)
  local report_path="${TF_PLAN_OUTPUT%.tfplan}.txt"
  local answer

  wrapper_plan_tail_flags ${extra[@]+"${extra[@]}"}
  if [ ${#WRAPPER_PLAN_TAIL[@]} -gt 0 ]; then
    plan_args+=("${WRAPPER_PLAN_TAIL[@]}")
  elif [ -n "${TF_PLAN_OUTPUT:-}" ]; then
    plan_args+=("-out=${TF_PLAN_OUTPUT}" -no-color)
  fi
  plan_args+=(${extra[@]+"${extra[@]}"})

  : >"${report_path}"
  chmod 600 "${report_path}"
  tf_feature_print_cmd "${chdir}" "${plan_args[@]}"
  log "Full plan report: ${report_path}"
  if ! terraform -chdir="${chdir}" "${plan_args[@]}" >"${report_path}" 2>&1; then
    cat "${report_path}" >&2
    return 1
  fi
  log "Saved plan file: ${TF_PLAN_OUTPUT}"
  tf_review_saved_plan "${chdir}" "${TF_PLAN_OUTPUT}"
  if ! tf_plan_report_has_changes "${report_path}"; then
    log "No changes; skipping conftest and apply."
    return 0
  fi
  if ! tf_conftest_run_plan "${chdir}" "${TF_PLAN_OUTPUT}"; then
    return 1
  fi
  printf 'Apply this saved plan? [y/N] ' >&2
  if ! read -r answer </dev/tty 2>/dev/null; then
    answer=""
  fi
  case "${answer}" in
    y | Y | yes | YES)
      tf_feature_print_cmd "${chdir}" apply -compact-warnings "${TF_PLAN_OUTPUT}"
      tf_exec_apply "${chdir}" -compact-warnings "${TF_PLAN_OUTPUT}"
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
      local TF_FEATURE_OPEN_PLAN_REVIEW=0
      if flags_has_detailed_exitcode ${extra[@]+"${extra[@]}"}; then
        run_plan_detailed_exitcode "${chdir}" plan -input=false ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      else
        run_plan_with_summary "${chdir}" plan -input=false ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      fi
      ;;
    apply)
      if [ -n "${TF_PLAN_OUTPUT}" ]; then
        run_apply_with_review "${chdir}" ${extra[@]+"${extra[@]}"}
      elif tf_conftest_apply_required "${chdir}"; then
        tf_conftest_apply_gated "${chdir}" ${extra[@]+"${extra[@]}"}
      else
        tf_feature_print_cmd "${chdir}" apply ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
        tf_exec_apply "${chdir}" ${compact[@]+"${compact[@]}"} ${extra[@]+"${extra[@]}"}
      fi
      ;;
    *)
      log "Error: wrapper_feature_run_plan_apply — unsupported command ${command}"
      return 1
      ;;
  esac
}
