#!/bin/bash
# check_https_security.sh — Passive OSINT HTTPS/SSL security check
# 包含：证书信息、安全响应头、HTTP→HTTPS重定向、TLS版本、CN/SAN匹配
# Usage: ./check_https_security.sh <domain> [port]
# Output: JSON

set -e

DOMAIN="$1"
PORT="${2:-443}"

if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain> [port]" >&2
  exit 1
fi

# Normalize: strip https://, www., trailing slashes
ORIG_DOMAIN="$DOMAIN"
DOMAIN=$(echo "$DOMAIN" | sed 's|https\?://||' | sed 's|^www\.||' | cut -d'/' -f1)

echo "=== HTTPS Security Check: $DOMAIN:$PORT ===" >&2

# ⚠️ Unset proxy to avoid interference
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

# ─────────────────────────────────────────────
# 1. SSL Certificate Check
# ─────────────────────────────────────────────
CERT_INFO=$(echo | openssl s_client -servername "$DOMAIN" -connect "$DOMAIN:$PORT" -showcerts 2>/dev/null | openssl x509 -noout -issuer -subject -dates -serial 2>/dev/null)

if [[ -z "$CERT_INFO" ]]; then
  echo "[ERROR] Could not retrieve SSL certificate" >&2
  CERT_JSON="null"
else
  ISSUER=$(echo "$CERT_INFO" | grep issuer | sed 's/.*= //')
  SUBJECT=$(echo "$CERT_INFO" | grep subject | sed 's/.*= //')
  NOT_BEFORE=$(echo "$CERT_INFO" | grep 'notBefore=' | cut -d'=' -f2)
  NOT_AFTER=$(echo "$CERT_INFO" | grep 'notAfter=' | cut -d'=' -f2)
  SERIAL=$(echo "$CERT_INFO" | grep 'serial=' | cut -d'=' -f2)

  # Expiry check
  EXPIRES_EPOCH=$(date -d "$NOT_AFTER" +%s 2>/dev/null || date -j -f "%b %d %H:%M:%S %Y" "$NOT_AFTER" +%s 2>/dev/null)
  NOW_EPOCH=$(date +%s)

  if [[ -n "$EXPIRES_EPOCH" && "$EXPIRES_EPOCH" -lt "$NOW_EPOCH" ]]; then
    CERT_STATUS="expired"
  elif [[ -n "$EXPIRES_EPOCH" ]]; then
    DAYS_LEFT=$(( (EXPIRES_EPOCH - NOW_EPOCH) / 86400 ))
    if [[ "$DAYS_LEFT" -lt 30 ]]; then
      CERT_STATUS="expiring_soon:${DAYS_LEFT}d"
    else
      CERT_STATUS="valid:${DAYS_LEFT}d"
    fi
  else
    CERT_STATUS="unknown"
  fi

  echo "[FOUND] Issuer: $ISSUER" >&2
  echo "[FOUND] Subject: $SUBJECT" >&2
  echo "[FOUND] Valid until: $NOT_AFTER ($CERT_STATUS)" >&2

  ISSUER=$(echo "$ISSUER" | sed 's/"/\\"/g')
  SUBJECT=$(echo "$SUBJECT" | sed 's/"/\\"/g')
  CERT_JSON=$(cat <<EOF
{
  "issuer": "$ISSUER",
  "subject": "$SUBJECT",
  "not_before": "$NOT_BEFORE",
  "not_after": "$NOT_AFTER",
  "serial": "$SERIAL",
  "status": "$CERT_STATUS"
}
EOF
)
fi

# ─────────────────────────────────────────────
# 2. CN / SAN Mismatch Detection (NEW)
# ─────────────────────────────────────────────
echo "" >&2
echo "[NEW] Checking certificate CN/SAN match..." >&2

# Extract CN and all SANs from the certificate
CERT_FULL=$(echo | openssl s_client -servername "$DOMAIN" -connect "$DOMAIN:$PORT" -showcerts 2>/dev/null | openssl x509 -noout -text 2>/dev/null)

# CN: extract from Subject
CN=$(echo "$CERT_FULL" | sed -n '/Subject:/,/Issuer:/p' | grep -m1 "CN\s*=" | sed 's/.*CN\s*=\s*//' | sed 's/,.*//' | tr -d ' ')

# SANs: extract DNS entries from Subject Alternative Name section
# Look for "DNS:" entries in the certificate
SAN_LIST=$(echo "$CERT_FULL" | sed -n '/Subject Alternative Name:/,/-----/p' | grep -oE 'DNS:[a-zA-Z0-9*._\-]+' | sed 's/^DNS://' | sort -u)

echo "[NEW] Certificate CN: $CN" >&2
echo "[NEW] SAN entries: $SAN_LIST" >&2

# Check if domain matches CN or any SAN
# Normalize domain for comparison
NORM_DOMAIN=$(echo "$DOMAIN" | tr '[:upper:]' '[:lower:]')
CN_NORM=$(echo "$CN" | tr '[:upper:]' '[:lower:]' | sed 's/^\*\*.//' | sed 's/^\*\.//')

# Wildcard match helper
match_wild() {
  local pattern="$1"   # e.g. "ambishi.com" from "*.ambishi.com"
  local target="$2"   # e.g. "ambishi.com"
  [[ "$target" == "$pattern" || "$target" == "*.$pattern" ]] && return 0
  # Also handle the case where CN is "*.example.com" and domain is "www.example.com"
  echo "$pattern" | grep -q '^\*\.' && {
    local base=$(echo "$pattern" | sed 's/^\*\.//')
    [[ "$target" == "$base" || "$target" == *"$base" ]] && return 0
  }
  return 1
}

CN_MATCH=false
if [[ -n "$CN" ]]; then
  # Extract base pattern (remove leading *.)
  CN_PATTERN=$(echo "$CN_NORM" | sed 's/^\*\.\*\.//' | sed 's/^\*\.//')
  if [[ "$NORM_DOMAIN" == "$CN_PATTERN" || "$NORM_DOMAIN" == "$CN_NORM" ]]; then
    CN_MATCH=true
  elif [[ "$CN" == "*."* ]]; then
    # Wildcard cert: check if domain matches the pattern
    CN_BASE=$(echo "$CN_NORM" | sed 's/^\*\.\(\*\.\)\?//')
    if [[ "$NORM_DOMAIN" == "$CN_BASE" || "$NORM_DOMAIN" == *"$CN_BASE" ]]; then
      CN_MATCH=true
    fi
  fi
fi

SAN_MATCH=false
if [[ -n "$SAN_LIST" ]]; then
  for san in $SAN_LIST; do
    san_norm=$(echo "$san" | tr '[:upper:]' '[:lower:]' | sed 's/^\*\.\(\*\.\)\?//')
    if [[ "$NORM_DOMAIN" == "$san_norm" || "$NORM_DOMAIN" == "$san" ]]; then
      SAN_MATCH=true
      break
    elif [[ "$san" == "*."* ]]; then
      san_base=$(echo "$san_norm" | sed 's/^\*\.\(\*\.\)\?//')
      if [[ "$NORM_DOMAIN" == "$san_base" || "$NORM_DOMAIN" == *"$san_base" ]]; then
        SAN_MATCH=true
        break
      fi
    fi
  done
fi

if [[ "$CN_MATCH" == true || "$SAN_MATCH" == true ]]; then
  CN_SAN_STATUS="MATCH"
  CN_SAN_RISK=0
  CN_SAN_NOTE="证书 CN/SAN 与访问域名匹配"
  echo "[NEW] ✅ CN/SAN: MATCH ($DOMAIN)" >&2
else
  CN_SAN_STATUS="MISMATCH"
  CN_SAN_RISK=2
  CN_SAN_NOTE="证书 CN/SAN 与访问域名不匹配，可能存在配置异常或中间人风险"
  echo "[NEW] ⚠️ CN/SAN: MISMATCH (CN=$CN, SAN=$SAN_LIST)" >&2
fi

# ─────────────────────────────────────────────
# 3. HTTP → HTTPS Redirect Check (NEW)
# ─────────────────────────────────────────────
echo "" >&2
echo "[NEW] Checking HTTP → HTTPS redirect..." >&2

HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 8 -I "http://$DOMAIN/" 2>/dev/null || echo "000")
HTTP_LOCATION=$(curl -s -o /dev/null -w "%{redirect_url}" --max-time 8 -I "http://$DOMAIN/" 2>/dev/null || echo "")

if [[ "$HTTP_CODE" == "200" ]]; then
  HTTP_REDIRECT_STATUS="NO_REDIRECT"
  HTTP_REDIRECT_RISK=2
  HTTP_REDIRECT_NOTE="HTTP 站点可直接访问（未重定向到 HTTPS），可能被降级攻击"
  echo "[NEW] ⚠️ HTTP → HTTPS: NO REDIRECT (HTTP 200 OK)" >&2
elif [[ "$HTTP_CODE" == "301" || "$HTTP_CODE" == "302" ]]; then
  if echo "$HTTP_LOCATION" | grep -qi "^https"; then
    HTTP_REDIRECT_STATUS="REDIRECT_TO_HTTPS"
    HTTP_REDIRECT_RISK=0
    HTTP_REDIRECT_NOTE="HTTP 正确重定向到 HTTPS"
    echo "[NEW] ✅ HTTP → HTTPS: redirects to $HTTP_LOCATION" >&2
  else
    HTTP_REDIRECT_STATUS="REDIRECT_OTHER"
    HTTP_REDIRECT_RISK=1
    HTTP_REDIRECT_NOTE="HTTP 重定向到 $HTTP_LOCATION（非 HTTPS），请检查"
    echo "[NEW] ⚠️ HTTP → HTTPS: redirects elsewhere → $HTTP_LOCATION" >&2
  fi
elif [[ "$HTTP_CODE" == "000" ]]; then
  HTTP_REDIRECT_STATUS="CONNECTION_FAILED"
  HTTP_REDIRECT_RISK=0
  HTTP_REDIRECT_NOTE="HTTP 端口无法连接（可能未开放），无降级风险"
  echo "[NEW] ℹ️ HTTP → HTTPS: connection failed (port 80 not open)" >&2
else
  HTTP_REDIRECT_STATUS="OTHER"
  HTTP_REDIRECT_RISK=1
  HTTP_REDIRECT_NOTE="HTTP 返回 $HTTP_CODE，请检查配置"
  echo "[NEW] ⚠️ HTTP → HTTPS: code=$HTTP_CODE location=$HTTP_LOCATION" >&2
fi

# ─────────────────────────────────────────────
# 4. TLS 1.0 / 1.1 Detection (NEW)
# ─────────────────────────────────────────────
echo "" >&2
echo "[NEW] Checking TLS 1.0/1.1 support..." >&2

check_tls() {
  local version="$1"   # "tls1" or "tls1_1"
  local output
  output=$(echo | openssl s_client -connect "$DOMAIN:$PORT" "-$version" 2>&1)
  if echo "$output" | grep -qi "no protocols available\|no ciphers available"; then
    echo "DISABLED"
  elif echo "$output" | grep -qi "CONNECTED\|Protocol.*$version"; then
    echo "ENABLED"
  else
    echo "UNKNOWN"
  fi
}

TLS1_STATUS=$(check_tls "tls1")
TLS11_STATUS=$(check_tls "tls1_1")
TLS12_STATUS=$(check_tls "tls1_2")

if [[ "$TLS1_STATUS" == "ENABLED" ]]; then
  TLS_RISK=3
  TLS_NOTE="TLS 1.0 已废弃，存在 POODLE/BEAST 攻击风险，建议立即禁用"
  echo "[NEW] ⚠️ TLS 1.0: ENABLED (RISK)" >&2
else
  echo "[NEW] ✅ TLS 1.0: DISABLED" >&2
fi

if [[ "$TLS11_STATUS" == "ENABLED" ]]; then
  TLS_RISK=3
  TLS_NOTE="TLS 1.1 已废弃，存在 POODLE/BEAST 攻击风险，建议立即禁用"
  echo "[NEW] ⚠️ TLS 1.1: ENABLED (RISK)" >&2
else
  echo "[NEW] ✅ TLS 1.1: DISABLED" >&2
fi

if [[ "$TLS1_STATUS" != "ENABLED" && "$TLS11_STATUS" != "ENABLED" ]]; then
  TLS_RISK=0
  TLS_NOTE="TLS 1.0/1.1 均已禁用，符合现代安全标准"
fi

echo "[NEW] TLS 1.2: $TLS12_STATUS" >&2

# ─────────────────────────────────────────────
# 5. HTTP Security Headers
# ─────────────────────────────────────────────
HEADERS=$(curl -s -L -k --max-time 10 -A "Mozilla/5.0" -I "https://$DOMAIN:$PORT/" 2>/dev/null)

get_header() {
  echo "$HEADERS" | grep -i "^$1:" | cut -d: -f2- | sed 's/^ *//' | tr -d '\r\n' | head -c 500
}

HSTS=$(get_header "Strict-Transport-Security")
CSP=$(get_header "Content-Security-Policy")
XFRAME=$(get_header "X-Frame-Options")
XCONTENT=$(get_header "X-Content-Type-Options")
REFERRER=$(get_header "Referrer-Policy")
PERMISSIONS=$(get_header "Permissions-Policy")
XSS=$(get_header "X-XSS-Protection")
CACHE=$(get_header "Cache-Control")

echo "" >&2
echo "[CHECK] HSTS: ${HSTS:-not set}" >&2
echo "[CHECK] CSP: ${CSP:-not set}" >&2
echo "[CHECK] X-Frame-Options: ${XFRAME:-not set}" >&2
echo "[CHECK] X-Content-Type-Options: ${XCONTENT:-not set}" >&2
echo "[CHECK] Referrer-Policy: ${REFERRER:-not set}" >&2
echo "[CHECK] Permissions-Policy: ${PERMISSIONS:-not set}" >&2

sanitize_json() {
  echo "$1" | sed 's/\\/\\\\/g' | sed 's/"/\\"/g' | tr -cd '[:print:]'
}

HSTS_J=$([[ -n "$HSTS" ]] && echo "\"$(sanitize_json "$HSTS")\"" || echo "null")
CSP_J=$([[ -n "$CSP" ]] && echo "\"$(sanitize_json "$CSP")\"" || echo "null")
XFRAME_J=$([[ -n "$XFRAME" ]] && echo "\"$(sanitize_json "$XFRAME")\"" || echo "null")
XCONTENT_J=$([[ -n "$XCONTENT" ]] && echo "\"$(sanitize_json "$XCONTENT")\"" || echo "null")
REFERRER_J=$([[ -n "$REFERRER" ]] && echo "\"$(sanitize_json "$REFERRER")\"" || echo "null")
PERMISSIONS_J=$([[ -n "$PERMISSIONS" ]] && echo "\"$(sanitize_json "$PERMISSIONS")\"" || echo "null")
XSS_J=$([[ -n "$XSS" ]] && echo "\"$(sanitize_json "$XSS")\"" || echo "null")
CACHE_J=$([[ -n "$CACHE" ]] && echo "\"$(sanitize_json "$CACHE")\"" || echo "null")

# ─────────────────────────────────────────────
# 6. Output JSON
# ─────────────────────────────────────────────
cat <<EOF
{
  "domain": "$DOMAIN",
  "original_domain": "$ORIG_DOMAIN",
  "port": $PORT,
  "ssl": $CERT_JSON,
  "cn_san_check": {
    "cn": "$CN",
    "san_list": "$(echo "$SAN_LIST" | tr '\n' ' ' | sed 's/ $//')",
    "status": "$CN_SAN_STATUS",
    "risk_score": $CN_SAN_RISK,
    "note": "$CN_SAN_NOTE"
  },
  "http_to_https": {
    "http_code": "$HTTP_CODE",
    "redirect_location": "$HTTP_LOCATION",
    "status": "$HTTP_REDIRECT_STATUS",
    "risk_score": $HTTP_REDIRECT_RISK,
    "note": "$HTTP_REDIRECT_NOTE"
  },
  "tls_versions": {
    "tls_1_0": "$TLS1_STATUS",
    "tls_1_1": "$TLS11_STATUS",
    "tls_1_2": "$TLS12_STATUS",
    "risk_score": $TLS_RISK,
    "note": "$TLS_NOTE"
  },
  "headers": {
    "strict_transport_security": $HSTS_J,
    "content_security_policy": $CSP_J,
    "x_frame_options": $XFRAME_J,
    "x_content_type_options": $XCONTENT_J,
    "referrer_policy": $REFERRER_J,
    "permissions_policy": $PERMISSIONS_J,
    "xss_protection": $XSS_J,
    "cache_control": $CACHE_J
  }
}
EOF
