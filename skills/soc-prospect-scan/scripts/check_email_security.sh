#!/bin/bash
# check_email_security.sh — Passive OSINT email security check (DMARC/SPF/DKIM)
# Usage: ./check_email_security.sh <domain>
# Output: JSON with findings

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

echo "=== Email Security Check: $DOMAIN ===" >&2

# DMARC
DMARC=$(dig +short TXT "_dmarc.$DOMAIN" 2>/dev/null | tr -d '"' | head -1)
if [[ -n "$DMARC" ]]; then
  echo "[FOUND] DMARC: $DMARC" >&2
else
  echo "[MISSING] DMARC record not found" >&2
  DMARC="none"
fi

# SPF
SPF=$(dig +short TXT "$DOMAIN" 2>/dev/null | grep -i "spf" | tr -d '"' | head -1)
if [[ -n "$SPF" ]]; then
  echo "[FOUND] SPF: $SPF" >&2
else
  echo "[MISSING] SPF record not found (or no TXT record)" >&2
  SPF="none"
fi

# DKIM (try common selectors)
DKIM="none"
for SELECTOR in google _domainkey mail sv default; do
  RESULT=$(dig +short TXT "$SELECTOR._domainkey.$DOMAIN" 2>/dev/null | tr -d '"' | head -1)
  if [[ -n "$RESULT" ]]; then
    DKIM="$RESULT"
    echo "[FOUND] DKIM ($SELECTOR): $DKIM" >&2
    break
  fi
done
if [[ "$DKIM" == "none" ]]; then
  echo "[MISSING] DKIM record not found (common selectors tried)" >&2
fi

# DNSBL check (MX IP blacklist)
echo "[INFO] Running DNSBL check..." >&2
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [[ -x "$SCRIPT_DIR/check_dnsbl.sh" ]]; then
  DNSBL=$(bash "$SCRIPT_DIR/check_dnsbl.sh" "$DOMAIN" 2>/dev/null)
  DNSBL_BLACKLISTED=$(echo "$DNSBL" | grep -o '"blacklisted_count": [0-9]*' | grep -o '[0-9]*')
  DNSBL_BLACKLISTED=${DNSBL_BLACKLISTED:-0}
  DNSBL_RISK=$(echo "$DNSBL" | grep -o '"risk": "[^"]*"' | cut -d'"' -f4)
  DNSBL_RISK_SCORE=$(echo "$DNSBL" | grep -o '"risk_score": [0-9]*' | grep -o '[0-9]*')
  echo "[DNSBL] Blacklisted: $DNSBL_BLACKLISTED, Risk: $DNSBL_RISK" >&2
else
  DNSBL_BLACKLISTED=0
  DNSBL_RISK="UNKNOWN"
  DNSBL_RISK_SCORE=0
  echo "[WARN] check_dnsbl.sh not found, skipping DNSBL check" >&2
fi

# Output JSON
cat <<EOF
{
  "domain": "$DOMAIN",
  "dmarc": "$DMARC",
  "spf": "$SPF",
  "dkim": "$DKIM",
  "dnsbl": {
    "blacklisted_count": $DNSBL_BLACKLISTED,
    "risk": "$DNSBL_RISK",
    "risk_score": $DNSBL_RISK_SCORE
  }
}
EOF
