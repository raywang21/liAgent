#!/bin/bash
# check_mta_sts.sh — MTA-STS (SMTP Strict Transport Security) detection
# MTA-STS 要求邮件服务器之间强制使用 TLS 加密，防止 STARTTLS 降级攻击
# Usage: ./check_mta_sts.sh <domain>
# Output: JSON

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

# ⚠️ Must unset proxy
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

echo "[MTA-STS] Checking MTA-STS for: $DOMAIN" >&2

# Step 1: Check MTA-STS HTTPS endpoint
# Standard path: https://_mta-sts.<domain>/.well-known/mta-sts.txt
MTA_STS_URL="https://_mta-sts.${DOMAIN}/.well-known/mta-sts.txt"

echo "[MTA-STS] Querying: $MTA_STS_URL" >&2

HTTP_CODE=$(curl -s -o /tmp/mta_sts_response.txt -w "%{http_code}" \
  --max-time 10 \
  --connect-timeout 5 \
  -A "Mozilla/5.0 (compatible; SOC-Scanner/1.0)" \
  "$MTA_STS_URL" 2>/dev/null || echo "000")
HTTP_CODE=$(echo "$HTTP_CODE" | tr -cd '0-9' | head -c 3)

MTA_STS_BODY=$(cat /tmp/mta_sts_response.txt 2>/dev/null || echo "")
rm -f /tmp/mta_sts_response.txt

if [[ "$HTTP_CODE" == "200" ]]; then
  echo "[MTA-STS] ✅ FOUND — MTA-STS policy server responded" >&2
  echo "[MTA-STS] Response body: $MTA_STS_BODY" >&2

  # Parse MTA-STS policy
  # Format: version=vSTSn; mode=<enforce|testing|none>; mx=<pattern>; max_age=<seconds>
  STS_VERSION=$(echo "$MTA_STS_BODY" | grep -i "^version:" | sed 's/version:\s*//i' | tr -d ' \r\n')
  STS_MODE=$(echo "$MTA_STS_BODY" | grep -i "^mode:" | sed 's/mode:\s*//i' | tr -d ' \r\n')
  STS_MX=$(echo "$MTA_STS_BODY" | grep -i "^mx:" | sed 's/mx:\s*//i' | tr -d ' \r\n')
  STS_MAX_AGE=$(echo "$MTA_STS_BODY" | grep -i "^max_age:" | sed 's/max_age:\s*//i' | tr -d ' \r\n')

  if [[ "$STS_MODE" == "enforce" ]]; then
    MTA_STS_RISK=0
    MTA_STS_STATUS="ENFORCE"
    MTA_STS_NOTE="MTA-STS 已配置且强制执行，邮件传输全程加密，防降级攻击"
  elif [[ "$STS_MODE" == "testing" ]]; then
    MTA_STS_RISK=1
    MTA_STS_STATUS="TESTING"
    MTA_STS_NOTE="MTA-STS 处于 testing 模式，不会强制拦截未加密连接"
  else
    MTA_STS_RISK=1
    MTA_STS_STATUS="CONFIGURED"
    MTA_STS_NOTE="MTA-STS 已配置但 mode 未明确，建议设为 enforce"
  fi

  MTA_STS_ENABLED=true

elif [[ "$HTTP_CODE" == "404" ]]; then
  echo "[MTA-STS] ❌ NOT CONFIGURED — endpoint returns 404" >&2
  MTA_STS_ENABLED=false
  MTA_STS_STATUS="NOT_FOUND"
  MTA_STS_RISK=2
  MTA_STS_NOTE="未配置 MTA-STS，邮件传输阶段可被中间人降级为明文（STARTTLS 降级攻击），建议部署 MTA-STS policy"
  STS_VERSION=""
  STS_MODE=""
  STS_MX=""
  STS_MAX_AGE=""

elif [[ "$HTTP_CODE" == "000" ]]; then
  echo "[MTA-STS] ❌ CONNECTION FAILED — cannot reach MTA-STS endpoint" >&2
  MTA_STS_ENABLED=false
  MTA_STS_STATUS="CONNECTION_FAILED"
  MTA_STS_RISK=2
  MTA_STS_NOTE="MTA-STS 端点无法访问，域名可能未配置或 DNS 解析失败"
  STS_VERSION=""
  STS_MODE=""
  STS_MX=""
  STS_MAX_AGE=""

else
  echo "[MTA-STS] ⚠️ UNEXPECTED — HTTP $HTTP_CODE" >&2
  MTA_STS_ENABLED=false
  MTA_STS_STATUS="UNEXPECTED_RESPONSE"
  MTA_STS_RISK=1
  MTA_STS_NOTE="MTA-STS 端点返回异常 HTTP 状态码: $HTTP_CODE"
  STS_VERSION=""
  STS_MODE=""
  STS_MX=""
  STS_MAX_AGE=""
fi

# Step 2: Check TLSRPT (TLS Reporting) — companion to MTA-STS
# _smtp._tls.<domain> TXT record
echo "[MTA-STS] Checking TLSRPT record..." >&2
TLSRPT_TXT=$(dig +short TXT "_smtp._tls.${DOMAIN}" 2>/dev/null | grep -v "^$" | head -1 || echo "")

if [[ -n "$TLSRPT_TXT" ]]; then
  echo "[MTA-STS] ✅ TLSRPT found: $TLSRPT_TXT" >&2
  TLSRPT_ENABLED=true
  TLSRPT_RISK=0
  TLSRPT_NOTE="TLSRPT 已配置，域名的 TLS 报告机制正常"
else
  echo "[MTA-STS] ℹ️ TLSRPT not found (optional)" >&2
  TLSRPT_ENABLED=false
  TLSRPT_RISK=0
  TLSRPT_NOTE="未配置 TLSRPT（可选），无法接收 TLS 连接问题报告"
fi

# Output JSON
echo "{"
echo "  \"domain\": \"$DOMAIN\","
echo "  \"mta_sts\": {"
echo "    \"enabled\": $MTA_STS_ENABLED,"
echo "    \"url\": \"$MTA_STS_URL\","
echo "    \"http_code\": \"$HTTP_CODE\","
echo "    \"policy_body\": \"$(echo "$MTA_STS_BODY" | tr -d '\n\r' | sed 's/"/\\"/g')\","
echo "    \"version\": \"$STS_VERSION\","
echo "    \"mode\": \"$STS_MODE\","
echo "    \"mx_pattern\": \"$STS_MX\","
echo "    \"max_age\": \"$STS_MAX_AGE\","
echo "    \"status\": \"$MTA_STS_STATUS\","
echo "    \"risk_score\": $MTA_STS_RISK,"
echo "    \"note\": \"$MTA_STS_NOTE\""
echo "  },"
echo "  \"tlsrpt\": {"
echo "    \"enabled\": $TLSRPT_ENABLED,"
echo "    \"record\": \"$(echo "$TLSRPT_TXT" | sed 's/"/\\"/g')\","
echo "    \"risk_score\": $TLSRPT_RISK,"
echo "    \"note\": \"$TLSRPT_NOTE\""
echo "  }"
echo "}"
