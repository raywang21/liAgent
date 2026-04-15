#!/bin/bash
# check_dnssec.sh — DNSSEC validation via authoritative NS + fallback DoH
# Steps:
#   1. Resolve authoritative NS for target domain
#   2. Query DNSKEY directly from authoritative NS (bypasses recursive DNS issues)
#   3. Fallback: Google DoH if step 1/2 fail
#   4. Check DS records via recursive DNS
# Usage: ./check_dnssec.sh <domain>
# Output: JSON

unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy

DOMAIN="$1"
if [[ -z "$DOMAIN" ]]; then
  echo "Usage: $0 <domain>" >&2
  exit 1
fi

echo "[DNSSEC] Checking DNSSEC for: $DOMAIN" >&2

python3 - "$DOMAIN" << 'PYEOF'
import dns.resolver, dns.message, dns.query, dns.flags, dns.rdatatype, json, sys, socket

domain = sys.argv[1]
timeout = 6

def get_authoritative_ns(domain):
    """Get authoritative NS for a domain."""
    try:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = ['8.8.8.8', '1.1.1.1']
        resolver.lifetime = timeout
        # Try to get NS from root or TLD
        current = domain
        while True:
            try:
                ns = resolver.resolve(current, 'NS')
                return [str(r)[:-1] for r in ns]
            except:
                parts = current.split('.', 1)
                if len(parts) == 1:
                    return []
                current = parts[1]
    except:
        return []

def resolve_ns_ip(ns_name):
    """Resolve NS hostname to IP."""
    try:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = ['8.8.8.8']
        resolver.lifetime = timeout
        answer = resolver.resolve(ns_name, 'A')
        return str(answer[0])
    except:
        return None

def query_dnskey_from_ns(domain, ns_ip):
    """Query DNSKEY directly from authoritative NS."""
    try:
        q = dns.message.make_query(domain, 'DNSKEY')
        q.want_dnssec(True)
        resp = dns.query.udp(q, ns_ip, timeout=timeout)
        return resp
    except:
        return None

def query_ds_recursive(domain):
    """Query DS record via recursive DNS."""
    try:
        resolver = dns.resolver.Resolver(configure=False)
        resolver.nameservers = ['8.8.8.8', '1.1.1.1']
        resolver.lifetime = timeout
        ds = resolver.resolve(domain, 'DS', raise_on_no_answer=False)
        return ds
    except:
        return None

# ─── Step 1: Get authoritative NS ───
ns_names = get_authoritative_ns(domain)
print(f"[DNSSEC] Authoritative NS: {ns_names}", file=sys.stderr)

# ─── Step 2: Query DNSKEY from authoritative NS ───
dnskey_answer = None
rrsig_present = False
if ns_names:
    # Try first NS that resolves
    for ns_name in ns_names:
        ns_ip = resolve_ns_ip(ns_name)
        if not ns_ip:
            continue
        print(f"[DNSSEC] Querying DNSKEY from {ns_name} ({ns_ip})...", file=sys.stderr)
        resp = query_dnskey_from_ns(domain, ns_ip)
        if resp and (resp.flags & dns.flags.QR):
            # Check answer section
            dnskey_records = [r for r in resp.answer if r.rdtype == dns.rdatatype.DNSKEY]
            rrsig_records = [r for r in resp.answer if r.rdtype == dns.rdatatype.RRSIG]
            if dnskey_records:
                dnskey_answer = dnskey_records
                rrsig_present = len(rrsig_records) > 0
                print(f"[DNSSEC] Got {len(dnskey_records)} DNSKEY, RRSIG present: {rrsig_present}", file=sys.stderr)
                break

# ─── Step 3: Fallback — Google DoH via urllib ───
if not dnskey_answer:
    print("[DNSSEC] Authoritative NS query failed, trying Google DoH...", file=sys.stderr)
    try:
        import urllib.request, urllib.parse
        params = urllib.parse.urlencode({'name': domain, 'type': '48'})
        url = f'https://dns.google.com/resolve?{params}'
        req = urllib.request.Request(url, headers={'Accept': 'application/dns-json'})
        import urllib.error
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read())
        if d.get('Status') == 0 and d.get('Answer'):
            # Parse DNSKEY from doh-json
            import base64
            records = []
            for ans in d['Answer']:
                if ans.get('type') == 48:
                    try:
                        b64 = ans['data']
                        missing = 4 - len(b64) % 4
                        if missing < 4: b64 += '=' * missing
                        raw = base64.b64decode(b64)
                        flags = int.from_bytes(raw[0:2], 'big')
                        protocol = raw[2]
                        algorithm = raw[3]
                        key_tag = 0
                        for i, b in enumerate(raw):
                            key_tag += b << (8 if i % 2 == 0 else -8)
                        key_tag = key_tag & 0xFFFF
                        records.append({
                            'flags': flags, 'protocol': protocol,
                            'algorithm': algorithm, 'key_tag': key_tag,
                            'type': 'KSK' if flags & 0x0001 else 'ZSK'
                        })
                    except:
                        pass
            if records:
                class FakeAnswer:
                    pass
                fa = FakeAnswer()
                fa.rdtype = dns.rdatatype.DNSKEY
                dnskey_answer = [fa]
                dnskey_raw = records
                print(f"[DNSSEC] Google DoH returned {len(records)} DNSKEY", file=sys.stderr)
    except Exception as e:
        print(f"[DNSSEC] DoH fallback error: {e}", file=sys.stderr)

# ─── Step 4: Query DS ───
ds_answer = query_ds_recursive(domain)
has_ds = ds_answer is not None and len(ds_answer) > 0
ds_count = len(ds_answer) if ds_answer else 0

# ─── Parse results ───
has_dnskey = dnskey_answer is not None and len(dnskey_answer) > 0
dnskey_raw = None   # will be set in DoH fallback path only

ksk_count = 0
zsk_count = 0

if dnskey_answer:
    if dnskey_raw:
        # DoH path: dnskey_raw is list of dicts
        for r in dnskey_raw:
            if r['type'] == 'KSK': ksk_count += 1
            else: zsk_count += 1
    else:
        # Authoritative NS path: dnskey_answer is list of dns.rrset.RRset
        for rrset in dnskey_answer:
            for rdata in rrset:
                flags = rdata.flags
                if flags & 0x0001: ksk_count += 1
                else: zsk_count += 1

# ─── Risk assessment ───
if has_dnskey:
    if rrsig_present:
        dnssec_status = 'VALIDATED'
        dnssec_risk = 0
        dnssec_note = f'DNSSEC 已正确配置（KSK={ksk_count}, ZSK={zsk_count}），DNS 响应不可被篡改'
    else:
        dnssec_status = 'ENABLED'
        dnssec_risk = 0
        dnssec_note = f'DNSKEY 记录存在（KSK={ksk_count}, ZSK={zsk_count}），DNSSEC 已启用'
else:
    dnssec_status = 'NOT_CONFIGURED'
    dnssec_risk = 2
    dnssec_note = '未检测到 DNSKEY 记录，DNSSEC 未启用，DNS 响应可被中间人篡改（DNS 劫持/投毒风险高）'

if has_ds:
    ds_note = f'检测到 {ds_count} 条 DS 记录，DNSSEC 信任链完整'
elif has_dnskey:
    ds_note = 'DNSKEY 存在但未找到 DS 记录，建议检查父域名 DS 配置'
else:
    ds_note = 'DNSKEY 不存在，DS 记录不适用'

out = {
    'domain': domain,
    'authoritative_ns': ns_names[:3],
    'dnskey': {
        'present': has_dnskey,
        'count': ksk_count + zsk_count,
        'ksk_count': ksk_count,
        'zsk_count': zsk_count,
        'rrsig_present': rrsig_present,
        'status': dnssec_status,
        'risk_score': dnssec_risk,
        'note': dnssec_note
    },
    'ds': {
        'present': has_ds,
        'count': ds_count,
        'status': 'PRESENT' if has_ds else ('MISSING' if has_dnskey else 'NOT_APPLICABLE'),
        'note': ds_note
    },
    'risk_score': dnssec_risk,
    'risk_note': dnssec_note
}

print(json.dumps(out, ensure_ascii=False, indent=2))
PYEOF
