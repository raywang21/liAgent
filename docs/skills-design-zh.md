# liAgent Skills 系统设计文档

## 1. 概述

**项目**: liAgent — 轻量级 AI Agent，支持长期记忆

**目标**: 将现有的 `skills/` 目录接入 Agent 工具系统，使 LLM 能够根据自然语言自动调用 Skills。

**位置**: `/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/`

**参考标准**: 采用 Anthropic（2025年12月）发布的开放 [Agent Skills (SKILL.md)](https://agentskills.io/) 标准，兼容 Claude Code、Codex CLI、OpenClaw 等工具使用的 Skill 生态。

---

## 2. 背景

### 2.1 现有架构

Agent（`main.py`）是一个单文件 Python 应用：

- **LLM 后端**: Ollama（OpenAI 兼容 API）
- **工具系统**: `TOOLS` 数组（OpenAI function-calling schema）+ `TOOL_MAP` 字典执行
- **记忆**: 短期（内存上下文）+ 长期（基于 `sentence-transformers` 向量数据库）
- **命令**: `/quit`、`/compact`、`/clear`

### 2.2 现有 Skill 结构

```
skills/
└── opensearch-skill/
    ├── SKILL.md              # 只有 frontmatter（极简）
    ├── scripts/
    │   └── opensearch_helper.py  # CLI 辅助脚本（基于 curl）
    ├── aggs_top_ips.json
    └── test.json
```

### 2.3 问题

`skills/` 目录存在，但**没有接入 Agent**。LLM 完全不知道这些 Skills 的存在，因为它们没有注册到 `TOOLS` 数组里。

---

## 3. 设计

### 3.1 设计原则

**「不造轮子，复用现有机制。」**

Agent 已有成熟的工具调用系统（`TOOLS` + `TOOL_MAP` 的 function calling）。我们在此基础上扩展 Skill 支持：

1. **动态发现** — 启动时扫描 `skills/` 目录
2. **Skill → Tool** — 只注册 name + description（轻量级）
3. **按需加载详情** — LLM 需要更多细节时，用 `read_file` 获取完整 SKILL.md
4. **Skill 执行** — 通过现有的 `shell_exec` 运行辅助脚本

> ⚠️ **设计变更（v2）**: 之前是把完整 SKILL.md body 嵌入 tool description（有 2000 字符限制）。现在改为**按需加载**——注册时只包含 name + description；LLM 有需要时主动通过 `read_file` 读取完整内容。保持初始上下文轻量。

### 3.1b 按需加载（Lazy Context）

**问题**: 每个 Skill 都把完整 SKILL.md body（约 2000 字符）塞进 tool description，每次调用工具都带着这些内容，即使该 Skill 根本没用上。

**解决方案**: 注册 Tool 时只放 `name` + `description`，同时提供 SKILL.md 的路径，让 LLM 在需要时 `read_file` 读取。

**流程**:
```
TOOL 注册: skill_opensearch
  description = "访问 OpenSearch...（需要完整文档请用 read_file）"
  hint = "skills/opensearch-skill/SKILL.md"  ← 内嵌在 description 中

LLM 决定使用 opensearch skill
  → 调用 read_file("skills/opensearch-skill/SKILL.md")
  → 获得完整 SKILL.md 内容
  → 继续执行详细操作
```

**Tool description 模板**:
```python
brief = frontmatter.get('description', '')
tool_description = f"""
{brief}

如需完整使用说明（包括命令示例、参数说明等），请调用 read_file 工具读取：
{{"file_path": "skills/{entry}/SKILL.md"}}
"""
```

**核心优势**:
- 初始上下文极轻（每个 Skill 只有 name + description）
- LLM 自己决定什么时候需要更多细节（不会过度获取）
- 按需获取完整 SKILL.md 内容（无 2000 字限制）
- 无需新增工具类型——`read_file` 已有
- 向后兼容——现有 `read_file` 工具不变

### 3.2 架构图

```
用户输入
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  LLM (tool_choice="auto", tools=TOOLS)              │
│  TOOLS 包含 skill 衍生的 tools:                       │
│  - skill_opensearch                                  │
│    description: "Access and manage OpenSearch..."     │
│    args: { subcommand, index?, query? }              │
│    read_file hint: skills/opensearch-skill/SKILL.md  │
└─────────────────────────────────────────────────────┘
    │ LLM 决定调用 skill_opensearch
    ▼
┌─────────────────────────────────────────────────────┐
│  TOOL_MAP["skill_opensearch"](args)                  │
└─────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  skill_invoke("opensearch-skill", args)             │
│  → 扫描 scripts/ 找到可执行文件                       │
│  → 运行: python scripts/opensearch_helper.py ...    │
└─────────────────────────────────────────────────────┘
```

### 3.3 新旧设计关键差异

| 方面 | 原设计 | 新设计 |
|------|--------|--------|
| SKILL.md body | 忽略 | 按需加载（LLM 主动读取） |
| Tool 参数 | 单个 `args: string` | 每个 Skill 结构化参数 |
| 脚本发现 | 只取第一个 `.py` 文件 | 所有 `.py`、`.sh` + 有执行位的文件 |
| Frontmatter | 只有 `name` + `description` | 完整 `metadata` 支持 |
| References | 不支持 | 支持 `references/` 目录 |
| 安装信息 | 不声明 | 在 frontmatter 中声明 `install` |

---

## 4. 文件结构

```
/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/
├── main.py
├── skills/
│   ├── calc/
│   │   ├── SKILL.md
│   │   └── scripts/
│   │       └── calc.py
│   └── opensearch-skill/
│       ├── SKILL.md                 # 标准 SKILL.md（见 5.1 节）
│       ├── scripts/
│       │   └── opensearch_helper.py
│       ├── references/              # （可选）参考文档
│       │   ├── configuration.md
│       │   └── advanced-queries.md
│       ├── test.json               # （可选）测试用例
│       └── response.json           # （可选）响应模板
└── docs/
    └── skills-design.md            # 本文档
```

---

## 5. SKILL.md 规范

SKILL.md 遵循 Agent Skills 开放标准，分为**三层**：

### 5.1 第一层 — Frontmatter（机器解析）

YAML frontmatter 声明工具注册的元数据：

```yaml
---
name: opensearch
description: >
  Access and manage OpenSearch/Elasticsearch clusters. Use this skill whenever
  the user wants to query, search, browse, or manage data in OpenSearch or
  Elasticsearch — including listing indices, searching documents, viewing
  mappings, checking cluster health, or performing any data retrieval operations.
homepage: https://github.com/example/opensearch-skill
metadata:
  {
    "openclaw":
      {
        "emoji": "🔍",
        "requires": {
          "bins": ["python3"],
          "env": ["OPENSEARCH_HOST", "OPENSEARCH_USER", "OPENSEARCH_PASS"]
        },
        "os": ["darwin", "linux"],
        "install": [
          {
            "id": "pip",
            "kind": "pip",
            "pkg": "requests",
            "label": "pip install requests"
          }
        ]
      }
  }
---
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `name` | ✅ | Skill 名称（英文，LLM tool name 的一部分） |
| `description` | ✅ | LLM intent trigger — 什么时候应该调用这个 Skill？（支持多行） |
| `homepage` | ❌ | 官方文档链接 |
| `metadata.openclaw.emoji` | ❌ | Skill 图标 |
| `metadata.openclaw.requires.bins` | ❌ | 依赖的二进制程序（如 `["curl", "python3"]`） |
| `metadata.openclaw.requires.env` | ❌ | 依赖的环境变量（如 `["OPENSEARCH_HOST"]`） |
| `metadata.openclaw.os` | ❌ | 支持的操作系统（如 `["darwin", "linux"]`） |
| `metadata.openclaw.install` | ❌ | 安装说明列表（pip / apt / brew / 官方脚本） |

### 5.2 第二层 — H1 + 摘要（LLM 阅读）

frontmatter 之后的首段文字——LLM 用它来快速理解 Skill 的用途：

```markdown
# OpenSearch Skill

Connect to OpenSearch (or Elasticsearch) clusters to query, search, and manage data.
```

### 5.3 第三层 — 正文章节（LLM 自主阅读）

结构化章节，LLM 读取后了解 Skill 的具体用法：

```markdown
## When to Use

✅ **USE this skill when:**
- User asks about OpenSearch/Elasticsearch
- User wants to list, search, or manage indices
- User asks about cluster health or document counts

❌ **DON'T use this skill when:**
- User asks about SQL databases
- Simple file operations (use read_file/write_file instead)

## Commands

### List Indices
```bash
python scripts/opensearch_helper.py --action list-indices
python scripts/opensearch_helper.py --action list-indices --pattern "logs-*"
```

### Search Documents
```bash
python scripts/opensearch_helper.py --action search --index my-index --query '{"match":{"title":"hello"}}'
```

## References

- `references/configuration.md` — Cluster connection setup
- `references/advanced-queries.md` — Complex query examples
```

**标准章节名称:**

| 章节 | 用途 |
|------|------|
| `## When to Use` | 定义什么时候调用这个 Skill（边界） |
| `## When NOT to Use` | 定义什么时候不要调用（防止误触发） |
| `## Commands` | 列出所有支持的操作，包含**完整调用示例**——见 5.3.1 |
| `## Prerequisites` | 使用前必须安装/配置什么 |
| `## References` | 指向 `references/` 子目录的文件 |
| `## Configuration` | 环境变量和配置文件 |
| `## Troubleshooting` | 常见错误及解决方案 |

#### 5.3.1 Commands 章节 — args 格式规范

**关键**: Commands 章节的示例必须展示**完整命令行**，因为 LLM 通过这些示例学习 `args` 的格式。

```
## Commands

### List Indices
python scripts/opensearch_helper.py --action list-indices

### Cluster Health
python scripts/opensearch_helper.py --action cluster-health
```

LLM 会调用: `skill_opensearch(args="--action list-indices")`

`args` 字符串原样传给辅助脚本的 `sys.argv`:

```python
# skill_invoke:
cmd = ["python3", script] + args.split()
# args="--action list-indices"
# cmd = ["python3", "scripts/opensearch_helper.py", "--action", "list-indices"]
# ✅ 正确：argparse 能看到 --action list-indices
```

> ⚠️ **反面典型** — 不要写省略 flag 的示例：
> ```
> python scripts/opensearch_helper.py list-indices    # ❌ 错误
> ```
> LLM 会调用: `args="list-indices"` → argparse 报错 "argument --action is required"

#### 5.3.2 SKILL.md Body 截断规则（已过时）

> ⚠️ 注意：v2 改用按需加载后，本规则不再适用。保留供参考。
>
> 完整 SKILL.md body（最多 2000 字符）原来内嵌在 tool 的 `description` 字段中。
> 所有 **Commands** 示例必须出现在 body 的**前 2000 字符**内，
> 否则会被截断，LLM 无法学习正确的 `args` 格式。

---

## 6. 实现细节

### 6.1 Skill 发现

启动时，`load_skills()` 扫描 `skills/` 目录：

```python
import os, re, yaml

def load_skills():
    """扫描 skills/ 并将每个 skill 注册为 tool"""
    skills_dir = os.path.join(os.path.dirname(__file__), "skills")
    skill_meta = {}

    for entry in os.listdir(skills_dir):
        skill_path = os.path.join(skills_dir, entry)
        if not os.path.isdir(skill_path):
            continue

        skmd = os.path.join(skill_path, "SKILL.md")
        if not os.path.exists(skmd):
            continue

        try:
            frontmatter, body = parse_skill_md(skmd)
            if not frontmatter or not frontmatter.get("name"):
                continue

            skill_meta[entry] = {
                "dir": skill_path,
                "name": frontmatter["name"],
                "description": frontmatter.get("description", ""),
                "homepage": frontmatter.get("homepage", ""),
                "metadata": frontmatter.get("metadata", {}),
                "body": body,  # 完整 body 文本，供按需加载
            }
            print(f"✅ Loaded skill: {frontmatter['name']}")
        except Exception as e:
            print(f"⚠️  Skill {entry} failed to load: {e}")
            continue

    return skill_meta
```

### 6.2 SKILL.md 解析（YAML + Body）

```python
def parse_skill_md(path):
    """解析 SKILL.md：返回 (frontmatter_dict, body_string)"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # 分离 frontmatter 和 body
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content.strip()

    fm_text = parts[1].strip()
    body = parts[2].strip()

    # 解析 YAML frontmatter
    frontmatter = yaml.safe_load(fm_text) or {}

    return frontmatter, body
```

> **注意**: 使用 `PyYAML` 而不是正则来解析 YAML，添加 `PyYAML` 到依赖中。

### 6.3 Tool 注册

每个发现的 Skill 注册为一个 tool，**按需加载版本**（只放 name + description）：

```python
def register_skill_tools(skill_meta, TOOLS, TOOL_MAP):
    """将每个 skill 注册为 tool（按需加载版）"""
    for skill_name, meta in skill_meta.items():
        tool_name = f"skill_{meta['name']}"

        # 按需加载：description 只包含 name + description + read_file 路径提示
        read_file_hint = (
            f"如需完整使用说明（包括命令示例、参数说明等），"
            f"请调用 read_file 工具读取：{{\"file_path\": \"skills/{entry}/SKILL.md\"}}"
        )
        full_description = f"{meta['description']}\n\n{read_file_hint}"

        # 参数定义（保持不变）
        params = {
            "type": "object",
            "properties": {
                "args": {
                    "type": "string",
                    "description": (
                        "Skill arguments as a single string. "
                        "IMPORTANT: include all flags and options — "
                        "Examples: "
                        "'--action list-indices', "
                        "'--action search --index myindex --query \"{\\\"match_all\\\":{}}\"'"
                    )
                }
            },
            "required": ["args"]
        }

        tool_def = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": full_description,
                "parameters": params
            }
        }
        TOOLS.append(tool_def)

        # 闭包安全注册
        TOOL_MAP[tool_name] = lambda args, sn=skill_name: skill_invoke(sn, args)
```

### 6.4 Skill 执行

```python
import subprocess, os, glob

def skill_invoke(skill_name: str, args: str) -> str:
    """执行 skill 的辅助脚本"""
    meta = skill_meta.get(skill_name)
    if not meta:
        return f"Skill {skill_name} not found"

    scripts_dir = os.path.join(meta["dir"], "scripts")
    if not os.path.isdir(scripts_dir):
        return f"Skill {skill_name} has no scripts/ directory"

    # 发现可执行文件：.py、.sh 或有执行位的文件
    executables = []
    for f in os.listdir(scripts_dir):
        fp = os.path.join(scripts_dir, f)
        if os.path.isfile(fp) and (f.endswith(".py") or f.endswith(".sh") or os.access(fp, os.X_OK)):
            executables.append(fp)

    if not executables:
        return f"Skill {skill_name} has no executable scripts"

    script = executables[0]

    # 确定解释器
    if script.endswith(".py"):
        cmd = ["python3", script] + args.split()
    elif script.endswith(".sh"):
        cmd = ["bash", script] + args.split()
    else:
        cmd = [script] + args.split()

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        output = result.stdout if result.returncode == 0 else result.stderr
        return output if output else f"(exit code {result.returncode}, no output)"
    except subprocess.TimeoutExpired:
        return f"Skill {skill_name} timed out after 30s"
    except Exception as e:
        return f"Skill {skill_name} error: {e}"
```

### 6.5 Skill 自读取（v2，按需加载）

v2 中，LLM 在调用 skill tool 之前，自主决定是否需要读取完整 SKILL.md（通过 `read_file` 工具）。无需在 tool description 中内嵌完整 body。

---

## 7. Skills 规范示例

### 7.1 calc

```yaml
---
name: calc
description: >
  Calculate mathematical expressions with support for addition, subtraction,
  multiplication, division, power, modulus, and parentheses. Use when the user
  wants to compute a math result. NOT for symbolic math or calculus.
metadata:
  { "openclaw": { "emoji": "🧮" } }
---

# Calculator Skill

## When to Use
✅ **USE this skill when:**
- User asks to calculate, compute, or evaluate a math expression
- User wants a quick arithmetic result

❌ **DON'T use this skill when:**
- Symbolic math (integrals, derivatives) → decline and explain
- Unit conversions → use a different tool
- Financial calculations with complex interest → explain limitations

## Commands

### Basic Arithmetic
python scripts/calc.py 2+2*3

### Expressions
python scripts/calc.py "(10 + 5) / 3"
python scripts/calc.py "2**10"
```

**调用**: `skill_calc(args="2+2*3")`

> 注意: calc skill 的辅助脚本使用位置参数（不带 flag），
> 所以 `args="2+2*3"` 是正确的（不需要 `--action` 前缀）。

---

### 7.2 opensearch-skill

```yaml
---
name: opensearch
description: >
  Access and manage OpenSearch/Elasticsearch clusters. Use this skill whenever
  the user wants to query, search, browse, or manage data in OpenSearch or
  Elasticsearch — including listing indices, searching documents, viewing
  mappings, checking cluster health, or performing any data retrieval operations.
metadata:
  {
    "openclaw": {
      "emoji": "🔍",
      "requires": {
        "bins": ["python3"],
        "env": ["OPENSEARCH_HOST", "OPENSEARCH_USER", "OPENSEARCH_PASS"]
      }
    }
  }
---

# OpenSearch Skill

## When to Use
✅ **USE this skill when:**
- User asks about OpenSearch/Elasticsearch indices
- User wants to search documents or check cluster health
- User asks about index mappings or document counts

❌ **DON'T use this skill when:**
- SQL database queries → use a SQL tool
- File system operations → use read_file/write_file

## Commands

### List Indices
python scripts/opensearch_helper.py --action list-indices
python scripts/opensearch_helper.py --action list-indices --pattern "logs-*"

### Cluster Health
python scripts/opensearch_helper.py --action cluster-health

### Search
python scripts/opensearch_helper.py --action search --index my-index --query '{"match_all":{}}'

### Count Documents
python scripts/opensearch_helper.py --action count --index my-index

## References
- `references/configuration.md` — Connection setup
```

**调用**: `skill_opensearch(args="--action list-indices")`

> ⚠️ **重要**: `args` 必须包含 `--action` 前缀。LLM 从上面的示例学习格式。

---

## 8. 消息流程

```
用户: "帮我查一下 OpenSearch 有哪些索引"

1. user_input → LLM（TOOLS 包含 skill_opensearch）
   Tool description 只包含 name + description + read_file 提示

2. LLM 匹配到"查索引" → 调用 skill_opensearch(args="--action list-indices")
   （如果 LLM 不确定怎么用，会先调用 read_file 读取完整 SKILL.md）

3. skill_opensearch → skill_invoke("opensearch-skill", "--action list-indices")

4. skill_invoke:
   a. 找到 scripts/opensearch_helper.py
   b. 运行: python3 scripts/opensearch_helper.py --action list-indices
   c. （从环境变量读取 OPENSEARCH_HOST/USER/PASS）

5. 输出返回 LLM

6. LLM 回复用户
```

---

## 9. 安全考虑

1. **参数校验**: Skill 脚本收到的是原始参数——执行前先做清理或校验
2. **超时**: 所有 Skill 执行都有 30 秒超时，防止卡死
3. **不用 shell=True**: 用 `subprocess.run` 加明确的参数列表
4. **Skill 信任**: 只从可信的 `skills/` 目录加载
5. **环境变量**: 敏感凭据应来自环境变量，而不是用户输入
6. **脚本发现**: 只执行 `scripts/` 子目录下的文件；尊重可执行位

---

## 10. 添加新 Skill

添加新 Skill 的步骤：

1. 创建目录: `skills/<skill-name>/`
2. 按三层格式（见第 5 节）创建 `SKILL.md`
3. 添加 `scripts/` 子目录，放入至少一个可执行脚本（`.py` 或 `.sh`）
4. （可选）添加 `references/` 目录放配置模板
5. 重启 Agent — Skill 自动加载并注册

**最小 SKILL.md 示例:**

```yaml
---
name: myskill
description: A brief description of what this skill does and when to use it.
---

# My Skill

Brief description of this skill.

## When to Use
- Use when the user asks about X
- Use when the user wants to do Y

## Commands
python scripts/myscript.py --action do-something
```

---

## 11. 需修改的文件

| 文件 | 修改内容 |
|------|---------|
| `main.py` | 添加 `load_skills()`、`skill_invoke()`、`parse_skill_md()`，修改 `register_skill_tools()` 为按需加载版，更新启动 banner |
| `requirements.txt` | 添加 `PyYAML` 依赖 |
| `skills/calc/scripts/calc.py` | 创建（新 Skill） |
| `skills/opensearch-skill/SKILL.md` | 升级为三层格式 |
| `docs/skills-design.md` | 本文档 |

---

## 12. 验证方式

1. **启动**: `python main.py` 显示已加载的 Skills 及元数据
2. **calc**: `帮我计算 2+2*3` → LLM 调用 `skill_calc` → 返回 `4`
3. **opensearch**: `帮我查一下集群状态` → LLM 调用 `skill_opensearch(args="cluster-health")`
4. **Fallback**: 非 Skill 查询仍走正常 LLM 流程
5. **内置命令**: `/quit`、`/compact`、`/clear` 仍正常
6. **坏 Skill**: 如果 Skill 没有 SKILL.md，静默跳过

---

## 13. 新旧设计对比

| 方面 | 原设计（v0） | 新设计（v1/v2） |
|------|-------------|---------------|
| SKILL.md frontmatter | `name` + `description` | 完整 `metadata.openclaw` |
| SKILL.md body | 忽略 | 按需加载（LLM 主动读取） |
| Tool 参数 | `args: string`（无结构） | `args: string` 包含完整 flags |
| 脚本发现 | 只取第一个 `.py` | 所有 `.py`、`.sh` + 有执行位 |
| YAML 解析 | 正则（脆弱） | `PyYAML`（健壮） |
| 错误处理 | 无 | 每个 Skill try/except，优雅跳过 |
| references/ | 不支持 | 支持 |
| install/依赖 | 不声明 | 在 frontmatter 中声明 |
| When to Use / Not to Use | 未定义 | 在 body 章节中定义 |
| Body 章节标准 | 无 | H1 + When to Use + Commands + References |
| Commands 示例规范 | 未定义 | 必须包含完整 flags，LLM 才能学会正确 `args` 格式 |
