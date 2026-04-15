#!/bin/bash
# check_cloud_storage.sh — Cloud storage bucket enumeration (OSS / S3 / Azure / GCS)
# No API key required — uses HTTP HEAD probes against known cloud endpoints
# Usage: ./check_cloud_storage.sh <domain>
# Output: JSON

# ⚠️ Must unset proxy before running
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

# ---- Extract base name (e.g. alipay.com → alipay) ----
BASE="${DOMAIN%.*}"
DOMAIN_NO_DOT=$(echo "$DOMAIN" | tr -d '.' | tr '[:upper:]' '[:lower:]')
DOMAIN_DASH=$(echo "$DOMAIN" | sed 's/\./-/g' | tr '[:upper:]' '[:lower:]')

echo "[CLOUD] Starting cloud storage enumeration for: $DOMAIN" >&2
echo "[CLOUD] Base: $BASE | no-dot: $DOMAIN_NO_DOT | dash: $DOMAIN_DASH" >&2

# ---- HTTP probe helper ----
probe() {
  local url="$1"
  curl -s -o /dev/null -w "%{http_code}" \
    --max-time 8 --connect-timeout 5 "$url" 2>/dev/null || echo "000"
}

interpret_code() {
  local code="$1"
  case "$code" in
    200) echo "PUBLIC_READ" ;;
    307) echo "REDIRECT" ;;
    403) echo "BLOCKED" ;;
    404|000) echo "NOT_FOUND" ;;
    *)   echo "UNKNOWN" ;;
  esac
}

# ---- Try crt.sh to find actual bucket names from cert transparency ----
echo "[CLOUD] Querying crt.sh for bucket patterns..." >&2
CRT_TMP=$(mktemp)
crt_buckets=""
if curl -s -o "$CRT_TMP" -w "%{http_code}" --max-time 15 \
    "https://crt.sh/?q=%25.${DOMAIN}&output=json" 2>/dev/null | grep -q "200"; then
  crt_buckets=$(python3 -c "
import sys, json, re
try:
    data = json.load(open('$CRT_TMP'))
    buckets = set()
    for entry in data:
        name = entry.get('name_value', '')
        # Alibaba OSS: bucket.oss-region.aliyuncs.com
        for m in re.findall(r'^([a-z0-9\-\.]+)\.oss\-[a-z0-9\-]+\.aliyuncs\.com', name, re.I):
            buckets.add(m.split('.')[0])
        # Root OSS: bucket.oss.aliyuncs.com
        for m in re.findall(r'^([a-z0-9\-]+)\.oss\.aliyuncs\.com', name, re.I):
            buckets.add(m)
    print(' '.join(sorted(buckets)))
except:
    pass
" 2>/dev/null || true)
fi
rm -f "$CRT_TMP"

# Build deduplicated candidate list
declare -a CANDIDATES=("$BASE" "$DOMAIN_NO_DOT" "$DOMAIN_DASH")
if [[ -n "$crt_buckets" ]]; then
  for b in $crt_buckets; do
    CANDIDATES+=("$b")
  done
fi
# Deduplicate while preserving order
declare -A seen
unique_candidates=()
for c in "${CANDIDATES[@]}"; do
  [[ -z "${seen[$c]}" ]] && unique_candidates+=("$c") && seen[$c]=1
done
CANDIDATES=("${unique_candidates[@]}")

echo "[CLOUD] Candidates: ${CANDIDATES[*]}" >&2

# ---- Cloud provider regions ----
OSS_REGIONS=(
  "oss-cn-hangzhou" "oss-cn-shanghai" "oss-cn-beijing"
  "oss-cn-hongkong" "oss-cn-shenzhen" "oss-cn-fuzhou"
  "oss-cn-chengdu" "oss-us-west-1" "oss-us-east-1"
  "oss-ap-southeast-1" "oss-ap-southeast-2"
)
S3_REGIONS=("us-east-1" "us-west-2" "eu-west-1" "ap-southeast-1" "cn-north-1")

# ---- Probe all providers ----
# Results stored as JSON lines in a temp file
RESULTS_TMP=$(mktemp)
> "$RESULTS_TMP"

echo "[CLOUD] Probing AWS S3..." >&2
for bucket in "${CANDIDATES[@]}"; do
  code=$(probe "https://${bucket}.s3.amazonaws.com")
  echo "S3|https://${bucket}.s3.amazonaws.com|${code}" >> "$RESULTS_TMP"
  for region in "${S3_REGIONS[@]}"; do
    code=$(probe "https://${bucket}.s3.${region}.amazonaws.com")
    echo "S3|https://${bucket}.s3.${region}.amazonaws.com|${code}" >> "$RESULTS_TMP"
  done
done

echo "[CLOUD] Probing Alibaba Cloud OSS..." >&2
for bucket in "${CANDIDATES[@]}"; do
  code=$(probe "https://${bucket}.oss.aliyuncs.com")
  echo "OSS|https://${bucket}.oss.aliyuncs.com|${code}" >> "$RESULTS_TMP"
  for region in "${OSS_REGIONS[@]}"; do
    code=$(probe "https://${bucket}.${region}.aliyuncs.com")
    echo "OSS|https://${bucket}.${region}.aliyuncs.com|${code}" >> "$RESULTS_TMP"
  done
done

echo "[CLOUD] Probing Azure Blob..." >&2
for bucket in "${CANDIDATES[@]}"; do
  code=$(probe "https://${bucket}.blob.core.windows.net")
  echo "AZURE|https://${bucket}.blob.core.windows.net|${code}" >> "$RESULTS_TMP"
done

echo "[CLOUD] Probing Google Cloud Storage..." >&2
for bucket in "${CANDIDATES[@]}"; do
  code=$(probe "https://${bucket}.storage.googleapis.com")
  echo "GCS|https://${bucket}.storage.googleapis.com|${code}" >> "$RESULTS_TMP"
done

# ---- Build structured JSON using Python ----
python3 -c "
import json, sys

results = []
with open('$RESULTS_TMP') as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        parts = line.split('|')
        if len(parts) == 3:
            results.append({'provider': parts[0], 'endpoint': parts[1], 'code': parts[2]})

domain = '$DOMAIN'
base = '$BASE'
candidates = '${CANDIDATES[*]}'.split()

def interpret(code):
    table = {'200': 'PUBLIC_READ', '307': 'REDIRECT', '403': 'BLOCKED',
             '404': 'NOT_FOUND', '000': 'NOT_FOUND'}
    return table.get(code, 'UNKNOWN')

def note(code, provider):
    if code == '200':
        return 'bucket 公开可读，数据泄露风险！'
    elif code == '307':
        return 'bucket 存在，指向其他区域'
    elif code == '403':
        return 'bucket 存在但私有，请确认访问权限配置'
    elif code == '000':
        return '连接超时'
    else:
        return '响应码: ' + code

out = {
    'domain': domain,
    'base': base,
    'candidates': candidates,
    'crt_sh_found': '$crt_buckets' != '',
}

providers = ['aws_s3', 'aliyun_oss', 'azure_blob', 'google_gcs']
keys = ['S3', 'OSS', 'AZURE', 'GCS']

for pk, k in zip(providers, keys):
    found = [r for r in results if r['provider'] == k and r['code'] not in ('404', '000')]
    found_list = []
    for r in found:
        found_list.append({
            'endpoint': r['endpoint'],
            'http_code': r['code'],
            'access': interpret(r['code']),
            'note': note(r['code'], k)
        })
    total = sum(1 for r in results if r['provider'] == k)
    out[pk] = {'found': found_list, 'total_checked': total}

total_found = sum(len(out[p]['found']) for p in providers)
has_public = any(r['code'] == '200' for r in results)

if total_found == 0:
    out['risk'] = 'LOW'
    out['risk_score'] = 0
    out['risk_note'] = '未发现云存储 bucket，外向暴露风险低'
elif has_public:
    out['risk'] = 'HIGH'
    out['risk_score'] = 3
    out['risk_note'] = f'发现 {total_found} 个云存储端点，其中存在公开可访问的 bucket，数据泄露风险极高'
else:
    out['risk'] = 'MEDIUM'
    out['risk_score'] = 1
    out['risk_note'] = f'发现 {total_found} 个云存储端点，均为私有 bucket，建议确认访问权限配置'

out['total_found'] = total_found

print(json.dumps(out, ensure_ascii=False, indent=2))
"
rm -f "$RESULTS_TMP"
