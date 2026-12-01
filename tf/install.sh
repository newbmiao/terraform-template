#!/usr/bin/env bash
# Brew CLI deps + repo tf setup for wrapper and pre-commit (.pre-commit-config.yaml).
# Usage: ./tf/install.sh [all|conftest|hooks]
#        ./tf.sh install
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
TF_DIR="${SCRIPT_DIR}"

usage() {
	cat <<EOF
Usage: $0 [all|conftest|hooks]

  all (default)  Wrapper + pre-commit CLIs; tfenv/tflint symlinks when repo has .pre-commit-config.yaml
  conftest       conftest only (plan policies/*.rego)
  hooks          pre-commit install (commit + push + commit-msg); run after all
EOF
}

log() {
	echo "$@" >&2
}

brew_tap_once() {
	local tap=$1
	if brew tap 2>/dev/null | grep -qFx "${tap}"; then
		return 0
	fi
	log "tf install: brew tap ${tap}"
	brew tap "${tap}"
}

brew_install_missing() {
	local -a tokens=("$@")
	local -a need=()
	local token

	if ! command -v brew >/dev/null 2>&1; then
		log "Error: Homebrew not found (https://brew.sh)."
		return 1
	fi

	for token in "${tokens[@]}"; do
		case "${token}" in
			conftest)
				command -v conftest >/dev/null || need+=("conftest")
				;;
			jq)
				command -v jq >/dev/null || need+=("jq")
				;;
			ripgrep)
				command -v rg >/dev/null || need+=("ripgrep")
				;;
			fzf)
				command -v fzf >/dev/null || need+=("fzf")
				;;
			pre-commit)
				command -v pre-commit >/dev/null || need+=("pre-commit")
				;;
			checkov)
				command -v checkov >/dev/null || need+=("checkov")
				;;
			terraform-docs)
				command -v terraform-docs >/dev/null || need+=("terraform-docs")
				;;
			tfenv)
				command -v tfenv >/dev/null || need+=("tfenv")
				;;
			go)
				command -v go >/dev/null || need+=("go")
				;;
			tflint)
				command -v tflint >/dev/null || need+=("__tflint_tap__")
				;;
			tfpolicy)
				command -v tfpolicy >/dev/null || need+=("__tfpolicy_tap__")
				;;
			*)
				log "Error: unknown install token ${token}"
				return 1
				;;
		esac
	done

	if [ ${#need[@]} -eq 0 ]; then
		return 0
	fi

	local -a brew_args=()
	for token in "${need[@]}"; do
		case "${token}" in
			__tflint_tap__)
				brew_tap_once "terraform-linters/tap"
				brew_args+=("terraform-linters/tap/tflint")
				;;
			__tfpolicy_tap__)
				brew_tap_once "hashicorp/tap"
				brew_args+=("hashicorp/tap/tfpolicy")
				;;
			*)
				brew_args+=("${token}")
				;;
		esac
	done

	log "tf install: brew install ${brew_args[*]}"
	brew install "${brew_args[@]}"
}

install_wrapper_and_precommit_bins() {
	local -a tools=(
		conftest jq ripgrep fzf
		pre-commit checkov terraform-docs tfenv go tflint tfpolicy
	)

	if ! brew_install_missing "${tools[@]}"; then
		return 1
	fi

	if ! command -v tfpolicy >/dev/null 2>&1; then
		log "WARN: tfpolicy not in PATH — tf/tfpolicy pre-commit hook skips until installed"
	fi

	local miss=0
	local t
	for t in conftest jq rg fzf pre-commit checkov terraform-docs tfenv go tflint; do
		if ! command -v "${t}" >/dev/null 2>&1; then
			log "Error: ${t} still missing after install"
			miss=1
		fi
	done
	[ "${miss}" -eq 0 ] || return 1
	log "tf install: CLI tools OK"
}

install_repo_tf_setup() {
	[ -f "${ROOT}/.pre-commit-config.yaml" ] || return 0

	if [[ -f "${TF_DIR}/.terraform-version" ]]; then
		TF_VER="$(tr -d '[:space:]' <"${TF_DIR}/.terraform-version")"
		log "tf install: link ${ROOT}/.terraform-version → tf/.terraform-version"
		ln -sfn "tf/.terraform-version" "${ROOT}/.terraform-version"
		if command -v tfenv >/dev/null 2>&1; then
			log "tf install: tfenv install ${TF_VER} && tfenv use"
			tfenv install "${TF_VER}" 2>/dev/null || true
			tfenv use "${TF_VER}"
		fi
	fi

	if [[ -d "${TF_DIR}/.tflint.d/policies" ]]; then
		log "tf install: link ~/.tflint.d/policies → tf/.tflint.d/policies"
		mkdir -p "${HOME}/.tflint.d"
		ln -sfn "${TF_DIR}/.tflint.d/policies" "${HOME}/.tflint.d/policies"
	fi

	if [[ -f "${TF_DIR}/.tflint.hcl" ]] && command -v tflint >/dev/null 2>&1; then
		log "tf install: tflint --init"
		(cd "${ROOT}" && tflint --init --config="${TF_DIR}/.tflint.hcl")
	fi
}

install_precommit_hooks() {
	if ! command -v pre-commit >/dev/null 2>&1; then
		log "Error: pre-commit not in PATH — run: tf install"
		return 1
	fi

	log "tf install: pre-commit install (commit + push + commit-msg)"
	(cd "${ROOT}" && pre-commit install --hook-type pre-commit --hook-type pre-push --hook-type commit-msg)

	local tf_tricks="${ROOT}/.tf-tricks/terraform-tricks"
	if [[ -f "${tf_tricks}/.pre-commit-config.yaml" ]]; then
		log "tf install: pre-commit install (terraform-tricks)"
		(cd "${tf_tricks}" && pre-commit install --hook-type pre-commit)
	fi

	log "tf install: pre-commit install-hooks"
	(cd "${ROOT}" && pre-commit install-hooks)
}

print_versions() {
	local b
	for b in conftest jq rg fzf pre-commit checkov terraform-docs tfenv tflint go terraform tfpolicy; do
		if command -v "${b}" >/dev/null 2>&1; then
			"${b}" --version 2>/dev/null | head -n1 >&2 || true
		fi
	done
}

MODE="${1:-all}"
case "${MODE}" in
	-h | --help | help)
		usage
		exit 0
		;;
	all | "")
		install_wrapper_and_precommit_bins
		install_repo_tf_setup
		print_versions
		log "Hooks: tf install hooks"
		;;
	conftest)
		brew_install_missing conftest
		command -v conftest >/dev/null && conftest --version >&2 || true
		;;
	hooks)
		install_precommit_hooks
		;;
	*)
		usage >&2
		exit 1
		;;
esac
