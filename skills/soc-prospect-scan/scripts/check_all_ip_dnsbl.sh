#!/bin/bash
# check_all_ip_dnsbl.sh — All-public-IP DNSBL reputation check
# Checks every discovered IP (not just MX) against multiple DNSBL providers
# Usage: ./check_all_ip_dnsbl.sh <ip1> [ip2] [ip3] ...
#   or: cat ips.txt | ./check_all_ip_dnsbl.sh
# Output: JSON

unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

# Collect IPs from args or stdin
IPS=()
if [[ -n "$1" ]]; then
  IPS=("$@")
else
  # Read IPs from stdin (one per line)
  while IFS= read -r line; do
    [[ -n "$line" ]] && IPS+=("$line")
  done
fi

if [[ ${#IPS[@]} -eq 0 ]]; then
  echo '{"domain_or_ips": [], "total_ips": 0, "blacklisted_count": 0, "risk": "INFO", "risk_score": 0, "note": "No IPs provided"}'
  exit 0
fi

echo "[DNSBL] Checking ${#IPS[@]} IPs against DNSBL databases..." >&2

# ─── DNSBL Zones ───
DNSBL_SERVERS=(
  "zen.spamhaus.org"       # Spamhaus ZEN (combined SBL+XBL+PBL)
  "bl.spamcop.net"         # SpamCop
  "dnsbl.sorbs.net"        # SORBS
  "b.barracudacentral.org" # Barracuda
  "bl.deadbeef.com"        # Dead Beef
)

# ─── Rate limiting ───
MAX_PARALLEL=8
SEMAPHORE="/tmp/dnsbl_sem_$$"
declare -a PIDS=()

acquire() {
  while [[ -f "$SEMAPHORE" ]]; do sleep 0.05; done
  echo "x" > "$SEMAPHORE"
}
release() { rm -f "$SEMAPHORE"; }

wait_for_slot() {
  while [[ ${#PIDS[@]} -ge $MAX_PARALLEL ]]; do
    sleep 0.1
    local new_pids=()
    for pid in "${PIDS[@]}"; do
      kill -0 "$pid" 2>/dev/null && new_pids+=("$pid")
    done
    PIDS=("${new_pids[@]}")
  done
}

# ─── Results storage ───
RESULTS_TMP=$(mktemp)
> "$RESULTS_TMP"

# ─── Check single IP against all DNSBLs ───
check_ip_dnsbl() {
  local ip="$1"
  local reversed
  reversed=$(echo "$ip" | awk -F. '{print $4"."$3"."$2"."$1}')

  for dnsbl in "${DNSBL_SERVERS[@]}"; do
    local query="${reversed}.${dnsbl}"
    local result
    result=$(dig +short "$query" +time=3 +tries=1 2>/dev/null | tail -1 || echo "TIMEOUT")

    if [[ -n "$result" && "$result" != "TIMEOUT" && "$result" != "SERVFAIL" ]]; then
      # NXDOMAIN means NOT listed (empty result from dig +short means NXDOMAIN or no record)
      # But dig +short returns empty for NXDOMAIN, so any non-empty result means SOMETHING was returned
      # Some DNSBLs return 127.0.0.x codes, some return actual IP addresses
      # If result is NOT a private/reserved address, it's listed
      if [[ "$result" == 127.* || "$result" == 0.0.0.0 ]]; then
        # Listed but with special codes
        echo "LISTED|${ip}|${dnsbl}|${result}" >> "$RESULTS_TMP"
      else
        # Might be a returned IP address indicating listing
        echo "LISTED|${ip}|${dnsbl}|${result}" >> "$RESULTS_TMP"
      fi
    fi
  done
}

# ─── Run checks in parallel ───
for ip in "${IPS[@]}"; do
  # Validate IP format
  if ! [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    continue
  fi

  wait_for_slot
  acquire
  check_ip_dnsbl "$ip" &
  PIDS+=($!)
  release
done

# Wait for all to complete
for pid in "${PIDS[@]}"; do
  wait "$pid" 2>/dev/null
done

rm -f "$SEMAPHORE"

# ─── Parse results ───
BLACKLISTED_IPS=0
declare -A ip_blacklist_count
declare -A ip_listings

while IFS='|' read -r _ ip dnsbl response; do
  [[ -z "$ip" ]] && continue
  BLACKLISTED_IPS=$((BLACKLISTED_IPS + 1))
  ip_blacklist_count["$ip"]=$((${ip_blacklist_count["$ip"]:-0} + 1))

  if [[ -z "${ip_listings[$ip]}" ]]; then
    ip_listings["$ip"]="{\\\"dnsbl\\\": \\\"${dnsbl}\\\", \\\"response\\\": \\\"${response}\\\"}"
  else
    ip_listings["$ip"]="${ip_listings[$ip]}, {\\\"dnsbl\\\": \\\"${dnsbl}\\\", \\\"response\\\": \\\"${response}\\\"}"
  fi
done < "$RESULTS_TMP"

TOTAL_IPS=${#IPS[@]}
UNIQUE_BLACKLISTED=${#ip_blacklist_count[@]}

# ─── Risk assessment ───
if [[ $BLACKLISTED_IPS -gt 0 ]]; then
  if [[ $BLACKLISTED_IPS -ge 3 || $UNIQUE_BLACKLISTED -ge 2 ]]; then
    risk="HIGH"
    risk_score=3
    risk_note="发现 $UNIQUE_BLACKLISTED 个公网 IP 在 $BLACKLISTED_IPS 个 DNSBL 检测中出现，可能存在垃圾邮件/恶意行为历史"
  else
    risk="MEDIUM"
    risk_score=1
    risk_note="发现 $UNIQUE_BLACKLISTED 个公网 IP 在 DNSBL 中被标记，建议进一步调查"
  fi
else
  risk="LOW"
  risk_score=0
  risk_note="所有公网 IP 均未在主流 DNSBL 中被标记，外向声誉良好"
fi

# ─── Build JSON ───
echo "{"
echo "  \"total_ips_checked\": $TOTAL_IPS,"
echo "  \"unique_blacklisted_ips\": $UNIQUE_BLACKLISTED,"
echo "  \"total_dnsbl_hits\": $BLACKLISTED_IPS,"
echo "  \"dnsbl_servers_checked\": ${#DNSBL_SERVERS[@]},"

echo "  \"blacklisted_ips\": ["
first_ip=true
for ip in "${!ip_blacklist_count[@]}"; do
  if [[ "$first_ip" == true ]]; then
    first_ip=false
  else
    echo ","
  fi
  count=${ip_blacklist_count[$ip]}
  listings="[${ip_listings[$ip]}]"
  echo -n "    {\"ip\": \"$ip\", \"hit_count\": $count, \"listings\": $listings}"
done
echo ""
echo "  ],"

echo "  \"risk\": \"$risk\","
echo "  \"risk_score\": $risk_score,"
echo "  \"risk_note\": \"$risk_note\""
echo "}"

rm -f "$RESULTS_TMP"
