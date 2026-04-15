#!/bin/bash
# check_breaches.sh — Check if a domain's emails appear in known data breaches
# Usage: ./check_breaches.sh <email_or_domain>
# Output: JSON with breach count and details
#
# Prerequisites:
#   1. Get free HIBP API key: https://haveibeenpwned.com/API/Key
#   2. Set HIBP_API_KEY env var: export HIBP_API_KEY=your_key
#   3. Or pass as second argument
#
# Note: HIBP free tier allows email search only (not domain search).
#       For domain-wide search, use the paid API.

set -e

INPUT="${1:-}"
API_KEY="${2:-${HIBP_API_KEY:-}}"

if [[ -z "$INPUT" ]]; then
  echo "Usage: $0 <email_or_domain> [hibp_api_key]" >&2
  exit 1
fi

echo "[Breach Check] Starting for: $INPUT" >&2

# Detect if input is email or domain
if echo "$INPUT" | grep -q '@'; then
  TYPE="email"
  QUERY="$INPUT"
else
  TYPE="domain"
  QUERY="$INPUT"
fi

if [[ -n "$API_KEY" && "$TYPE" == "email" ]]; then
  # Email search via HIBP API v3
  RESULT=$(curl -s "https://haveibeenpwned.com/api/v3/breachedaccount/${QUERY}?truncateResponse=false" \
    -H "hibp-api-key: ${API_KEY}" \
    -H "user-agent: SOCaaS-OpenClaw-Skill" \
    -w "\nHTTP_CODE:%{http_code}" 2>/dev/null)
  
  HTTP_CODE=$(echo "$RESULT" | grep "HTTP_CODE:" | cut -d: -f2)
  
  if [[ "$HTTP_CODE" == "200" ]]; then
    BREACHES=$(echo "$RESULT" | grep -v "HTTP_CODE:" | python3 -c "
import json,sys
data = json.load(sys.stdin)
breaches = []
for b in data:
    breaches.append({
        'name': b.get('Name',''),
        'title': b.get('Title',''),
        'breach_date': b.get('BreachDate',''),
        'pwn_count': b.get('PwnCount',0),
        'description': b.get('Description','')[:100]
    })
print(json.dumps({'found': True, 'count': len(breaches), 'breaches': breaches}, ensure_ascii=False))
" 2>/dev/null)
    echo "$BREACHES"
  elif [[ "$HTTP_CODE" == "404" ]]; then
    echo '{"found": false, "count": 0, "breaches": [], "message": "No breaches found"}'
  else
    echo "{\"found\": false, \"error\": \"HTTP $HTTP_CODE\"}"
  fi
else
  # Domain-wide search — use free SearchAPI or fallback to web search
  echo "[Breach Check] Domain search without API key — using web search fallback" >&2
  
  if [[ -n "$API_KEY" && "$TYPE" == "domain" ]]; then
    # HIBP doesn't support free domain search, use web search instead
    RESULT=$(curl -s "https://haveibeenpwned.com/api/v3/breach/${QUERY}" \
      -H "hibp-api-key: ${API_KEY}" \
      -w "\nHTTP_CODE:%{http_code}" 2>/dev/null)
    HTTP_CODE=$(echo "$RESULT" | grep "HTTP_CODE:" | cut -d: -f2)
    if [[ "$HTTP_CODE" == "200" ]]; then
      echo "$RESULT" | grep -v "HTTP_CODE:" | python3 -c "
import json,sys
b = json.load(sys.stdin)
print(json.dumps({'found': True, 'name': b.get('Name',''), 'title': b.get('Title',''),
    'breach_date': b.get('BreachDate',''), 'pwn_count': b.get('PwnCount',0)}, ensure_ascii=False))
" 2>/dev/null
    else
      echo "{\"found\": false, \"note\": \"Domain breach check requires paid HIBP API\"}"
    fi
  else
    echo "{\"found\": false, \"note\": \"HIBP free tier only supports email search. Provide email address for breach check.\"}"
  fi
fi
