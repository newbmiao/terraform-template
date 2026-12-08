#!/usr/bin/env bash
# Run the repository's lint checks on explicit paths or tracked Terraform files.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
runner=$1
shift

if [ "$#" -gt 0 ]; then
  exec "${ROOT}/${runner}" "$@"
fi

git -C "${ROOT}" ls-files -z -- {base,infra,tf}/'*.tf' {base,infra,tf}/'*.tfvars' "${runner}" |
  xargs -0 "${ROOT}/${runner}"
