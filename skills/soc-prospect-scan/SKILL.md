---
name: soc-prospect-scan
description: >
  Unified OSINT security scanning pipeline for B2B SOCaaS lead generation.
  Performs passive reconnaissance on a target domain: email security (DMARC/SPF/DKIM),
  web security (SSL/HSTS/CSP headers), and port exposure (Censys).
  Generates a professional 《企业外部安全风险观测简报》 in Chinese/English.
  Trigger phrases: "SOC scan", "prospect scan", "安全观测", "企业安全体检",
  "外部风险扫描", "全面体检", "渗透测试", "漏洞扫描", combined with a domain name.
---

# SOC Prospecting Pipeline — Standard Edition

八大扫描维度：**邮件安全** + **Web安全** + **端口暴露** + **域名抢注** + **CVE情报** + **云存储桶枚举** + **DNSSEC验证**  + **全IP DNSBL**，满分 46 分。

## 🗂️ Scan Modules

| 模块 | 脚本 | 依赖 | 必填 |
|------|------|------|------|
| 邮件安全 | `scripts/check_email_security.sh` | dig | ✅ |
| Web安全 | `scripts/check_https_security.sh` | curl, openssl | ✅ |
| 端口暴露 | `scripts/scan_ports.sh` | curl, Censys API key | ✅ |
| 域名抢注 | `scripts/check_typosquatting.sh` | dig | ✅ |
| CVE情报 | `scripts/check_cve.sh` | curl（查询NVD数据库） | ✅ |
| 云存储桶枚举 | `scripts/check_cloud_storage.sh` | curl（无需API Key） | ✅ |
| MTA-STS 检测 | `scripts/check_mta_sts.sh` | curl | ✅ |
| DNSSEC 验证 | `scripts/check_dnssec.sh` | Python dnspython + dig + DoH fallback | ✅ |
| 全IP DNSBL | `scripts/check_all_ip_dnsbl.sh` | dig（无需API Key） | ✅ |
| 云服务商/CDN识别 | `scripts/check_cloud_ident.sh` | ipinfo.io（免费50k/月）+ HTTP Header指纹 | ✅ |

> ⚠️ 凭证泄露（HIBP）、供应链技术栈检测已暂时移除，专注八大核心维度。

---

## Workflow

### Step 1 — Extract Domain

```
https://alipay.com/ → alipay.com
www.example.com     → example.com
```

### Step 2 — Run Full Scan

```bash
# 1. 邮件安全
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_email_security.sh <domain>
其中，MTA-STS 检测（邮件传输层 TLS 强制策略，无需API Key）
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_mta_sts.sh <domain>

# 2. Web安全
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_https_security.sh <domain>

# 3. 端口暴露（Censys，需显式传入 API Key）
CENSYS_API_KEY="censys_JD8aB75F_8TnsMcRBnryt6o7aV8wdjBDw" \
  bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/scan_ports.sh <domain>

# 4. 域名抢注检测
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_typosquatting.sh <domain>

# 5. CVE情报（NVD数据库，无需API Key）
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_cve.sh <domain>

# 6. 云存储桶枚举（OSS / S3 / Azure Blob / GCS，无需API Key）
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_cloud_storage.sh <domain>

# 7. MTA-STS 检测（邮件传输层 TLS 强制策略，无需API Key）
bash ~/.openclaw/workspace/skills/dmarc-check/scripts/check_mta_sts.sh <domain>

# 8. 全IP DNSBL（对所有公网IP查 Spamhaus/SpamCop/SORBS/Barracuda）
# 从 scan_ports.sh 输出中提取所有IP，然后：
echo "$port_json" | python3 -c "import sys,json; [print(p['ip']) for p in json.load(sys.stdin).get('all_ports_found',[])]" | \
  sort -u | bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_all_ip_dnsbl.sh

# 9. 云服务商/CDN识别（ipinfo.io 免费50k/月 + HTTP Header指纹，无需API Key）
bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/check_cloud_ident.sh <domain>
```

### Step 3 — Risk Scoring Matrix（满分 46 分）

#### 邮件安全（满分 11 分）

| 配置 | 得分 | 说明 |
|------|------|------|
| 无 DMARC | +3 | 极度危险，域名可被任意冒用 |
| DMARC p=none | +2 | 仅监控，无保护 |
| DMARC p=quarantine | +1 | 软防护 |
| DMARC p=reject | +0 | 完全保护 |
| 无 SPF | +2 | 任意服务器可冒名发信 |
| SPF ~all（软失败） | +1 | 部分伪造邮件可能绕过 |
| SPF -all（硬失败） | +0 | 严格 |
| 无 DKIM | +1 | 邮件无法验证完整性 |
| MX服务器出现在 DNSBL 黑名单 | +3 | 邮件服务器已被 Spamhaus/SpamCop 等列入黑名单 |
| 未配置 MTA-STS | +2 | 邮件传输阶段可被 STARTTLS 降级攻击 |

**评分逻辑：各子项得分之和（DMARC/SPF 为互斥组取最高项），上限 11 分。新增 MTA-STS 检测依赖 check_mta_sts.sh。**

#### Web 安全（满分 12 分）

| 问题 | 得分 | 说明 |
|------|------|------|
| SSL 已过期 | +3 | 浏览器报警，业务中断风险 |
| SSL 快过期（<30天） | +2 | 需尽快续期 |
| HTTP → HTTPS 未重定向 | +2 | HTTP 站可被降级攻击 |
| TLS 1.0 或 1.1 仍启用 | +3 | 已废弃，存在 POODLE/BEAST 攻击风险 |
| 证书 CN/SAN 与域名不匹配 | +2 | 配置异常，可能存在中间人风险 |
| 无 HSTS | +2 | 易受降级攻击 |
| 无 CSP（内容安全策略） | +1 | XSS 防御缺失 |
| 无 X-Frame-Options | +1 | 点击劫持风险 |
| 无 X-Content-Type-Options | +1 | MIME 嗅探风险 |

**评分逻辑：各子项得分之和，上限 12 分。依赖 check_https_security.sh（2026-04-14 更新：新增 HTTP→HTTPS 重定向检测、TLS 1.0/1.1 版本检测、CN/SAN 匹配检测）。**

#### 端口暴露（满分 9 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| 3389（RDP）暴露 | +3 | 勒索软件最爱入口 |
| 445（SMB）暴露 | +3 | 内网横移跳板 |
| 22（SSH）直接对公网 | +2 | 暴力破解目标 |
| 3306/5432/27017/1433 等数据库端口 | +2 | 数据泄露直接入口 |
| 8080/8443/8880 等备选Web端口 | +1 | 非必要暴露面 |
| 无 Censys API（仅 crt.sh fallback） | 0 | 只能看到有SSL证书的端口，数据有限 |

**评分逻辑：各子项得分之和，上限 9 分。**

#### 域名抢注检测（满分 3 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| 发现 >5 个已注册域名变体 | +3 | 钓鱼/抢注风险高 |
| 发现 1-5 个已注册域名变体 | +1 | 存在一定风险 |
| 无变体被注册 | +0 | 基线安全 |

**评分逻辑：有即扣分，上限 3 分。依赖 check_typosquatting.sh（生成遗漏/拼错/键盘邻近/TLD变换等变体，查询 A 记录判断是否已注册）。**

#### CVE情报（满分 3 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| CVE 在 CISA KEV 目录中 | +3 | 已被 CISA 列为已知主动利用漏洞，优先级极高！ |
| 发现 1-10 个已知漏洞 | +1 | 存在已知漏洞，建议关注修复进度 |
| 未发现已知漏洞 | +0 | 未在 NVD/CISA KEV 中发现相关漏洞 |

**评分逻辑：KEV 命中为最高优先，其余按漏洞数量计分，上限 3 分。依赖 check_cve.sh（调用 NVD CVE API 并与 CISA KEV 目录交叉验证，KEV 缓存 24 小时更新，无需 API Key）。**

> ⚠️ **WAF/Bot 盾场景**：当 `waf_detected: true` 时，表明站点部署了 WAF 或 Anti-bot 机制（短body 403 / TLS重协商 / nginx空壳403），Web指纹获取受限，CVE扫描结果可能不完整。请在 `risk_note` 中注明"CVE结果可能不完整（站点存在WAF拦截）"，但**不提高**风险评分——WAF 是正向安全措施。


#### 云存储桶枚举（满分 3 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| 发现公开可访问的 OSS/S3 bucket | +3 | 数据可直接被任何人访问，高度敏感 |
| 发现云存储 bucket（私有） | +1 | bucket 存在，需确认权限配置是否合理 |
| 未发现云存储 bucket | +0 | 未检测到外向暴露 |

**评分逻辑：按最高风险级别计分，上限 3 分。依赖 check_cloud_storage.sh（探测 AWS S3、阿里云 OSS、Azure Blob、Google GCS，基于 HTTP 响应码判断访问级别）。**

#### DNSSEC 验证（满分 2 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| 未配置 DNSSEC（无 DNSKEY 记录） | +2 | DNS 响应可被中间人篡改（DNS 劫持/投毒），风险极高 |
| DNSKEY 存在但无 RRSIG 或 DS | +1 | DNSSEC 部分配置，信任链不完整 |
| DNSSEC 完整配置（DNSKEY + RRSIG + DS） | +0 | DNS 响应不可被篡改 |

**评分逻辑：按检测结果计分，上限 2 分。依赖 check_dnssec.sh（查询权威 NS 的 DNSKEY + DS 记录，支持 Google DoH Fallback）。**

#### 全IP DNSBL（满分 3 分）

| 发现 | 得分 | 说明 |
|------|------|------|
| ≥2 个公网 IP 在 DNSBL 中被标记 | +3 | IP 声誉严重不良，可能有垃圾邮件/恶意行为历史 |
| 1 个公网 IP 在 DNSBL 中被标记 | +1 | 该 IP 有负面历史，建议调查 |
| 所有公网 IP 均未被标记 | +0 | IP 声誉良好 |

**评分逻辑：按检测结果计分，上限 3 分。依赖 check_all_ip_dnsbl.sh（对 Censys 发现的所有公网 IP 查询 Spamhaus/SpamCop/SORBS/Barracuda/Dead Beef）。注意：仅MX服务器DNSBL已含于邮件安全维度，此处为全IP范围。**

#### 总分 → 风险等级

| 总分 | 风险等级 | 跟进建议 |
|------|---------|---------|
| 0–5 | 🟢 低风险 | 安全基线良好，可作为长期关系维护 |
| 6–14 | 🟡 中风险 | 存在明显改进空间，适合切入话题 |
| 15–32 | 🔴 高风险 | 安全隐患严重，优先联系 |
| 33–46 | 🚨 极高风险 | 几乎裸奔，立即联系，紧急提案 |

---

### Step 4 — Generate Report

将三个模块的 JSON 结果汇总，发送给 LLM：

```
请根据以下检测结果，生成一份专业的《企业外部安全风险观测简报》：

=== 目标 ===
域名：<domain>
检测时间：YYYY-MM-DD
总分：X/46（八大维度：邮件安全 + Web安全 + 端口暴露 + 域名抢注 + CVE情报 + 云存储桶 + DNSSEC + 全IP DNSBL）

=== 邮件安全（X/11） ===
<DMARC/SPF/DKIM JSON结果 + DNSBL黑名单检测结果 + MTA-STS检测结果>

=== Web安全（X/12） ===
<SSL/TLS版本/安全头/HTTP重定向/证书CN-SAN匹配 JSON结果>

=== 端口暴露（X/9） ===
<Censys端口扫描JSON结果>

=== 域名抢注检测（X/3） ===
<Typo-squatting域名变体检测结果>

=== CVE情报（X/3） ===
<NVD CVE数据库 + CISA KEV交叉验证结果>
（注意：若 waf_detected: true，表示站点存在 WAF/Bot盾，CVE 结果可能不完整，请在报告中注明）

=== 云存储桶枚举（X/3） ===
<OSS/S3/Azure/GCS云存储检测结果>

=== DNSSEC验证（X/2） ===
<DNSSEC DNSKEY/DS/RRSIG检测结果>

=== 全IP DNSBL（X/3） ===
<所有公网IP的DNSBL黑名单检测结果>

要求：
1. 用中文撰写，面向企业负责人（非技术人员）
2. 分四部分：
   - 执行摘要（一段话，让非技术负责人也能理解）
   - 风险详情（邮件/Web/端口/域名抢注/CVE/云存储/DNSSEC/DNSBL，分高/中/低三级）
   - 修复建议（每项1-2条可操作的步骤）
   - 风险雷达图（用文字描述各维度得分对比）
3. 结尾加一句CTA，引导对方联系SOC服务
4. 控制在600字以内
```

### Step 5 — 生成英文版报告

```
请将上述简报翻译为英文，保持相同格式（执行摘要/风险详情/修复建议/风险雷达图）。
```

### Step 6 — 生成个性化开发信

```
请基于以下《企业外部安全风险观测简报》，生成一条个性化的英文开发信：

<简报内容>

要求：
- 语气友善专业，不像模板化群发
- 第一句点名对方具体风险（不用"贵司"，用公司名）
- 提到我们提供"免费初步修复建议"
- 结尾问一个开放式问题，引发对话
- 英文，控制在200字以内
- 落款：Cyberbulwark SOCaaS Team
```

---

## API Keys 配置

### Censys（端口暴露扫描，必填）

> ⚠️ **重要**：OpenClaw exec 环境不加载 `~/.bashrc`，**必须显式内联设置** API key。
> 格式：`CENSYS_API_KEY="xxx" bash scripts/scan_ports.sh <domain>`

```bash
# ✅ 正确：在同一行命令内设置环境变量
CENSYS_API_KEY="censys_JD8aB75F_8TnsMcRBnryt6o7aV8wdjBDw" \
  bash ~/.openclaw/workspace/skills/soc-prospect-scan/scripts/scan_ports.sh <domain>

# ❌ 错误：分开执行（export 在子 shell 中无效）
export CENSYS_API_KEY="censys_JD8aB75F_8..."
bash scripts/scan_ports.sh <domain>
```

> 📌 Censys v3 API 端点：`https://api.platform.censys.io/v3/global/asset/host/<IP>`
> 认证方式：Bearer Token（`Authorization: Bearer <key>`）
> 当前 Key（2026-04-08）：censys_JD8aB75F_8TnsMcRBnryt6o7aV8wdjBDw ✅ 已认证可用

### SMTP（邮件发送，可选）

如需自动发送报告邮件，配置 SMTP：
```bash
export SMTP_HOST=smtp.example.com
export SMTP_PORT=587
export SMTP_USER=your@email.com
export SMTP_PASS=your_password
```

---

## ⚠️ 合规红线

1. **只做被动 OSINT** — 不主动发包、不扫描漏洞、不暴力破解
2. **Censys / crt.sh — 完全合法**，只是查询公开数据
3. **不存储 PII** — 只记录公司层面的风险，不存个人数据
4. **报告语言** — 中文/英文，根据目标市场选择

---

## 适用场景

| 场景 | 扫描维度 | 语言 |
|------|---------|------|
| 国内企业 | 邮件 + Web + 端口 | 中文 |
| 跨国/出海企业 | 全部 | 英文 |
| 越南市场 | 全部 | 越南语 |
