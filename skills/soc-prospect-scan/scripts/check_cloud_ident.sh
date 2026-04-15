#!/bin/bash
# check_cloud_ident.sh — Cloud provider & CDN identification
# Methods:
#   1. ipinfo.io free API (50k req/month, no auth) → IP → ASN/Org
#   2. HTTP header fingerprinting → CDN detection
#   3. Known ASN prefix map (offline, no API needed)
# Usage: ./check_cloud_ident.sh <domain>
# Output: JSON

unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

DOMAIN="$1"
[[ -z "$DOMAIN" ]] && echo "Usage: $0 <domain>" >&2 && exit 1

echo "[Cloud] Identifying cloud provider and CDN for: $DOMAIN" >&2

# ─── Step 1: Resolve IPs ───
IPS=$(dig +short A "$DOMAIN" 2>/dev/null | grep -v '\.$' | head -5)
if [[ -z "$IPS" ]]; then
  IPS=$(curl -s --max-time 8 --noproxy '*' \
    "https://dns.google.com/resolve?name=${DOMAIN}&type=A" \
    -H "Accept: application/dns-json" 2>/dev/null | \
    python3 -c "
import sys,json
d=json.load(sys.stdin)
for a in d.get('Answer',[]):
    if a.get('type')==1:
        print(a['data'])
" 2>/dev/null || echo "")
fi

if [[ -z "$IPS" ]]; then
  echo "[Cloud] Could not resolve domain: $DOMAIN" >&2
  echo '{"error": "DNS resolution failed"}'
  exit 1
fi

echo "[Cloud] Resolved IPs: $IPS" >&2

# ─── CDN Header Detection ───
echo "[Cloud] Checking CDN headers..." >&2
CDN_HEADERS_RAW=$(curl -s -L --max-time 10 --noproxy '*' \
  -A "SOC-Scanner/1.0" \
  -I "https://${DOMAIN}/" 2>/dev/null)

# Check CDN by header fingerprint
declare -A cdn_found
check_cdn_header() {
  local pattern="$1"
  local cdn_name="$2"
  if echo "$CDN_HEADERS_RAW" | grep -qiE "$pattern"; then
    cdn_found["$cdn_name"]=$(echo "$CDN_HEADERS_RAW" | grep -iE "$pattern" | head -1)
  fi
}

check_cdn_header "cloudflare"         "Cloudflare"
check_cdn_header "cf-ray"            "Cloudflare"
check_cdn_header "x-amz-cf"          "AWS CloudFront"
check_cdn_header "x-amz-cf-id"       "AWS CloudFront"
check_cdn_header "cloudfront"         "AWS CloudFront"
check_cdn_header "google"              "Google Cloud CDN"
check_cdn_header "gcdn"               "GCDN (China Telecom)"
check_cdn_header "azurecdn"           "Azure CDN"
check_cdn_header "edgecdn"            "Azure CDN"
check_cdn_header "spannercloud"        "Alibaba Cloud CDN/WAF"
check_cdn_header "alicdn"             "Alibaba Cloud CDN"
check_cdn_header "yxcdn"              "Wangsu/ChinaNetCenter"
check_cdn_header "jiasule"            "JiashuLe CDN"
check_cdn_header "360wz"              "360 Boten"
check_cdn_header "baiducloud"         "Baidu Cloud CDN"
check_cdn_header "wangsu"             "Wangsu CDN"
check_cdn_header "dnion"              "Dnion CDN"
check_cdn_header "x-cache"            "Generic CDN"
check_cdn_header "fastly"             "Fastly"
check_cdn_header "akamai"             "Akamai"
check_cdn_header "nginx"              "Nginx"
check_cdn_header "openresty"          "OpenResty"
check_cdn_header "tengine"            "Tengine (Alibaba)"
check_cdn_header "squid"              "Squid"
check_cdn_header "varnish"            "Varnish"
check_cdn_header "sucuri"             "Sucuri WAF"
check_cdn_header "incapsula"          "Imperva Incapsula"
check_cdn_header "mod_security"       "ModSecurity WAF"
check_cdn_header "denyall"            "DenyAll WAF"

# Detect WAF too
declare -A waf_found
check_waf() {
  local pattern="$1"
  local waf_name="$2"
  if echo "$CDN_HEADERS_RAW" | grep -qiE "$pattern"; then
    waf_found["$waf_name"]=$(echo "$CDN_HEADERS_RAW" | grep -iE "$pattern" | head -1)
  fi
}
check_waf "sucuri"        "Sucuri"
check_waf "incapsula"     "Imperva"
check_waf "cloudflare"    "Cloudflare"
check_waf "akamai"        "Akamai"
check_waf "baidu"         "Baidu Safe"
check_waf "alibaba"       "Alibaba Cloud WAF"
check_waf "tencent"       "Tencent Cloud WAF"
check_waf "mod_security"  "ModSecurity"
check_waf "denyall"      "DenyAll"

# ─── Server header ───
SERVER=$(echo "$CDN_HEADERS_RAW" | grep -i "^server:" | cut -d: -f2- | sed 's/^ *//' | tr -d '\r' | head -c 100)

# ─── Step 2: ASN lookup via ipinfo.io (no auth, free tier) ───
declare -A ip_info
declare -A all_asns
for ip in $IPS; do
  echo "[Cloud] Querying ipinfo.io for: $ip" >&2
  info=$(curl -s --max-time 8 --noproxy '*' \
    "https://ipinfo.io/${ip}/json" 2>/dev/null)
  if [[ -n "$info" && "$info" != "{}" ]]; then
    org=$(echo "$info" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('org',''))" 2>/dev/null)
    city=$(echo "$info" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('city',''))" 2>/dev/null)
    region=$(echo "$info" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('region',''))" 2>/dev/null)
    country=$(echo "$info" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('country',''))" 2>/dev/null)
    hostname=$(echo "$info" | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('hostname','') or '')" 2>/dev/null)
    ip_info["$ip"]="{\"org\":\"$org\",\"city\":\"$city\",\"region\":\"$region\",\"country\":\"$country\",\"hostname\":\"$hostname\"}"
    # Extract ASN number
    asn=$(echo "$org" | grep -oE 'AS[0-9]+' | head -1)
    [[ -n "$asn" ]] && all_asns["$asn"]=1
  fi
done

# ─── Step 3: Map ASN → Cloud Provider ───
# Major cloud/cdn ASN map (offline, no API needed)
map_asn_to_provider() {
  local asn="$1"
  case "$asn" in
    AS13335)          echo "Cloudflare" ;;
    AS37963)          echo "Alibaba Cloud" ;;
    AS45071)          echo "Alibaba Cloud" ;;
    AS58461)          echo "Alibaba Cloud CDN" ;;
    AS45102)          echo "Alibaba Cloud" ;;
    AS36678)          echo " Tencent Cloud" ;;
    AS132203)         echo "Tencent Cloud" ;;
    AS132525)         echo "Tencent Cloud" ;;
    AS20940)          echo "Akamai" ;;
    AS209242)         echo "Cloudflare" ;;
    AS8075)           echo "Microsoft Azure" ;;
    AS8075|AS8076)    echo "Microsoft Azure" ;;
    AS15169)          echo "Google Cloud" ;;
    AS36007)          echo "Baidu Cloud" ;;
    AS55960)          echo "Baidu Cloud CDN" ;;
    AS23724)          echo "China Telecom" ;;
    AS4812)           echo "China Telecom" ;;
    AS4847)           echo "China Telecom" ;;
    AS17623)          echo "China Telecom CDN" ;;
    AS24348)          echo "Wangsu CDN" ;;
    AS59201)          echo "Wangsu/ChinaNetCenter" ;;
    AS4808)           echo "China Unicom" ;;
    AS4837)           echo "China Unicom" ;;
    AS56040)          echo "China Mobile" ;;
    AS24422)          echo "China Mobile" ;;
    AS38861)          echo "Arbor Networks" ;;
    AS18881)          echo "China Telecom" ;;
    AS45576)          echo "China Telecom" ;;
    AS7643)           echo "Dnion CDN" ;;
    *)                 echo "Other/ISP" ;;
  esac
}

declare -A cloud_providers
for asn in "${!all_asns[@]}"; do
  provider=$(map_asn_to_provider "$asn")
  echo "[Cloud] ASN $asn → $provider" >&2
  [[ "$provider" != "Other/ISP" ]] && cloud_providers["$provider"]=1
done

# Also check CDN headers for provider
for cdn in "${!cdn_found[@]}"; do
  echo "[Cloud] CDN Header: $cdn" >&2
  cloud_providers["$cdn"]=1
done

# ─── Step 4: Serialize data to temp JSON file ───
CLOUD_DATA=$(mktemp)
python3 - "$CLOUD_DATA" << 'PYEOF_DATA'
import json, sys

data_file = sys.argv[1]

# Read bash arrays from environment via heredoc input
# We'll write JSON directly from bash instead

# For now just create empty placeholder - real data comes from shell
data = {'cdn_found': {}, 'cloud_providers': [], 'ip_info': {}, 'all_asns': []}

with open(data_file, 'w') as f:
    json.dump(data, f)
PYEOF_DATA

# Write the real data as shell JSON
{
  echo '{"cdn_found": {'
  first=true
  for cdn in "${!cdn_found[@]}"; do
    v="${cdn_found[$cdn]}"
    [[ "$first" == true ]] && first=false || echo ","
    echo -n "  \"$cdn\": \"$(echo "$v" | sed 's/"/\\"/g' | head -c 200)\""
  done
  echo ""
  echo "}, \"cloud_providers\": ["
  first=true
  for p in "${cloud_providers[@]}"; do
    [[ "$first" == true ]] && first=false || echo ","
    echo -n "  \"$p\""
  done
  echo ""
  echo "], \"all_asns\": ["
  first=true
  for a in "${!all_asns[@]}"; do
    [[ "$first" == true ]] && first=false || echo ","
    echo -n "  \"$a\""
  done
  echo ""
  echo "], \"ip_info\": {"
  first=true
  for ip in $IPS; do
    detail="${ip_info[$ip]}"
    [[ "$first" == true ]] && first=false || echo ","
    echo -n "  \"$ip\": $detail"
  done
  echo ""
  echo "}}"
} > "$CLOUD_DATA"

# ─── Step 5: Output JSON ───
python3 - "$DOMAIN" "$IPS" "$SERVER" "$CLOUD_DATA" << 'PYEOF'
import json, sys

domain = sys.argv[1]
ips_raw = sys.argv[2]
server = sys.argv[3]
data_file = sys.argv[4]

# Parse IPs
ips = [ip.strip() for ip in ips_raw.strip().split('\n') if ip.strip()]

# Load data written by shell
with open(data_file) as f:
    data = json.load(f)

cdn_found = data.get('cdn_found', {})
cloud_providers_list = data.get('cloud_providers', [])
all_asns = set(data.get('all_asns', []))
ip_info = data.get('ip_info', {})

# Resolve IPs to details
ip_details = []
for ip in ips:
    info = ip_info.get(ip, '{}')
    try:
        info_obj = json.loads(info)
    except:
        info_obj = {'org': '', 'city': '', 'region': '', 'country': ''}
    ip_details.append({'ip': ip, 'asn_info': info_obj})

# ASN to provider name mapping
asn_map = {
    'AS13335': 'Cloudflare', 'AS37963': 'Alibaba Cloud', 'AS45071': 'Alibaba Cloud',
    'AS58461': 'Alibaba Cloud CDN', 'AS45102': 'Alibaba Cloud',
    'AS8075': 'Microsoft Azure', 'AS15169': 'Google Cloud',
    'AS36007': 'Baidu Cloud', 'AS55960': 'Baidu Cloud CDN',
    'AS132203': 'Tencent Cloud', 'AS132525': 'Tencent Cloud',
    'AS20940': 'Akamai', 'AS24422': 'China Mobile',
    'AS4837': 'China Unicom', 'AS4847': 'China Telecom',
}
providers = sorted(set(cloud_providers_list + [asn_map.get(a, '') for a in all_asns if asn_map.get(a, '')]))
# Remove empty strings
providers = [p for p in providers if p]

out = {
    'domain': domain,
    'resolved_ips': ips,
    'ip_details': ip_details,
    'cdn_detected': {k: v[:100] for k, v in cdn_found.items()},
    'cloud_providers': providers,
    'server_header': server.strip().split('\n')[0] if server else '',
    'cloud_risk_score': 0,
    'cloud_risk_note': f"使用 CDN/云服务（{', '.join(providers) if providers else '传统IDC'}），基础设施合规"
}
print(json.dumps(out, ensure_ascii=False, indent=2))
PYEOF

rm -f "$CLOUD_DATA"
    'cloud_providers': [],
    'server_header': server.strip() if server else '',
    'cloud_risk_score': 0,
    'cloud_risk_note': '使用云服务商/CDN，基础设施合规'
}
print(json.dumps(out, ensure_ascii=False, indent=2))
PYEOF
