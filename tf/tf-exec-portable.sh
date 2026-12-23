#!/usr/bin/env bash
# Portable prepared-unit Terraform execution engine.
# Adapters prepare env/tfvars/flags, then configure the TF_EXEC_* knobs below.

TF_EXEC_GUARD_ARGS=()

tf_exec_terraform() {
  local work_dir=$1
  shift
  terraform -chdir="${work_dir}" "$@"
}

# Only an actual successful apply reaches the background refresh. A reviewed
# plan can also return success when cancelled or unchanged.
tf_exec_apply() {
  local work_dir=$1
  shift
  tf_exec_terraform "${work_dir}" apply "$@" || return $?

  # Keep the worker out of wrapper waits and close inherited terminal/pipes.
  (
    python3 -B "${_TF_LIB_ROOT}/dashboard/render.py" --no-open &
  ) </dev/null >/dev/null 2>&1 || :
}

tf_exec_invoke() {
  local work_dir=$1
  local print_command=$2
  shift 2

  if [ "${print_command}" -eq 1 ]; then
    tf_feature_print_cmd "${work_dir}" "$@"
  fi
  tf_exec_terraform "${work_dir}" "$@"
}

tf_guard_terraform_command() {
  local command=$1
  shift
  enforce_tf_policy "${command}" "$@" || return $?
  guard_state_mutation "${command}" "$@"
}

tf_exec_guard_prepared_command() {
  local command=$1

  if [ ${#TF_EXEC_GUARD_ARGS[@]} -gt 0 ]; then
    tf_guard_terraform_command "${command}" "${TF_EXEC_GUARD_ARGS[@]}"
  else
    tf_guard_terraform_command "${command}"
  fi
}

tf_exec_run_auto_init() {
  local work_dir=$1
  local backend_config=$2
  local mode=$3
  local print_command=$4
  local -a init_args=(init)

  if [ "${TF_EXEC_AUTO_INIT_INPUT_FALSE:-1}" -eq 1 ]; then
    init_args+=(-input=false)
  fi
  init_args+=(-reconfigure)
  if [ -n "${backend_config}" ] \
    && { [ "${TF_EXEC_BACKEND_IF_EXISTS:-0}" -eq 0 ] || [ -f "${backend_config}" ]; }; then
    init_args+=(-backend-config="${backend_config}")
  fi

  case "${mode}" in
    none)
      return 0
      ;;
    normal)
      tf_exec_invoke "${work_dir}" "${print_command}" "${init_args[@]}"
      ;;
    stdout)
      tf_exec_invoke "${work_dir}" "${print_command}" "${init_args[@]}" >/dev/null
      ;;
    silent)
      tf_exec_invoke "${work_dir}" "${print_command}" "${init_args[@]}" >/dev/null 2>&1
      ;;
    *)
      echo "Error: unknown Terraform init mode '${mode}'" >&2
      return 1
      ;;
  esac
}

# Run one adapter-prepared unit. Configuration (all optional):
#   TF_EXEC_PRINT_COMMANDS=1
#   TF_EXEC_AUTO_INIT_INPUT_FALSE=1
#   TF_EXEC_BACKEND_IF_EXISTS=0
#   TF_EXEC_STATE_INIT_MODE=normal
#   TF_EXEC_OUTPUT_INIT_MODE=none
#   TF_EXEC_OUTPUT_INIT_PRINT=<TF_EXEC_PRINT_COMMANDS>
#   TF_EXEC_MUTATION_COMPACT=0
#   TF_EXEC_GUARD_TIMING=before (or after-init)
#   TF_EXEC_BEFORE_ORDINARY_FN=<adapter callback>
tf_exec_run_prepared_unit() {
  local work_dir=$1
  local backend_config=$2
  local command=$3
  shift 3
  local -a command_args=("$@")
  local -a ordinary_args=()
  local init_mode=none
  local print_commands="${TF_EXEC_PRINT_COMMANDS:-0}"
  local init_print="${TF_EXEC_PRINT_COMMANDS:-0}"
  local guard_timing="${TF_EXEC_GUARD_TIMING:-before}"

  if [ "${command}" = "init" ]; then
    if [ "${guard_timing}" = "before" ]; then
      tf_exec_guard_prepared_command "${command}" || return $?
    fi
    if [ -n "${TF_EXEC_BEFORE_ORDINARY_FN:-}" ]; then
      "${TF_EXEC_BEFORE_ORDINARY_FN}" "${command}" ${command_args[@]+"${command_args[@]}"} || return $?
    fi
    if [ "${guard_timing}" = "after-init" ]; then
      tf_exec_guard_prepared_command "${command}" || return $?
    fi
    ordinary_args=(init)
    if [ "${TF_EXEC_EXPLICIT_INIT_INPUT_FALSE:-0}" -eq 1 ]; then
      ordinary_args+=(-input=false)
    fi
    ordinary_args+=(-reconfigure)
    if [ -n "${backend_config}" ] \
      && { [ "${TF_EXEC_BACKEND_IF_EXISTS:-0}" -eq 0 ] || [ -f "${backend_config}" ]; }; then
      ordinary_args+=(-backend-config="${backend_config}")
    fi
    ordinary_args+=(${command_args[@]+"${command_args[@]}"})
    tf_exec_invoke "${work_dir}" "${print_commands}" ${ordinary_args[@]+"${ordinary_args[@]}"}
    return
  fi

  case "${command}" in
    plan|apply|validate|console|import|destroy|refresh)
      init_mode=normal
      ;;
    state)
      init_mode="${TF_EXEC_STATE_INIT_MODE:-normal}"
      ;;
    output)
      init_mode="${TF_EXEC_OUTPUT_INIT_MODE:-none}"
      init_print="${TF_EXEC_OUTPUT_INIT_PRINT:-${print_commands}}"
      ;;
  esac

  if [ "${guard_timing}" = "before" ]; then
    tf_exec_guard_prepared_command "${command}" || return $?
  fi
  # Batch callers may invoke this function in a conditional or with errexit off.
  tf_exec_run_auto_init "${work_dir}" "${backend_config}" "${init_mode}" "${init_print}" || return $?
  if [ "${guard_timing}" = "after-init" ]; then
    tf_exec_guard_prepared_command "${command}" || return $?
  fi

  case "${command}" in
    plan|apply)
      wrapper_feature_run_plan_apply "${work_dir}" "${command}" ${command_args[@]+"${command_args[@]}"}
      ;;
    *)
      if [ -n "${TF_EXEC_BEFORE_ORDINARY_FN:-}" ]; then
        "${TF_EXEC_BEFORE_ORDINARY_FN}" "${command}" ${command_args[@]+"${command_args[@]}"} || return $?
      fi
      ordinary_args=(${command_args[@]+"${command_args[@]}"})
      case "${command}" in
        destroy|refresh)
          if [ "${TF_EXEC_MUTATION_COMPACT:-0}" -eq 1 ]; then
            ordinary_args=(-compact-warnings ${ordinary_args[@]+"${ordinary_args[@]}"})
          fi
          ;;
      esac
      tf_exec_invoke "${work_dir}" "${print_commands}" "${command}" ${ordinary_args[@]+"${ordinary_args[@]}"}
      ;;
  esac
}
