#!/bin/bash
# check_web_tech.sh — Web technology stack analysis (supply chain & third-party components)
# Usage: ./check_web_tech.sh <domain>
# Output: JSON with findings
#
# Analyzes HTTP headers, HTML source, and JS to identify:
#   - CMS: WordPress, Drupal, Joomla, etc.
#   - JavaScript frameworks: jQuery, React, Vue, Angular, etc.
#   - CDN fingerprints
#   - Server type and version disclosure
#   - Third-party scripts (analytics, ads, tracking)
#
# No API key required — purely passive HTTP fetch + HTML parsing

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

DOMAIN=$(echo "$DOMAIN" | sed 's|https\?://||' | sed 's|^www\.||' | cut -d'/' -f1)

echo "[Web Tech] Analyzing tech stack for: $DOMAIN" >&2

# === Fetch homepage HTML ===
HTML=$(curl -s --max-time 15 -L \
  -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36" \
  -H "Accept: text/html,application/xhtml+xml" \
  -H "Accept-Language: en-US,en;q=0.9" \
  "http://$DOMAIN" 2>/dev/null)

HTTPS_HTML=$(curl -s --max-time 15 -L \
  -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36" \
  -H "Accept: text/html,application/xhtml+xml" \
  -H "Accept-Language: en-US,en;q=0.9" \
  "https://$DOMAIN" 2>/dev/null)

# Prefer HTTPS if it returns content
if [[ -n "$HTTPS_HTML" && ${#HTTPS_HTML} -gt 500 ]]; then
  HTML="$HTTPS_HTML"
  PROTOCOL="https"
else
  PROTOCOL="http"
fi

# === WAF / Bot Detection (run before early exit) ===
WAF_DETECTED=false
WAF_NOTE_CN=""
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# Check 1: TLS renegotiation
WAF_CHECK=$(curl -v --tlsv1.3 --tlsv1.2 \
  -A "$UA" \
  -H "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8" \
  -H "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8" \
  --max-time 15 \
  "https://$DOMAIN" 2>&1)

if echo "$WAF_CHECK" | grep -qi "renegotiat"; then
  WAF_DETECTED=true
  WAF_NOTE_CN="检测到TLS重协商，疑似Bot检测/WAF盾激活"
fi

# Check 2: Short body 403
BODY_INFO=$(curl -s --tlsv1.3 --tlsv1.2 \
  -A "$UA" \
  -H "Accept-Language: zh-CN,zh;q=0.9,en;q=0.8" \
  --max-time 15 \
  -o /dev/null -w "%{http_code}|%{size_download}" \
  "https://$DOMAIN" 2>/dev/null)
BODY_CODE="${BODY_INFO%%|*}"
BODY_SIZE="${BODY_INFO##*|}"
if [[ "$BODY_CODE" == "403" && "${BODY_SIZE:-0}" -lt 600 ]]; then
  WAF_DETECTED=true
  WAF_NOTE_CN="检测到短body 403响应（${BODY_SIZE}字节），疑似WAF/Anti-bot拦截"
fi

# Check 3: nginx 空壳 403 页面特征（H1 403 + nginx server + body < 600）
BODY_403_CHR=$(curl -s --tlsv1.3 --tlsv1.2 -A "$UA" -H "Accept-Language: zh-CN,zh;q=0.9" --max-time 15 "https://$DOMAIN" 2>/dev/null)
BODY_403_LEN=${#BODY_403_CHR}
if echo "$BODY_403_CHR" | grep -qi "<h1>403" && echo "$BODY_403_CHR" | grep -qi "nginx" && [[ "$BODY_403_LEN" -lt 600 ]]; then
  WAF_DETECTED=true
  WAF_NOTE_CN="检测到nginx空壳403页面（${BODY_403_LEN}字节），疑似WAF/Anti-bot拦截"
fi

if $WAF_DETECTED; then
  echo "[WAF] $WAF_NOTE_CN" >&2
fi

# Early exit (include WAF info)
if [[ -z "$HTML" || ${#HTML} -lt 200 ]]; then
  echo "{\"domain\": \"$DOMAIN\", \"error\": \"Could not fetch page\", \"findings\": [], \"risks\": [], \"risk_score\": 0, \"waf_detected\": $WAF_DETECTED, \"waf_note\": \"$WAF_NOTE_CN\"}"
  exit 0
fi

# === Extract HTTP headers ===
HEADERS=$(curl -s --max-time 10 -I -L \
  -A "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36" \
  "https://$DOMAIN" 2>/dev/null)

# === Write HTML to temp file (avoid stdin conflict with heredoc) ===
HTML_TMP=$(mktemp)
echo "$HTML" > "$HTML_TMP"

# === Parse findings — Python reads from temp files ===
PY_SCRIPT=$(mktemp)
cat > "$PY_SCRIPT" << 'PYEOF'
import json, sys, re

html_file = sys.argv[1]
domain    = sys.argv[2]
protocol  = sys.argv[3]
waf_det   = sys.argv[4] == "true"
waf_note  = sys.argv[5]

with open(html_file) as f:
    html = f.read()

headers_raw = sys.argv[6] if len(sys.argv) > 6 else ""
findings = []
risks = []

# ---- Server header ----
server_match = re.search(r'Server:\s*(.+)', headers_raw, re.IGNORECASE)
if server_match:
    server = server_match.group(1).strip()
    findings.append({"type": "server", "value": server, "severity": "info"})
    if re.search(r'\d+\.\d+\.\d+', server):
        risks.append({"item": "Server版本泄露", "detail": f"Server头暴露版本: {server}", "score": 2})

# ---- X-Powered-By ----
powered_match = re.search(r'X-Powered-By:\s*(.+)', headers_raw, re.IGNORECASE)
if powered_match:
    powered = powered_match.group(1).strip()
    findings.append({"type": "x-powered-by", "value": powered, "severity": "warning"})
    if re.search(r'\d+\.\d+', powered):
        risks.append({"item": "X-Powered-By版本泄露", "detail": f"暴露技术栈版本: {powered}", "score": 2})

# ---- WordPress ----
wp_generator = re.search(r'<meta name="generator" content="WordPress[^"]*"', html, re.IGNORECASE)
wp_paths = re.search(r'/wp-content/|/wp-includes/|wp-json', html, re.IGNORECASE)
wp_version = re.search(r'ver=([0-9]+\.[0-9]+(?:\.[0-9]+)?)[&"\']', html, re.IGNORECASE)
if wp_generator or wp_paths:
    wp_ver = wp_version.group(1) if wp_version else "unknown"
    findings.append({"type": "cms", "name": "WordPress", "version": wp_ver, "severity": "high"})
    major = int(wp_ver.split('.')[0]) if wp_ver != "unknown" and wp_ver[0].isdigit() else 999
    if major < 6:
        risks.append({"item": "WordPress版本过旧", "detail": f"检测到 WordPress {wp_ver}，存在已知高危漏洞", "score": 3})
    elif major < 7:
        risks.append({"item": "WordPress版本偏低", "detail": f"WordPress {wp_ver}，建议升级", "score": 1})

# ---- Drupal ----
dru_paths = re.search(r'/sites/default|/modules/|/themes/', html)
dru_gen = re.search(r'<meta name="Generator" content="Drupal', html, re.IGNORECASE)
if dru_paths or dru_gen:
    findings.append({"type": "cms", "name": "Drupal", "severity": "high"})

# ---- jQuery ----
jq_version = re.search(r'jquery[/\-]([0-9]+\.[0-9]+(?:\.[0-9]+)?)(?:\.min)?\.js', html, re.IGNORECASE)
if jq_version:
    jqv = jq_version.group(1)
    findings.append({"type": "js_framework", "name": "jQuery", "version": jqv, "source": "inline"})
    major = int(jqv.split('.')[0]) if jqv[0].isdigit() else 999
    minor = int(jqv.split('.')[1]) if '.' in jqv and jqv.split('.')[1].isdigit() else 999
    if major < 3:
        risks.append({"item": "jQuery版本严重过旧", "detail": f"jQuery {jqv} 存在XSS/RCE等高危漏洞", "score": 3})
    elif major == 3 and minor < 6:
        risks.append({"item": "jQuery版本偏低", "detail": f"jQuery {jqv} 建议升级到最新3.x", "score": 1})

# ---- React ----
react_match = re.search(r'react[@.]([0-9]+\.[0-9]+)', html)
react_dom = re.search(r'_react-dom/|/react@', html)
if react_match or react_dom:
    rv = react_match.group(1) if react_match else "detected"
    findings.append({"type": "js_framework", "name": "React", "version": rv, "severity": "info"})

# ---- Vue ----
vue_match = re.search(r'vue[@.]([0-9]+\.[0-9]+)', html)
vue_cdn = re.search(r'cdn\.vuejs\.org', html, re.IGNORECASE)
if vue_match or vue_cdn:
    vv = vue_match.group(1) if vue_match else "detected"
    findings.append({"type": "js_framework", "name": "Vue.js", "version": vv, "severity": "info"})

# ---- Angular ----
ng_match = re.search(r'@angular/core[@.]([0-9]+\.[0-9]+)', html)
if ng_match:
    findings.append({"type": "js_framework", "name": "Angular", "version": ng_match.group(1), "severity": "info"})

# ---- Node.js/Express ----
if "express" in headers_raw.lower() or "node" in headers_raw.lower():
    findings.append({"type": "backend", "name": "Node.js/Express", "severity": "info"})

# ---- PHP version disclosure ----
php_match = re.search(r'X-Powered-By.*PHP/([0-9]+\.[0-9]+)', headers_raw, re.IGNORECASE)
if php_match:
    findings.append({"type": "backend", "name": "PHP", "version": php_match.group(1), "severity": "warning"})
    pv = int(php_match.group(1).split('.')[0])
    if pv < 8:
        risks.append({"item": "PHP版本过旧", "detail": f"PHP {php_match.group(1)} 已停止安全更新", "score": 2})

# ---- ASP.NET ----
asp_match = re.search(r'X-Powered-By.*ASP\.NET', headers_raw, re.IGNORECASE)
if asp_match:
    findings.append({"type": "backend", "name": "ASP.NET", "severity": "info"})

# ---- Cloud platform detection ----
if "x-serveby" in headers_raw.lower() or "x-akamai" in headers_raw.lower():
    findings.append({"type": "cdn", "name": "Akamai", "severity": "info"})
if "x-amz" in headers_raw.lower() or "x-amz-" in headers_raw.lower():
    findings.append({"type": "cdn", "name": "AWS/CloudFront", "severity": "info"})
if "cf-ray" in headers_raw.lower():
    findings.append({"type": "cdn", "name": "Cloudflare", "severity": "info"})

# ---- Analytics/tracking scripts ----
ga_match = re.search(r'google-analytics\.com|googletagmanager\.com', html, re.IGNORECASE)
if ga_match:
    findings.append({"type": "analytics", "name": "Google Analytics/TagManager", "severity": "info"})

# ---- WordPress login page ----
wp_login = re.search(r'wp-login\.php|wp-admin', html, re.IGNORECASE)
if wp_login:
    findings.append({"type": "security", "name": "WordPress管理后台可枚举", "severity": "warning"})
    risks.append({"item": "WordPress后台地址暴露", "detail": "攻击者可枚举登录入口，建议限制访问或使用WAF保护", "score": 1})

# ---- Check for missing security headers ----
security_headers = {
    "Content-Security-Policy": re.search(r'Content-Security-Policy:', headers_raw, re.IGNORECASE),
    "X-Frame-Options": re.search(r'X-Frame-Options:', headers_raw, re.IGNORECASE),
    "X-Content-Type-Options": re.search(r'X-Content-Type-Options:', headers_raw, re.IGNORECASE),
    "Strict-Transport-Security": re.search(r'Strict-Transport-Security:', headers_raw, re.IGNORECASE),
}
for hdr, found in security_headers.items():
    if not found:
        if hdr == "Content-Security-Policy":
            risks.append({"item": "缺失CSP头部", "detail": "无法防范XSS/注入攻击", "score": 1})
        elif hdr == "X-Frame-Options":
            risks.append({"item": "缺失X-Frame-Options", "detail": "存在点击劫持风险", "score": 1})
        elif hdr == "X-Content-Type-Options":
            risks.append({"item": "缺失X-Content-Type-Options", "detail": "浏览器可能执行MIME嗅探攻击", "score": 0})
        elif hdr == "Strict-Transport-Security":
            risks.append({"item": "缺失HSTS", "detail": "无法防止SSL剥离攻击", "score": 1})

# WAF/Bot盾 — 不作为风险项，仅在 JSON 中记录，供 CVE 环节参考
total_score = min(sum(r["score"] for r in risks), 9)

output = {
    "domain": domain,
    "protocol": protocol,
    "total_findings": len(findings),
    "findings": findings,
    "risks": risks,
    "risk_score": total_score,
    "has_components": len(findings) > 0,
    "waf_detected": waf_det,
    "waf_note": waf_note,
    "note": ("检测到%d个组件，%d个风险项" % (len(findings), len(risks))) if findings else "未检测到第三方组件"
}
print(json.dumps(output, ensure_ascii=False, indent=2))
PYEOF

RESULT=$(python3 "$PY_SCRIPT" "$HTML_TMP" "$DOMAIN" "$PROTOCOL" "$WAF_DETECTED" "$WAF_NOTE_CN" "$HEADERS")
rm -f "$HTML_TMP" "$PY_SCRIPT"
echo "$RESULT"
