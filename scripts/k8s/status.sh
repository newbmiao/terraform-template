#!/usr/bin/env bash
# Rank pods by CPU or memory usage.
set -euo pipefail

usage() {
  printf '%s\n' \
    'Usage: ./ops.sh k8s status [context] [namespace] [-a] [-n count] [--sort-by=cpu|mem] [--nodes]' \
    'Defaults to the current namespace and the top 20 pods by CPU.'
}

invalid_args() {
  usage >&2
  exit 2
}

include_nodes=0
all_namespaces=0
sort_by=cpu
limit=20
positionals=()
while [[ "$#" -gt 0 ]]; do
  case "$1" in
    -h | --help) usage; exit 0 ;;
    -a | --all-namespaces) all_namespaces=1 ;;
    --nodes) include_nodes=1 ;;
    -n)
      [[ "$#" -ge 2 ]] || invalid_args
      shift
      limit="$1"
      ;;
    --sort-by=*) sort_by="${1#*=}" ;;
    --sort-by)
      [[ "$#" -ge 2 ]] || invalid_args
      shift
      sort_by="$1"
      ;;
    -*) invalid_args ;;
    *) positionals+=("$1") ;;
  esac
  shift
done

case "$sort_by" in
  cpu | memory) ;;
  mem) sort_by=memory ;;
  *) invalid_args ;;
esac
[[ "$limit" =~ ^[1-9][0-9]*$ && -z "${positionals[2]+extra}" ]] || invalid_args

context="${positionals[0]:-}"
namespace="${positionals[1]:-}"
if [[ "$all_namespaces" == 1 && -n "$namespace" ]]; then
  printf '%s\n' 'Choose either -a or a namespace.' >&2
  exit 2
fi

if ! command -v kubectl >/dev/null 2>&1; then
  printf '%s\n' 'kubectl is required for Kubernetes checks.' >&2
  exit 1
fi

if [[ "$all_namespaces" == 0 && -z "$namespace" ]]; then
  config_args=(config view --minify -o 'jsonpath={.current-context}{"\t"}{.contexts[0].context.namespace}')
  if [[ -n "$context" ]]; then
    config_args=("--context=$context" "${config_args[@]}")
  fi
  selection="$(kubectl "${config_args[@]}")" || exit 1
  IFS=$'\t' read -r context namespace <<< "$selection"
  namespace="${namespace:-default}"
elif [[ -z "$context" ]]; then
  context="$(kubectl config current-context)" || exit 1
fi
if [[ -z "$context" ]]; then
  printf '%s\n' 'No current Kubernetes context is configured.' >&2
  exit 1
fi

kubectl_command=(kubectl "--context=$context" --request-timeout=10s)
scope="--namespace=$namespace"
if [[ "$all_namespaces" == 1 ]]; then
  scope=--all-namespaces
  namespace=all
fi
status=0

limit_rows() {
  awk -v limit="$limit" 'NR <= limit + 1'
}

printf 'Context: %s | Namespace: %s\n' "$context" "$namespace"
if ! "${kubectl_command[@]}" top pods "$scope" "--sort-by=$sort_by" | limit_rows; then
  printf '%s\n' 'Metrics unavailable. Showing pod status.' >&2
  "${kubectl_command[@]}" get pods "$scope" | limit_rows || status=1
fi

if [[ "$include_nodes" == 1 ]]; then
  printf '\nNode status\n'
  "${kubectl_command[@]}" get nodes || status=1
fi

exit "$status"
