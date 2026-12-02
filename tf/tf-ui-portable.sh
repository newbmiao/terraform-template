#!/usr/bin/env bash
# Portable CLI and interactive-menu helpers.

tf_interactive_default_command() {
  case "${TF_FEATURE_INTERACTIVE_DEFAULT:-plan}" in
    plan|apply) printf '%s\n' "${TF_FEATURE_INTERACTIVE_DEFAULT:-plan}" ;;
    *)
      log "Error: TF_FEATURE_INTERACTIVE_DEFAULT must be plan or apply"
      return 1
      ;;
  esac
}

menu_confirm_step() {
  MENU_TRAIL+=("$1: $2")
}

menu_show_trail() {
  [ "${#MENU_TRAIL[@]}" -gt 0 ] || return 0
  log "Confirmed:"
  local line
  for line in "${MENU_TRAIL[@]}"; do
    log "  ✓ ${line}"
  done
  log
}

tf_menu_banner() {
  local title=$1
  local step=$2
  clear >/dev/tty 2>/dev/null || true
  log "${title}"
  log
  menu_show_trail
  log "Step: ${step}"
  log "  ↑/↓ navigate · type to filter · Enter select · Esc cancel"
  log
}

tf_menu_fzf_available() {
  if [ -z "${MENU_USE_FZF:-}" ]; then
    command -v fzf >/dev/null 2>&1 && MENU_USE_FZF=1 || MENU_USE_FZF=0
  fi
  [ "${MENU_USE_FZF}" = "1" ]
}

tf_menu_strip_choice_control_sequences() {
  printf '%s\n' "$1" \
    | tr -d '\r' \
    | sed $'s/\x1b\\[[0-9;]*[a-zA-Z]//g' \
    | sed '/^$/d'
}

menu_numbered_one() {
  local -a items=("$@")
  local i=1 item choice

  for item in "${items[@]}"; do
    printf "%3d. %s\n" "$i" "$item" >&2
    i=$((i + 1))
  done
  log
  printf "❯ " >&2
  read -r choice </dev/tty || true
  if [[ ! "${choice}" =~ ^[0-9]+$ ]] || [ "${choice}" -lt 1 ] || [ "${choice}" -gt "${#items[@]}" ]; then
    log "Cancelled."
    return 130
  fi
  printf '%s\n' "${items[$((choice - 1))]}"
}
