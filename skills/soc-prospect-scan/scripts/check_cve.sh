#!/bin/bash
# check_cve.sh — CVE vulnerability intelligence (NVD + CISA KEV cross-reference)
# Uses NVD API + CISA KEV JSON (both free, no API key required)
# Usage: ./check_cve.sh <domain>

set -e

DOMAIN="$1"
[[ -z "$DOMAIN" ]] && echo "Usage: $0 <domain>" && exit 1

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

echo "[CVE] Starting CVE scan for: $DOMAIN" >&2

# ─── Step 1: Detect web technologies ───
echo "[CVE] Detecting web technologies..." >&2
WEBTECH_JSON=$("$SCRIPT_DIR/check_web_tech.sh" "$DOMAIN" 2>/dev/null || echo '{"findings":[],"risks":[],"waf_detected":false}')

# Extract WAF status for risk adjustment (use temp file to avoid stdin conflict)
WEBTECH_TMP=$(mktemp)
echo "$WEBTECH_JSON" > "$WEBTECH_TMP"
WAF_DETECTED=$(python3 - "$WEBTECH_TMP" << 'PYEOF'
import json, sys
d = json.load(open(sys.argv[1]))
print("true" if d.get("waf_detected") else "false")
PYEOF
)
WAF_NOTE=$(python3 - "$WEBTECH_TMP" << 'PYEOF'
import json, sys
d = json.load(open(sys.argv[1]))
print(d.get("waf_note", ""))
PYEOF
)
rm -f "$WEBTECH_TMP"

# ─── Step 2: Extract products ───
T_PROD=$(mktemp)
python3 - "$WEBTECH_JSON" "$T_PROD" << 'PYEOF'
import json, re, sys

data = json.loads(sys.argv[1])
product_map = {
    "WordPress": "wordpress", "Drupal": "drupal", "jQuery": "jquery",
    "React": "react", "Vue.js": "vue", "Angular": "angular",
    "PHP": "php", "Apache": "apache", "Nginx": "nginx",
    "Apache Tomcat": "tomcat", "IIS": "microsoft-iis",
    "Express": "express", "Node.js": "node.js",
    "Spring": "spring_framework", "Django": "django",
    "Flask": "flask", "Laravel": "laravel",
    "DedeCMS": "dedecms", "ThinkPHP": "thinkphp",
    "Struts": "apache_struts", "Apache Struts": "apache_struts",
    "ThinkJS": "thinkjs",
}

findings = data.get("findings", [])
products = []
seen = set()

for f in findings:
    name = f.get("name","") or ""
    version = f.get("version","") or ""
    ftype = f.get("type","") or ""
    val = f.get("value","") or ""

    if not name:
        if ftype == "server":
            lv = val.lower()
            if "apache" in lv and "tomcat" not in lv: name = "Apache"
            elif "nginx" in lv: name = "Nginx"
            elif "iis" in lv: name = "IIS"
            elif "tomcat" in lv: name = "Apache Tomcat"
            else:
                parts = re.split(r'[/ \t]', val)
                name = parts[0] if parts else val
                vm = re.search(r'/(\d+\.\d+(?:\.\d+)?)', val)
                if vm: version = vm.group(1)
        elif ftype == "x-powered-by":
            lv = val.lower()
            if "php" in lv: name = "PHP"
            elif "express" in lv: name = "Express"
            elif "asp.net" in lv: name = "ASP.NET"

    if name and name not in seen:
        seen.add(name)
        cpe = product_map.get(name, name.lower().replace(" ","_").replace(".","_").replace("-","_"))
        products.append({"name": name, "version": version, "cpe_name": cpe})

for r in data.get("risks", []):
    detail = r.get("detail","") or ""
    vm = re.search(r'(\d+\.\d+(?:\.\d+)?)', detail)
    ver = vm.group(1) if vm else ""
    for pname, cpe in product_map.items():
        if pname.lower() in detail.lower():
            if not any(p["name"] == pname for p in products):
                products.append({"name": pname, "version": ver, "cpe_name": cpe})

with open(sys.argv[2], "w") as f:
    json.dump(products, f)
PYEOF

PRODUCT_COUNT=$(python3 -c "import json; print(len(json.load(open('$T_PROD'))))" 2>/dev/null || echo 0)
echo "[CVE] Detected $PRODUCT_COUNT products" >&2

# ─── Step 3: Load CISA KEV catalog (cached 24h) ───
KEV_CACHE="/tmp/cisa_kev_cache.json"
KEV_AGE_LIMIT=24

should_refresh=false
if [[ -f "$KEV_CACHE" ]]; then
  AGE_H=$(python3 -c "
import os, time
print(int((time.time()-os.path.getmtime('$KEV_CACHE'))/3600))
" 2>/dev/null || echo 999)
  [[ "$AGE_H" -ge "$KEV_AGE_LIMIT" ]] && should_refresh=true
else
  should_refresh=true
fi

if $should_refresh; then
  echo "[CVE] Refreshing CISA KEV cache..." >&2
  curl -s --max-time 30 --noproxy '*' \
    "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json" \
    -o "$KEV_CACHE.tmp" 2>/dev/null && \
    mv "$KEV_CACHE.tmp" "$KEV_CACHE" && \
    echo "[CVE] CISA KEV cache refreshed" >&2 || \
    echo "[CVE] CISA KEV download failed" >&2
fi

# Build CISA KEV lookup map: CVE_ID → metadata
KEV_MAP=$(mktemp)
KEV_COUNT=$(python3 - "$KEV_CACHE" "$KEV_MAP" << 'PYEOF'
import json, sys
kev = {}
try:
    with open(sys.argv[1]) as f:
        data = json.load(f)
    for entry in data.get("vulnerabilities", []):
        cid = entry.get("cveID","").upper()
        if cid:
            kev[cid] = {
                "dateAdded": entry.get("dateAdded",""),
                "dueDate": entry.get("dueDate",""),
                "name": entry.get("vulnerabilityName",""),
                "action": entry.get("requiredAction","")[:120]
            }
    print(len(kev))
    with open(sys.argv[2],"w") as f: json.dump(kev, f)
except Exception as e:
    print("0")
    with open(sys.argv[2],"w") as f: json.dump({},f)
PYEOF
)
echo "[CVE] CISA KEV: $KEV_COUNT known-exploited CVEs loaded" >&2

# ─── Step 4: Query NVD for each product, collect all CVEs ───
# All accumulated in Python arrays (no intermediate files during loop)
ACCUM_PY=$(mktemp)
cat > "$ACCUM_PY" << 'PYEOF'
import json, sys, urllib.request

# Load products
products = json.load(open(sys.argv[1])) if sys.argv[1] else []
accum = []  # list of dicts: {"id", "description", "cvss_score", "cvss_severity", "product", "in_cisa_kev", "kev_info"}
products_with_cves = 0

EXTRACT_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0?keywordSearch=%s&resultsPerPage=8"

for prow in products:
    pname = prow.get("name","")
    cpe = prow.get("cpe_name","")
    if not cpe:
        continue
    print(f"[CVE] Querying NVD for: {pname} ({cpe})...", file=sys.stderr)
    try:
        url = EXTRACT_URL % cpe
        req = urllib.request.Request(url, headers={"Accept":"application/json","User-Agent":"SOC-Scanner/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read())
    except Exception as e:
        print(f"[CVE] NVD query failed: {e}", file=sys.stderr)
        continue

    vulns = data.get("vulnerabilities", [])
    found = 0
    for v in vulns[:8]:
        cve = v.get("cve", {})
        cve_id = cve.get("id","")
        if not cve_id:
            continue
        descriptions = cve.get("descriptions", [])
        description = next((d.get("value","") for d in descriptions if d.get("lang")=="en"), "")
        metrics = cve.get("metrics", {})
        cvss_score = None; cvss_severity = None
        for key in ["cvssMetricV31","cvssMetricV30","cvssMetricV2"]:
            if metrics.get(key):
                cd = metrics[key][0].get("cvssData",{})
                cvss_score = cd.get("baseScore")
                cvss_severity = cd.get("baseSeverity"); break
        accum.append({
            "id": cve_id, "description": description[:200],
            "cvss_score": cvss_score, "cvss_severity": cvss_severity,
            "product": pname, "in_cisa_kev": False, "kev_info": None
        })
        found += 1

    if found > 0:
        products_with_cves += 1
        print(f"[CVE]   Found {found} CVEs for {pname}", file=sys.stderr)

print(f"[CVE] Total CVEs: {len(accum)}, products with CVEs: {products_with_cves}", file=sys.stderr)

# Load KEV map and cross-reference
kev_map = json.load(open(sys.argv[2])) if sys.argv[2] else {}
kev_hits = 0
for cve in accum:
    cid = cve["id"].upper()
    if cid in kev_map:
        cve["in_cisa_kev"] = True
        cve["kev_info"] = kev_map[cid]
        kev_hits += 1

accum.sort(key=lambda x: (
    not x.get("in_cisa_kev", False),
    -(float(x.get("cvss_score") or 0))
))

with open(sys.argv[3], "w") as f:
    json.dump({
        "accum": accum,
        "products_with_cves": products_with_cves,
        "kev_hits": kev_hits
    }, f)
print(f"[CVE] KEV hits: {kev_hits}", file=sys.stderr)
PYEOF

T_RESULT=$(mktemp)
python3 "$ACCUM_PY" "$T_PROD" "$KEV_MAP" "$T_RESULT"
rm -f "$ACCUM_PY"

PRODUCTS_WITH_CVES=$(python3 -c "import json; print(json.load(open('$T_RESULT'))['products_with_cves'])")
KEV_HITS=$(python3 -c "import json; print(json.load(open('$T_RESULT'))['kev_hits'])")
TOTAL_CVES=$(python3 -c "import json; print(len(json.load(open('$T_RESULT'))['accum']))")

# ─── Step 5: Build output JSON ───
python3 - "$DOMAIN" "$PRODUCT_COUNT" "$PRODUCTS_WITH_CVES" "$TOTAL_CVES" "$KEV_HITS" "$WAF_DETECTED" "$WAF_NOTE" "$T_RESULT" << 'PYEOF2'
import json, sys
from collections import defaultdict

domain = sys.argv[1]
products_checked = int(sys.argv[2])
products_with_cves = int(sys.argv[3])
total_cves = int(sys.argv[4])
kev_hits = int(sys.argv[5])
waf_detected = sys.argv[6] == "true"
waf_note_arg = sys.argv[7]
result_data = json.load(open(sys.argv[8]))
all_cves = result_data.get("accum", [])

by_product = defaultdict(list)
for c in all_cves:
    by_product[c.get("product","unknown")].append(c)

# Determine base risk (WAF/Bot盾 不提升评分，仅作信息标注)
if kev_hits > 0:
    risk = "HIGH"; risk_score = 3
    risk_note = f"发现 {kev_hits} 个 CVE 已被 CISA 列入已知主动利用漏洞（KEV）目录，优先级极高！"
elif total_cves > 10:
    risk = "HIGH"; risk_score = 3
    risk_note = f"发现 {total_cves} 个已知漏洞，建议优先修复高危项"
elif total_cves > 0:
    risk = "MEDIUM"; risk_score = 1
    risk_note = f"发现 {total_cves} 个已知漏洞，建议关注修复进度"
else:
    risk = "LOW"; risk_score = 0
    risk_note = "未发现相关已知漏洞，或目标技术栈不在 NVD 覆盖范围内"

# WAF/Bot盾 — 不提升评分，仅追加免责说明
if waf_detected:
    risk_note = f"[信息受限] 站点存在WAF/Bot盾，CVE扫描结果可能不完整；{risk_note}"

out = {
    "domain": domain,
    "products_checked": products_checked,
    "products_with_cves": products_with_cves,
    "total_cves_found": total_cves,
    "cisa_kev_hits": kev_hits,
    "waf_detected": waf_detected,
    "waf_note": waf_note_arg,
    "risk": risk,
    "risk_score": risk_score,
    "risk_note": risk_note,
    "cve_by_product": [{"product": p, "cves": cves} for p, cves in by_product.items()],
    "all_cves_sorted": all_cves[:10]
}
print(json.dumps(out, ensure_ascii=False, indent=2))
PYEOF2

rm -f "$T_PROD" "$KEV_MAP" "$T_RESULT"
