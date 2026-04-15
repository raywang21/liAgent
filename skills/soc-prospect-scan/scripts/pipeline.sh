#!/bin/bash
# pipeline.sh — SOC Prospecting Pipeline: DMARC + SSL + Port Exposure
# Usage: ./pipeline.sh <domain>
# Output: combined JSON { domain, email_security, web_security, port_exposure, total_score }

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

DMARC_SCRIPT="$HOME/.openclaw/workspace/skills/soc-prospect-scan/dmarc-check/scripts/check_email_security.sh"
SSL_SCRIPT="$HOME/.openclaw/workspace/skills/soc-prospect-scan/ssl-check/scripts/check_https_security.sh"
PORT_SCRIPT="$HOME/.openclaw/workspace/skills/soc-prospect-scan/scripts/scan_ports.sh"

# Normalize domain
DOMAIN=$(echo "$DOMAIN" | sed 's|https\?://||' | sed 's|^www\.||' | cut -d'/' -f1)

echo "[Pipeline] Starting SOC scan for: $DOMAIN" >&2

# Run all checks
DMARC_JSON=$(bash "$DMARC_SCRIPT" "$DOMAIN" 2>/dev/null)
SSL_JSON=$(bash "$SSL_SCRIPT" "$DOMAIN" 2>/dev/null)
PORT_JSON=$(bash "$PORT_SCRIPT" "$DOMAIN" "${CENSYS_API_KEY:-}" 2>/dev/null)

# Merge into combined JSON
COMBINED=$(cat <<EOF
{
  "domain": "$DOMAIN",
  "email_security": $DMARC_JSON,
  "web_security": $SSL_JSON,
  "port_exposure": $PORT_JSON,
  "scan_timestamp": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF
)

echo "$COMBINED"
