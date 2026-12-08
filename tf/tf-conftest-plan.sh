#!/usr/bin/env bash
# Conftest (OPA) on terraform plan JSON when <stack>/policies/*.rego exists.
# Bash 3.2–safe. Disable with TF_CONFTEST_AUTO=0 when policies are not required.
#
# TF_CONFTEST_AUTO=0     skip conftest entirely
# TF_CONFTEST_SKIP=1     run conftest; log violations but do not fail plan/apply

TF_CONFTEST_PLAN_EXTRA_FLAGS=()
TF_CONFTEST_TMP_PLAN=""

_tf_conftest_root="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

# 0 = ok, 1 = missing and install failed
tf_conftest_ensure_cli() {
	if command -v conftest >/dev/null 2>&1; then
		return 0
	fi
	local install_sh="${_tf_conftest_root}/install.sh"
	if [ ! -f "${install_sh}" ]; then
		return 1
	fi
	log "Conftest: not in PATH — running tf install conftest"
	if ! bash "${install_sh}" conftest; then
		return 1
	fi
	command -v conftest >/dev/null 2>&1
}

_tf_conftest_skip_block() {
	local raw="${TF_CONFTEST_SKIP:-}"
	raw="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
	case "$raw" in
		1 | true | yes | on) return 0 ;;
		*) return 1 ;;
	esac
}

tf_conftest_stack_enabled() {
	local chdir=$1
	local policies_dir="${chdir}/policies"
	[ -d "${policies_dir}" ] || return 1
	compgen -G "${policies_dir}"/*.rego >/dev/null
}

tf_conftest_user_has_out() {
	local arg
	for arg in "$@"; do
		case "${arg}" in
			-out | -out=*)
				return 0
				;;
		esac
	done
	return 1
}

# Return 0 for changes, 1 for no changes, or 2 when the plan cannot be checked.
tf_conftest_plan_has_changes() {
	local chdir=$1
	local plan_file=$2
	local changes

	if ! command -v jq >/dev/null 2>&1; then
		log "Error: jq is required to check the saved plan (run: tf install)"
		return 2
	fi
	if [ -f "${plan_file}" ] && changes="$(set -o pipefail
		terraform -chdir="${chdir}" show -json "${plan_file}" 2>/dev/null |
			jq -r 'select(type == "object" and has("planned_values")) |
				[.resource_changes[]?.change.actions, .output_changes[]?.actions] |
				any(. != ["no-op"])')"; then
		case "${changes}" in
			true) return 0 ;;
			false) return 1 ;;
		esac
	fi
	log "Error: could not inspect the saved plan for policy checks"
	return 2
}

# plan|apply: ensure -out unless user/--save-plan already set TF_PLAN_OUTPUT.
tf_conftest_prepare_plan_out() {
	local chdir=$1
	local command=$2
	shift 2

	TF_CONFTEST_PLAN_EXTRA_FLAGS=()
	TF_CONFTEST_TMP_PLAN=""

	case "${command}" in
		plan | apply) ;;
		*)
			return 0
			;;
	esac

	[ "${TF_CONFTEST_AUTO:-1}" = "0" ] && return 0
	tf_conftest_stack_enabled "${chdir}" || return 0
	[ -n "${TF_PLAN_OUTPUT:-}" ] && return 0
	tf_conftest_user_has_out "$@" && return 0

	TF_CONFTEST_TMP_PLAN="$(mktemp -t tf-conftest-plan.XXXXXX.tfplan)"
	chmod 600 "${TF_CONFTEST_TMP_PLAN}"
	TF_PLAN_OUTPUT="${TF_CONFTEST_TMP_PLAN}"
	TF_CONFTEST_PLAN_EXTRA_FLAGS=("-out=${TF_CONFTEST_TMP_PLAN}" -no-color)
	log "Conftest: plan -out ${TF_CONFTEST_TMP_PLAN}"
}

tf_conftest_run_plan() {
	local chdir=$1
	local resolved="${2:-${TF_PLAN_OUTPUT:-}}"

	[ "${TF_CONFTEST_AUTO:-1}" = "0" ] && return 0
	tf_conftest_stack_enabled "${chdir}" || return 0

	[ -n "${resolved}" ] || {
		log "Error: conftest needs a plan file (-out or --save-plan)"
		return 1
	}
	[ -f "${resolved}" ] || {
		log "Error: conftest plan file missing: ${resolved}"
		return 1
	}

	local changes_status=0
	tf_conftest_plan_has_changes "${chdir}" "${resolved}" || changes_status=$?
	case "${changes_status}" in
		0) tf_conftest_test_plan "${chdir}" "${resolved}" ;;
		1) log "Conftest: skipped (no plan changes)" ;;
		*) return 1 ;;
	esac
}

tf_conftest_test_plan() {
	local chdir=$1
	local plan_file=$2

	if ! tf_conftest_ensure_cli; then
		log "Error: policies/*.rego present but conftest not available (run: tf install)"
		return 1
	fi

	local policies_dir="${chdir}/policies"
	log "Conftest: ${policies_dir}"
	if terraform -chdir="${chdir}" show -json "${plan_file}" | conftest test -p "${policies_dir}" -; then
		return 0
	fi
	if _tf_conftest_skip_block; then
		log "WARN: Conftest failed — TF_CONFTEST_SKIP=1, continuing plan/apply"
		return 0
	fi
	return 1
}

tf_conftest_cleanup_tmp() {
	if [ -n "${TF_CONFTEST_TMP_PLAN:-}" ]; then
		rm -f "${TF_CONFTEST_TMP_PLAN}"
		TF_CONFTEST_TMP_PLAN=""
	fi
}

tf_conftest_apply_required() {
	[ "${TF_CONFTEST_AUTO:-1}" != "0" ] && tf_conftest_stack_enabled "$1"
}

tf_conftest_apply_gated() {
	local chdir=$1
	shift
	local -a extra=("$@")
	local -a compact=(-compact-warnings)
	local tmp_plan
	local ec=0
	local answer

	tmp_plan="$(mktemp -t tf-conftest-apply.XXXXXX.tfplan)"
	chmod 600 "${tmp_plan}"

	if declare -F tf_feature_print_cmd >/dev/null 2>&1; then
		tf_feature_print_cmd "${chdir}" plan -input=false ${compact[@]+"${compact[@]}"} -out="${tmp_plan}" -no-color ${extra[@]+"${extra[@]}"}
	else
		log "> terraform -chdir=${chdir} plan -input=false … -out=${tmp_plan}"
	fi
	terraform -chdir="${chdir}" plan -input=false ${compact[@]+"${compact[@]}"} -out="${tmp_plan}" -no-color ${extra[@]+"${extra[@]}"} >&2 || ec=$?
	if [ "${ec}" -ne 0 ] && [ "${ec}" -ne 2 ]; then
		rm -f "${tmp_plan}"
		return "${ec}"
	fi

	tf_review_saved_plan "${chdir}" "${tmp_plan}" temporary

	local changes_status=0
	tf_conftest_plan_has_changes "${chdir}" "${tmp_plan}" || changes_status=$?
	case "${changes_status}" in
		1)
			log "No plan changes; skipping conftest and apply"
			rm -f "${tmp_plan}"
			return 0
			;;
		2)
			rm -f "${tmp_plan}"
			return 1
			;;
	esac

	if ! tf_conftest_test_plan "${chdir}" "${tmp_plan}"; then
		rm -f "${tmp_plan}"
		return 1
	fi

	printf 'Apply this policy-approved plan? [y/N] ' >&2
	if ! read -r answer </dev/tty 2>/dev/null; then
		answer=""
	fi
	case "${answer}" in
		y | Y | yes | YES) ;;
		*)
			log "Apply cancelled."
			rm -f "${tmp_plan}"
			return 0
			;;
	esac

	if declare -F tf_feature_print_cmd >/dev/null 2>&1; then
		tf_feature_print_cmd "${chdir}" apply ${compact[@]+"${compact[@]}"} "${tmp_plan}"
	else
		log "> terraform -chdir=${chdir} apply ${tmp_plan}"
	fi
	local apply_ec=0
	terraform -chdir="${chdir}" apply ${compact[@]+"${compact[@]}"} "${tmp_plan}" || apply_ec=$?
	rm -f "${tmp_plan}"
	return "${apply_ec}"
}
