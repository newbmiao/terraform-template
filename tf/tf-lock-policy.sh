#!/usr/bin/env bash
# Command policy — SSOT for wrapper CLI safety (no stack/menu logic here).
# Wired through stack dispatch and plan/apply feature routing.
# Loaded by the portable wrapper library; stack adapters call enforce_tf_policy.
#
# Rules (only the policies listed below are configurable):
#   destroy mode      always blocked for destroy and apply -destroy
#   -auto-approve     apply
#   -lock=false      apply | destroy | refresh | import | taint | untaint | force-unlock | state rm|mv|push
#   -replace          plan | apply | … (any cmd) requires at least one -target
# Read-only: plan | validate | fmt | output | state list|show|… may use -lock=false

# Per-policy enable (1 = enforce, default when unset). Disable: export VAR=0
#   TF_POLICY_BLOCK_AUTO_APPROVE   block -auto-approve on apply|destroy
#   TF_POLICY_BLOCK_LOCK_FALSE     block -lock=false on state-mutating commands
#   TF_POLICY_REQUIRE_REPLACE_TARGET require -target when -replace is used

_tf_lock_log() {
  echo "$@" >&2
}

# _tf_policy_enabled <varname> — true unless explicitly 0|false|no|off (case-insensitive)
_tf_policy_enabled() {
  local name=$1
  local raw="${!name-1}"
  raw="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
  case "$raw" in
    '' | 1 | true | yes | on) return 0 ;;
    *) return 1 ;;
  esac
}

_tf_flags_has_lock_false() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -lock=* | --lock=*)
        case "${arg#*=}" in
          0 | f | F | false | False | FALSE) return 0 ;;
        esac
        ;;
    esac
  done
  return 1
}

_tf_flags_has_enabled_bool() {
  local flag=$1
  shift
  local arg
  for arg in "$@"; do
    case "${arg}" in
      "-${flag}" | "--${flag}") return 0 ;;
      "-${flag}="* | "--${flag}="*)
        case "${arg#*=}" in
          1 | t | T | true | True | TRUE) return 0 ;;
        esac
        ;;
    esac
  done
  return 1
}

_tf_flags_has_replace() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -replace | -replace=* | --replace | --replace=*) return 0 ;;
    esac
  done
  return 1
}

_tf_flags_has_target() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -target | -target=* | --target | --target=*) return 0 ;;
    esac
  done
  return 1
}

_tf_apply_env_has_destroy() {
  local args="$1 $2"
  local flag='(^|[[:space:]])--?destroy(=(1|t|T|true|True|TRUE))?([[:space:]]|$)'

  # Terraform also reads arguments from the environment. Check quoted and
  # escaped spellings without evaluating any shell input.
  args=${args//\'/}
  args=${args//\"/}
  args=${args//\\/}
  [[ "${args}" =~ ${flag} ]]
}

_tf_command_mutates_state() {
  local command=$1
  shift

  case "${command}" in
    apply | destroy | refresh | import | taint | untaint | force-unlock)
      return 0
      ;;
    state)
      case "${1-}" in
        mv | rm | push) return 0 ;;
      esac
      ;;
  esac
  return 1
}

guard_state_mutation() {
  local command=$1
  shift
  local help_cmd="${TF_HELP_CMD:-./tf.sh}"

  [ "${command}" = "state" ] || return 0
  [ $# -gt 0 ] || return 0

  case "$1" in
    rm | mv | push | pull)
      if [ "${TF_STATE_CONFIRM:-}" != "yes" ]; then
        _tf_lock_log "Error: terraform state $1 blocked — set TF_STATE_CONFIRM=yes after explicit approval"
        _tf_lock_log "  Example: TF_STATE_CONFIRM=yes ${help_cmd} … state $1 …"
        exit 1
      fi
      ;;
  esac
}

# enforce_tf_policy <command> [flag ...]
# Exits 1 when an enabled command policy matches.
enforce_tf_policy() {
	local command=$1
	shift
  if [[ "${command}" == destroy ]] ||
    { [[ "${command}" == apply ]] &&
      { _tf_flags_has_enabled_bool destroy "$@" ||
        _tf_apply_env_has_destroy "${TF_CLI_ARGS:-}" "${TF_CLI_ARGS_apply:-}"; }; }; then
    _tf_lock_log "Error: destroy and apply -destroy are disabled. Use plan -destroy for a preview."
    exit 1
  fi

  if [[ "${command}" == apply ]] &&
    _tf_policy_enabled TF_POLICY_BLOCK_AUTO_APPROVE &&
    _tf_flags_has_enabled_bool auto-approve "$@"; then
    _tf_lock_log "Error: -auto-approve is blocked for ${command} — run interactively and review the plan."
    _tf_lock_log "  Disable: TF_POLICY_BLOCK_AUTO_APPROVE=0"
    exit 1
  fi

  if _tf_command_mutates_state "${command}" "$@" &&
    _tf_policy_enabled TF_POLICY_BLOCK_LOCK_FALSE &&
    _tf_flags_has_lock_false "$@"; then
    _tf_lock_log "Error: -lock=false is blocked for ${command} — use the state lock (one writer at a time)."
    _tf_lock_log "  Read-only commands may pass -lock=false; mutations must hold the state lock."
    _tf_lock_log "  Disable: TF_POLICY_BLOCK_LOCK_FALSE=0"
    exit 1
  fi

  if _tf_policy_enabled TF_POLICY_REQUIRE_REPLACE_TARGET &&
    _tf_flags_has_replace "$@" &&
    ! _tf_flags_has_target "$@"; then
    _tf_lock_log "Error: -replace requires -target to keep the replacement scope explicit."
    _tf_lock_log "  Example: -replace='ADDRESS' -target='ADDRESS'"
    _tf_lock_log "  Disable: TF_POLICY_REQUIRE_REPLACE_TARGET=0"
    exit 1
  fi
}
