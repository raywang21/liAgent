#!/bin/bash
# scan_ports.sh — Port exposure scan via Censys v3 API (primary) + crt.sh fallback
# Usage: ./scan_ports.sh <domain> [censys_api_key]
#
# Prerequisites:
#   1. Get free Censys account: https://censys.io/register (free tier: 100 credits/month)
#   2. Get API token from: https://search.censys.io/account
#   3. Set env var: export CENSYS_API_KEY="censys_xxx_xxx"
#   4. Or pass as 2nd arg
#
# Primary: Censys v3 API — queries global host asset data (ports, protocols, services)
# Fallback: crt.sh certificate transparency (passive, no API needed — limited port visibility)

set -e

DOMAIN="${1:-}"
CENSYS_API_KEY="${2:-${CENSYS_API_KEY:-}}"

[[ -z "$DOMAIN" ]] && echo "Usage: $0 <domain> [censys_api_key]" >&2 && exit 1

echo "[Port Scan] Starting for: $DOMAIN" >&2

# === Resolve domain to IP addresses ===
echo "[Port Scan] Resolving domain IPs..." >&2
IP_LIST=$(dig +short "$DOMAIN" A 2>/dev/null | grep -v '\.$' | head -10)

if [[ -z "$IP_LIST" ]]; then
  IP_LIST=$(host -t A "$DOMAIN" 2>/dev/null | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -10)
fi

if [[ -z "$IP_LIST" ]]; then
  echo "[Port Scan] Could not resolve $DOMAIN to IPs, exiting." >&2
  exit 1
fi

echo "[Port Scan] Found IPs: $IP_LIST" >&2

# === With Censys API key (v3 API — Bearer token) ===
if [[ -n "$CENSYS_API_KEY" ]]; then
  echo "[Port Scan] Querying Censys v3 API..." >&2

  TEMP_FILE=$(mktemp)
  > "$TEMP_FILE"
  CENSYS_SUCCESS=false

  for IP in $IP_LIST; do
    RESULT=$(curl -s "https://api.platform.censys.io/v3/global/asset/host/$IP" \
      --header "Authorization: Bearer ${CENSYS_API_KEY}" \
      --header "accept: application/json" \
      -w "\nHTTP_CODE:%{http_code}" 2>/dev/null)

    HTTP_CODE=$(echo "$RESULT" | grep "HTTP_CODE:" | cut -d: -f2)

    if [[ "$HTTP_CODE" == "200" ]]; then
      CENSYS_SUCCESS=true
      BODY=$(echo "$RESULT" | grep -v "HTTP_CODE:")
      # Extract services array and append to temp file
      echo "$BODY" | python3 -c "
import json, sys
data = json.load(sys.stdin)
resource = data.get('result', {}).get('resource', {})
ip = resource.get('ip', '')
services = resource.get('services', [])
for s in services:
    port = s.get('port', 0)
    transport = s.get('transport_protocol', '')
    product = s.get('product') or ''
    service_name = s.get('service_name') or ''
    print(json.dumps({'ip': ip, 'port': port, 'transport': transport, 'product': product, 'service': service_name}))
" >> "$TEMP_FILE" 2>/dev/null || true
    else
      echo "[Port Scan] Censys returned HTTP $HTTP_CODE for $IP" >&2
    fi
  done

  if $CENSYS_SUCCESS; then
    python3 - "$DOMAIN" "$TEMP_FILE" <<'PYEOF'
import json, sys

domain = sys.argv[1]
temp_file = sys.argv[2]

services = []
with open(temp_file, 'r') as f:
    for line in f:
        line = line.strip()
        if line:
            try:
                services.append(json.loads(line))
            except:
                pass

risky_ports_map = {
    3389: ('RDP', 3),
    445: ('SMB', 3),
    22: ('SSH', 2),
    3306: ('MySQL', 2),
    5432: ('PostgreSQL', 2),
    27017: ('MongoDB', 2),
    6379: ('Redis', 2),
    9200: ('Elasticsearch', 2),
    11211: ('Memcached', 2),
    23: ('Telnet', 3),
    21: ('FTP', 2),
    25: ('SMTP', 1),
    1433: ('MSSQL', 2),
    5985: ('WinRM', 2),
    80: ('HTTP', 0),
    443: ('HTTPS', 0),
    8080: ('HTTP-Alt', 1),
    8443: ('HTTPS-Alt', 2),
    8880: ('HTTP-Alt2', 1),
    2052: ('CF-HTTP', 0),
    2053: ('CF-HTTP', 0),
    2082: ('CF-HTTP', 0),
    2083: ('CF-HTTP', 0),
    2086: ('CF-HTTP', 0),
    2087: ('CF-HTTP', 0),
    2095: ('CF-HTTP', 0),
    2096: ('CF-HTTP', 0),
}

found = []
all_ports = []
port_scores = {}
for s in services:
    port = s.get('port', 0)
    transport = s.get('transport_protocol', '')
    all_ports.append({'ip': s.get('ip', ''), 'port': port, 'transport': transport})
    if port in risky_ports_map:
        name, score = risky_ports_map[port]
        found.append(s)
        port_scores[port] = max(port_scores.get(port, 0), score)

unique_ips_all = len(set(s.get('ip', '') for s in services))
unique_ips_risky = len(set(s.get('ip', '') for s in found))
total_score = min(sum(port_scores.values()), 9)

output = {
    'domain': domain,
    'total_services': len(services),
    'total_hosts': unique_ips_all,
    'risky_findings': found,
    'all_ports_found': all_ports,
    'unique_risky_ports': sorted(port_scores.keys()),
    'risk_score': total_score,
    'has_api': True,
    'provider': 'censys',
    'note': f'Found {len(services)} services across {unique_ips_all} hosts; {len(found)} risky ports across {unique_ips_risky} hosts'
}
print(json.dumps(output, ensure_ascii=False, indent=2))
PYEOF
    rm -f "$TEMP_FILE"
    exit 0
  fi
  rm -f "$TEMP_FILE"
fi

# === Fallback: crt.sh passive certificate enumeration ===
echo "[Port Scan] Using crt.sh passive enumeration (no API needed)" >&2

CRT_JSON=$(curl -s --max-time 15 "https://crt.sh/?q=%.${DOMAIN}&output=json" 2>/dev/null)

CRT_TMP=$(mktemp)
echo "$CRT_JSON" > "$CRT_TMP"
python3 - "$DOMAIN" "$CRT_TMP" <<'PYEOF'
import json, sys

domain = sys.argv[1]

try:
    with open(sys.argv[2], 'r') as f:
        data = json.load(f)
except:
    print(json.dumps({'domain': domain, 'error': 'crt.sh timeout or parse error', 'risky_findings': [], 'risk_score': 0}))
    sys.exit(0)

hosts = set()
for r in data:
    name = r.get('name_value', '')
    if name and '*' not in name and '.' in name:
        hosts.add(name.strip())

output = {
    'domain': domain,
    'total_hosts': len(hosts),
    'hosts_found': sorted(list(hosts))[:20],
    'risky_findings': [],
    'risk_score': 0,
    'has_api': False,
    'provider': 'crt.sh (passive)',
    'note': 'Certificate transparency enumeration — no port scan. For full port data, use Censys API.'
}
print(json.dumps(output, ensure_ascii=False, indent=2))
PYEOF
rm -f "$CRT_TMP"
