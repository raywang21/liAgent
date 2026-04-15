#!/bin/bash
# check_typosquatting.sh — Domain typo-squatting / typosquatting detection
# Generates common typo variants and checks if they are registered (resolve to A record)
# Usage: ./check_typosquatting.sh <domain>
# Output: JSON

set -e

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

# Extract base name and TLD
if [[ "$DOMAIN" == *"."* ]]; then
  BASE="${DOMAIN%.*}"
  TLD="${DOMAIN##*.}"
else
  BASE="$DOMAIN"
  TLD=""
fi

# TLD alternatives to check
TLD_ALT=("com" "cn" "net" "org" "io" "co" "ai" "app")

# Generate typo variants
generate_variants() {
  local domain="$1"
  local base="$2"
  local tld="$3"
  local variants=()

  # 1. Character omission (alipay → alipy, alipa, aliay ...)
  for i in $(seq 0 $((${#base} - 1))); do
    variants+=("${base:0:$i}${base:$((i+1))}.${tld}")
  done

  # 2. Character duplication (alipay → aalipay, aliipay ...)
  for i in $(seq 0 $((${#base} - 1))); do
    char="${base:$i:1}"
    variants+=("${base:0:$i}${char}${base:$i}.${tld}")
  done

  # 3. Adjacent character swap (alipay → laipay, ailpay, alipya ...)
  for i in $(seq 0 $((${#base} - 2))); do
    swapped="${base:0:$i}${base:$((i+1)):1}${base:$i:1}${base:$((i+2))}"
    variants+=("${swapped}.${tld}")
  done

  # 4. Keyboard adjacency (common mistakes)
  # q→a, i→o, o→p, a→s, l→k, y→u, p→o
  declare -A keyboard_adj=(
    [q]=a [a]=q
    [i]=o [o]=i
    [l]=k [k]=l
    [y]=u [u]=y
    [p]=o [e]=r
    [s]=a [d]=s
  )
  for i in $(seq 0 $((${#base} - 1))); do
    char="${base:$i:1}"
    if [[ -n "${keyboard_adj[$char]}" ]]; then
      adj="${keyboard_adj[$char]}"
      swapped="${base:0:$i}${adj}${base:$((i+1))}"
      variants+=("${swapped}.${tld}")
    fi
  done

  # 5. Dot omission / addition (alipay.com → alipaycom.com, ali.pay.com)
  if [[ -n "$tld" ]]; then
    variants+=("${base}${tld}.${tld}")
    if [[ ${#base} -gt 2 ]]; then
      variants+=("${base:0:3}.${base:3}.${tld}")
    fi
  fi

  # 6. Common typos for specific brands
  # Google: googel, gogle, googl, g00gle
  # Amazon: amozn, amason, amazn
  # PayPal: paypal, pyapal, paypall

  # 7. Homoglyphs (0=O, 1=l, l=1, rn=m)
  declare -A homoglyphs=(
    [0]=o [o]=0
    [1]=l [l]=1
    [rn]=m [m]=rn
  )
  for i in $(seq 0 $((${#base} - 1))); do
    char="${base:$i:1}"
    if [[ -n "${homoglyphs[$char]}" ]]; then
      sub="${homoglyphs[$char]}"
      replaced="${base:0:$i}${sub}${base:$((i+1))}"
      variants+=("${replaced}.${tld}")
    fi
  done

  # 8. TLD swap (.com → .cn, .net, .io ...)
  if [[ -n "$tld" && "$tld" != "com" ]]; then
    variants+=("${base}.com")
  fi
  for alt_tld in "${TLD_ALT[@]}"; do
    if [[ "$alt_tld" != "$tld" ]]; then
      variants+=("${base}.${alt_tld}")
    fi
  done

  # Print unique variants
  printf '%s\n' "${variants[@]}" | sort -u
}

echo "[INFO] Generating typo variants for: $domain" >&2

VARIANTS=$(generate_variants "$domain" "$BASE" "$TLD")
VARIANT_COUNT=$(echo "$VARIANTS" | wc -l)
echo "[INFO] Generated $VARIANT_COUNT variants" >&2

declare -A found_domains
registered_count=0

for variant in $VARIANTS; do
  # Skip if same as original
  [[ "$variant" == "$domain" ]] && continue

  # Check if A record resolves
  if result=$(dig +short A "$variant" 2>/dev/null | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | head -1); then
    found_domains["$variant"]="$result"
    registered_count=$((registered_count + 1))
    echo "[FOUND] $variant → $result" >&2
  fi
done

# Build JSON
echo "{"
echo "  \"domain\": \"$domain\","
echo "  \"base\": \"$BASE\","
echo "  \"tld\": \"$TLD\","
echo "  \"variants_checked\": $VARIANT_COUNT,"
echo "  \"registered_count\": $registered_count,"

echo "  \"registered_domains\": ["
first=true
for variant in "${!found_domains[@]}"; do
  ip="${found_domains[$variant]}"
  if [[ "$first" == true ]]; then
    first=false
  else
    echo ","
  fi
  echo -n "    {\"domain\": \"$variant\", \"ip\": \"$ip\"}"
done
echo ""
echo "  ],"

# Risk assessment
if [[ $registered_count -gt 5 ]]; then
  risk="HIGH"
  risk_score=3
  risk_note="发现 $registered_count 个已注册的域名变体，存在抢注或钓鱼风险"
elif [[ $registered_count -gt 0 ]]; then
  risk="MEDIUM"
  risk_score=1
  risk_note="发现 $registered_count 个已注册的域名变体，建议关注"
else
  risk="LOW"
  risk_score=0
  risk_note="未发现已注册的域名变体，抢注风险低"
fi

echo "  \"risk\": \"$risk\","
echo "  \"risk_score\": $risk_score,"
echo "  \"risk_note\": \"$risk_note\""
echo "}"
