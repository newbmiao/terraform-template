#!/usr/bin/env bash
# Run Terraform security scans using the checkout's configuration.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd -P)"
CHECKOV_CONFIG="${TF_CHECKOV_CONFIG:-tf/.checkov.yaml}"
TOOL=${1:-checkov}
SCAN_DIR=${2:-"${REPO}"}

usage() {
  cat <<EOF
Usage: $0 [checkov|tfsec] [path]
Prefer: ./tf.sh checkov [path] | ./tf.sh tfsec [path]
EOF
}

case "${TOOL}" in
  -h|--help|help)
    usage
    exit 0
    ;;
esac

echo "-------------------------------------------------------"
echo "Starting Security Scan using: ${TOOL}"
echo "Target Directory: ${SCAN_DIR}"
echo "-------------------------------------------------------"

case "${TOOL}" in
  checkov)
    # Keep the repository mounted so the config and local modules resolve.
    MOUNTS=(-v "${REPO}:/tf")
    SCAN_DIRS=(/tf/base /tf/infra)
    if [[ -n "${2:-}" ]]; then
      if ! SCAN_DIR="$(CDPATH='' cd -- "${SCAN_DIR}" 2>/dev/null && pwd -P)"; then
        echo "Error: cannot access scan directory: $2" >&2
        exit 1
      fi
      case "${SCAN_DIR}" in
        "${REPO}" | "${REPO}/"*) SCAN_DIRS=("/tf${SCAN_DIR#"${REPO}"}") ;;
        *)
          MOUNTS+=(-v "${SCAN_DIR}:/scan:ro")
          SCAN_DIRS=(/scan)
          ;;
      esac
    fi
    EXIT_CODE=0
    # Checkov can carry Terraform results over between directories in one process.
    for directory in "${SCAN_DIRS[@]}"; do
      case "${directory}" in
        /tf) label=./ ;;
        /tf/*) label="${directory#/tf/}/" ;;
        /scan) label="${SCAN_DIR%/}/" ;;
      esac
      echo "Running Checkov on ${label}..."
      docker run --rm --tty -w /tf "${MOUNTS[@]}" --entrypoint python bridgecrew/checkov \
        /tf/tf/checkov-entrypoint.py --config-file "/tf/${CHECKOV_CONFIG}" \
        --directory "${directory}" || EXIT_CODE=$?
    done
    ;;
  tfsec)
    echo "Running tfsec..."
    if docker run --rm -v "${SCAN_DIR}":/src tfsec/tfsec /src --soft-fail; then
      EXIT_CODE=0
    else
      EXIT_CODE=$?
    fi
    ;;
  *)
    echo "Error: Please specify a valid tool (checkov or tfsec)." >&2
    usage >&2
    exit 1
    ;;
esac

echo "-------------------------------------------------------"
if [ "${EXIT_CODE}" -eq 0 ]; then
  echo "Scan completed successfully!"
else
  echo "Scan found potential issues. Review the output above."
fi
exit "${EXIT_CODE}"
