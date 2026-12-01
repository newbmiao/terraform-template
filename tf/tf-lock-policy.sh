#!/usr/bin/env bash
# Command policy — SSOT for wrapper CLI safety (no stack/menu logic here).
# Wired through stack dispatch and plan/apply feature routing.
# Scope: repo-root tf.sh → tf-base.sh (not base/infra/terraform.sh).
#
# Rules (TF_POLICY_*=0 disables each):
#   destroy           blocked unless TF_ALLOW_DESTROY=1; requires -target (default)
#   -auto-approve     apply | destroy
#   -lock=false      apply | destroy | refresh | import | taint | untaint | force-unlock | state rm|mv|push
#   -replace          plan | apply | … (any cmd) requires at least one -target
# Read-only: plan | validate | fmt | output | state list|show|… may use -lock=false

# Per-policy enable (1 = enforce, default when unset). Disable: export VAR=0
#   TF_POLICY_BLOCK_DESTROY        block destroy unless TF_ALLOW_DESTROY=1 (default on)
#   TF_ALLOW_DESTROY               set to 1|yes to run destroy (one shell/session)
#   TF_POLICY_DESTROY_REQUIRES_TARGET  destroy requires at least one -target (default on)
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
      -lock=false | -lock=0) return 0 ;;
    esac
  done
  return 1
}

_tf_flags_has_auto_approve() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -auto-approve) return 0 ;;
    esac
  done
  return 1
}

_tf_flags_has_replace() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -replace | -replace=*) return 0 ;;
    esac
  done
  return 1
}

_tf_flags_has_target() {
  local arg
  for arg in "$@"; do
    case "${arg}" in
      -target | -target=*) return 0 ;;
    esac
  done
  return 1
}

_tf_destroy_allowed() {
	local raw="${TF_ALLOW_DESTROY:-}"
	raw="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
	case "$raw" in
		1 | true | yes | on) return 0 ;;
		*) return 1 ;;
	esac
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

# enforce_tf_policy <command> [flag ...]
# Exits 1 when an enabled command policy matches.
enforce_tf_policy() {
	local command=$1
	shift

	if [[ "${command}" == destroy ]] &&
		_tf_policy_enabled TF_POLICY_BLOCK_DESTROY &&
		! _tf_destroy_allowed; then
		_tf_lock_log "Error: destroy is blocked — set TF_ALLOW_DESTROY=1 after explicit approval."
		_tf_lock_log "  Example: TF_ALLOW_DESTROY=1 tf b waf destroy -target=…"
		_tf_lock_log "  Disable permanently: TF_POLICY_BLOCK_DESTROY=0"
		exit 1
	fi

	if [[ "${command}" == destroy ]] &&
		_tf_policy_enabled TF_POLICY_DESTROY_REQUIRES_TARGET &&
		! _tf_flags_has_target "$@"; then
		_tf_lock_log "Error: destroy requires -target (scoped destroy only)."
		_tf_lock_log "  Example: TF_ALLOW_DESTROY=1 tf b waf destroy -target='azurerm_cdn_frontdoor_origin.waf[\"key\"]'"
		_tf_lock_log "  Disable: TF_POLICY_DESTROY_REQUIRES_TARGET=0"
		exit 1
	fi

	if [[ "${command}" == apply || "${command}" == destroy ]] &&
    _tf_policy_enabled TF_POLICY_BLOCK_AUTO_APPROVE &&
    _tf_flags_has_auto_approve "$@"; then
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
