#!/usr/bin/env bash
# Wrapper feature catalogue — data only (no functions). SSOT for menu + plan behaviour.
# Included in the portable wrapper bundle.
#
# Override in repo-local tf/terraform.config.sh (template) or env without editing this file.

# Plan file directory under TF_WRAPPER_REPO_ROOT / TF_CONFIG_REPO_ROOT
TF_FEATURE_PLAN_DIR="${TF_FEATURE_PLAN_DIR:-tmp/terraform-plans}"
# Default cmd for -i, bare tf, batch preselect without flags, -it alone (--menu).
# Overrides only: -ia apply · -ip plan · -io/-ioj output · literal plan|apply on CLI (non-menu).
TF_FEATURE_INTERACTIVE_DEFAULT="${TF_FEATURE_INTERACTIVE_DEFAULT:-plan}"

# Include "-refresh=false -lock=false" in plan menu (concurrent read-only plans)
TF_FEATURE_MENU_PLAN_WITH_LOCK="${TF_FEATURE_MENU_PLAN_WITH_LOCK:-1}"

# --- Interactive menu labels (order matters) ---
TF_FEATURE_MENU_PLAN=(
  "-refresh=false (default)"
  "-refresh=false --save-plan (review before apply)"
  "-refresh-only -detailed-exitcode (drift check)"
  "-refresh=false -parallelism=1"
  "-parallelism=1"
  "none"
)

TF_FEATURE_MENU_APPLY_DESTROY_REFRESH=(
  "-refresh=false (default)"
  "-refresh=false --save-plan (review then apply)"
  "-refresh-only (sync state, no config apply)"
  "-refresh=false -parallelism=1"
  "-parallelism=1"
  "none"
)

TF_FEATURE_MENU_OUTPUT=(
  "none (default)"
  "-json"
)

TF_FEATURE_MENU_DEFAULT=(
  "none (default)"
  "-refresh=false"
)
