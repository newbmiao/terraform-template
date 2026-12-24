#!/usr/bin/env bash
# Look up DNS records or check domain verification using the local resolver.
set -euo pipefail

usage() {
  printf '%s\n' \
    'Usage: tfgo ops dns lookup <name> [A|AAAA|CNAME|MX|NS|TXT|SOA|SRV|CAA]' \
    'Omit the record type to check A, CNAME, and _dnsauth TXT.'
}

case "${1:-}" in
  -h | --help) usage; exit 0 ;;
esac

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || [[ ! "$1" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]*$ ]]; then
  usage >&2
  exit 2
fi

check_record() {
  local name="$1" record="$2" exact_owner="${3:-0}" reply
  if ! reply="$(dig -q "$name" -t "$record" +noall +comments +answer +time=3 +tries=1 2>&1)"; then
    printf 'DNS query failed.\n%s\n' "$reply" >&2
    return 1
  fi
  printf '%s\n' "$reply"
  if ! grep -q 'status: NOERROR,' <<< "$reply"; then
    printf '%s\n' 'DNS resolver returned an error.' >&2
    return 1
  fi
  if ! awk -v type="$record" -v name="${name%.}." -v exact_owner="$exact_owner" '
    !/^;/ && $4 == type && (!exact_owner || tolower($1) == tolower(name)) { found = 1 }
    END { exit !found }
  ' <<< "$reply"; then
    printf 'No %s records found for %s.\n' "$record" "$name" >&2
    return 1
  fi
}

check_domain_auth() (
  local domain="$1" results index record
  local names=("$domain" "$domain" "_dnsauth.$domain")
  local types=(A CNAME TXT)
  local pids=()
  local has_address=0 has_auth_txt=0

  results="$(mktemp -d)" || return 1
  trap 'rm -f "$results"/{A,CNAME,TXT}.{out,err}; rmdir "$results"' EXIT

  for index in "${!types[@]}"; do
    record="${types[$index]}"
    check_record "${names[$index]}" "$record" 1 > "$results/$record.out" 2> "$results/$record.err" &
    pids+=("$!")
  done

  for index in "${!types[@]}"; do
    record="${types[$index]}"
    if wait "${pids[$index]}"; then
      if [[ "$record" == TXT ]]; then
        has_auth_txt=1
      else
        has_address=1
      fi
    fi
    printf '\n%s records for %s\n' "$record" "${names[$index]}"
    cat "$results/$record.out"
    cat "$results/$record.err" >&2
  done

  [[ "$has_address" == 1 && "$has_auth_txt" == 1 ]]
)

record="$(printf '%s' "${2:---domain-auth}" | tr '[:lower:]' '[:upper:]')"
case "$record" in
  A | AAAA | CNAME | MX | NS | TXT | SOA | SRV | CAA | --DOMAIN-AUTH) ;;
  *) usage >&2; exit 2 ;;
esac

if ! command -v dig >/dev/null 2>&1; then
  printf '%s\n' 'dig is required for DNS checks.' >&2
  exit 1
fi

if [[ "$record" == --DOMAIN-AUTH ]]; then
  check_domain_auth "$1"
else
  check_record "$1" "$record"
fi
