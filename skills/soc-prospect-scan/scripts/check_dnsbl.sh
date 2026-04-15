#!/bin/bash
# check_dnsbl.sh — DNS Blacklist (DNSBL) check for domain's mail servers
# Queries MX records, then checks each MX IP against multiple DNSBLs
# Usage: ./check_dnsbl.sh <domain>
# Output: JSON

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

# DNSBL servers to check (widely used, reliable)
DNSBL_SERVERS=(
  "zen.spamhaus.org"       # Spamhaus — most respected
  "bl.spamcop.net"         # SpamCop — widely used
  "dnsbl.sorbs.net"        # SORBS — good for business IPs
  "b.barracudacentral.org" # Barracuda
  "bl.deadbeef.com"        # Dead Beef — aggressive
)

# Resolve MX records
MX_IPS=$(dig +short MX "$DOMAIN" 2>/dev/null | awk '{print $2}' | while read mx; do
  dig +short "$mx" A 2>/dev/null | head -1
done | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | sort -u)

if [[ -z "$MX_IPS" ]]; then
  # Fallback: try to resolve A record directly (some domains don't have MX)
  DOMAIN_A=$(dig +short A "$DOMAIN" 2>/dev/null | head -1)
  if [[ -n "$DOMAIN_A" ]]; then
    MX_IPS="$DOMAIN_A"
    echo "[INFO] No MX found, checking A record: $DOMAIN_A" >&2
  else
    echo "[INFO] No MX or A record found for $DOMAIN" >&2
  fi
fi

declare -A blacklist_results
total_checks=0
blacklisted_count=0

for ip in $MX_IPS; do
  # Reverse IP for DNSBL query: 1.2.3.4 → 4.3.2.1
  reversed=$(echo "$ip" | awk -F. '{print $4"."$3"."$2"."$1}')

  for dnsbl in "${DNSBL_SERVERS[@]}"; do
    total_checks=$((total_checks + 1))
    query="$reversed.$dnsbl"
    result=$(dig +short "$query" 2>/dev/null | tail -1)

    if [[ -n "$result" && "$result" != "NXDOMAIN" && "$result" != "SERVFAIL" ]]; then
      blacklisted_count=$((blacklisted_count + 1))
      blacklist_results["$ip|$dnsbl"]="$result"
    fi
  done
done

# Build JSON
echo "{"
echo "  \"domain\": \"$DOMAIN\","
echo "  \"mx_ips_checked\": \"$MX_IPS\","
echo "  \"dnsbl_servers_checked\": ${#DNSBL_SERVERS[@]},"
echo "  \"total_checks\": $total_checks,"
echo "  \"blacklisted_count\": $blacklisted_count,"

# Blacklisted entries
echo "  \"blacklisted_entries\": ["
first=true
for key in "${!blacklist_results[@]}"; do
  IFS='|' read -r ip dnsbl <<< "$key"
  result="${blacklist_results[$key]}"
  if [[ "$first" == true ]]; then
    first=false
  else
    echo ","
  fi
  echo -n "    {\"ip\": \"$ip\", \"dnsbl\": \"$dnsbl\", \"response\": \"$result\"}"
done
echo ""
echo "  ],"

# Risk assessment
if [[ $blacklisted_count -gt 0 ]]; then
  risk="HIGH"
  risk_score=3
  risk_note="MX服务器在 $blacklisted_count 个黑名单中被发现"
elif [[ -z "$MX_IPS" ]]; then
  risk="INFO"
  risk_score=0
  risk_note="未发现MX记录，无法判断"
else
  risk="LOW"
  risk_score=0
  risk_note="MX服务器未在任何检查的黑名单中"
fi

echo "  \"risk\": \"$risk\","
echo "  \"risk_score\": $risk_score,"
echo "  \"risk_note\": \"$risk_note\""
echo "}"
