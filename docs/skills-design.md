# liAgent Skills System Design Document

## 1. Overview

**Project**: liAgent — Minimal AI Agent with Long-term Memory

**Goal**: Integrate the existing `skills/` directory into the agent's tool system, enabling the LLM to automatically invoke skills based on natural language input.

**Location**: `/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/`

**Reference**: Adopts the open [Agent Skills (SKILL.md)](https://agentskills.io/) standard originally released by Anthropic (Dec 2025), aligned with the open skill ecosystem used by Claude Code, Codex CLI, and OpenClaw.

---

## 2. Background

### 2.1 Existing Architecture

The agent (`main.py`) is a single-file Python application with:

- **LLM Backend**: Ollama (OpenAI-compatible API)
- **Tool System**: `TOOLS` array (OpenAI function-calling schema) + `TOOL_MAP` dict for execution
- **Memory**: Short-term (in-memory context) + Long-term (vector-based via `sentence-transformers`)
- **Commands**: `/quit`, `/compact`, `/clear`

### 2.2 Existing Skill Structure (Original)

```
skills/
└── opensearch-skill/
    ├── SKILL.md              # Frontmatter only (minimal)
    ├── scripts/
    │   └── opensearch_helper.py  # CLI helper (curl-based)
    ├── aggs_top_ips.json
    └── test.json
```

### 2.3 Problem

The `skills/` directory exists but is **not wired** into the agent. The LLM has no knowledge of these skills because they are not registered in the `TOOLS` array.

---

## 3. Design

### 3.1 Design Principle

**"Don't invent new mechanisms — reuse existing ones."**

The agent already has a proven tool invocation system (function calling via `TOOLS` + `TOOL_MAP`). We extend this system to support skills by:

1. **Dynamic discovery** — Scan `skills/` at startup
2. **Convert skill → tool** — Register each skill as a tool with name + description only (lightweight)
3. **On-demand detail loading** — If LLM needs more details, it uses `read_file` to fetch the full SKILL.md
4. **Skill execution** — Run the skill's helper script via existing `shell_exec`

> ⚠️ **Design change (v2)**: Previously SKILL.md full body was embedded in tool description (2000 char limit). Now we adopt **on-demand loading** — initial registration only includes name + description; LLM proactively reads full content via `read_file` when needed. This keeps the initial context small.

### 3.1b On-Demand Loading (Lazy Context)

**Problem**: Embedding full SKILL.md body (up to 2000 chars) per skill bloats every tool call context, even when the skill isn't needed.

**Solution**: Register tools with only `name` + `description`, and provide the SKILL.md path so the LLM can `read_file` it on demand.

**Flow**:
```
TOOL_REGISTRATION: skill_opensearch
  description = "Access OpenSearch... (call read_file for full docs)"
  hint = "skills/opensearch-skill/SKILL.md"  ← embedded in description

LLM decides to use opensearch skill
  → calls read_file("skills/opensearch-skill/SKILL.md")
  → gets full SKILL.md content
  → continues with detailed knowledge
```

**Tool description template**:
```python
brief = frontmatter.get('description', '')
tool_description = f"""
{brief}

如需完整使用说明（包括命令示例、参数说明等），请调用 read_file 工具读取：
{{"file_path": "skills/{entry}/SKILL.md"}}
"""
```

**Key advantages**:
- Initial context lightweight (only name + description per skill)
- LLM decides when it needs more detail (no over-fetching)
- Full SKILL.md content available when needed (up to完整文档，无2000字限制)
- No new tool types needed — `read_file` already exists
- Backward compatible — existing `read_file` tool unchanged

### 3.2 Architecture

```
User Input
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  LLM (tool_choice="auto", tools=TOOLS)              │
│  TOOLS includes skill-derived tools:                 │
│  - skill_opensearch                                  │
│    description: "Access and manage OpenSearch..."     │
│    args: { subcommand, index?, query? }              │
│    body: (full SKILL.md content for LLM self-read)  │
└─────────────────────────────────────────────────────┘
    │ LLM decides to call skill_opensearch
    ▼
┌─────────────────────────────────────────────────────┐
│  TOOL_MAP["skill_opensearch"](args)                  │
└─────────────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────────────┐
│  skill_invoke("opensearch-skill", args)              │
│  → scan scripts/ for executable                      │
│  → run: python scripts/opensearch_helper.py ...      │
└─────────────────────────────────────────────────────┘
```

### 3.3 Key Design Differences from Original

| Aspect | Original Design | Updated Design |
|--------|----------------|----------------|
| SKILL.md body | Ignored | Provided to LLM as call context |
| Tool parameters | Single `args: string` | Structured parameters per skill |
| Script discovery | First `.py` file only | All executables in `scripts/` |
| Frontmatter | `name` + `description` only | Full `metadata` support |
| References | None | `references/` directory |
| Install info | None | `install` instructions in frontmatter |

---

## 4. File Structure

```
/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/
├── main.py
├── skills/
│   ├── calc/
│   │   ├── SKILL.md
│   │   └── scripts/
│   │       └── calc.py
│   └── opensearch-skill/
│       ├── SKILL.md                 # 标准 SKILL.md（见 5.1）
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

## 5. SKILL.md Specification

SKILL.md follows the Agent Skills open standard. It has **three layers**:

### 5.1 Layer 1 — Frontmatter (Machine Parsed)

YAML frontmatter declares metadata for tool registration:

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

| Field | Required | Description |
|-------|----------|-------------|
| `name` | ✅ | Skill 名称（英文，LLM tool name 的一部分） |
| `description` | ✅ | LLM intent trigger — when should this skill be called? (supports multi-line) |
| `homepage` | ❌ | 官方文档链接 |
| `metadata.openclaw.emoji` | ❌ | Skill 图标 |
| `metadata.openclaw.requires.bins` | ❌ | 依赖的二进制程序（如 `["curl", "python3"]`） |
| `metadata.openclaw.requires.env` | ❌ | 依赖的环境变量（如 `["OPENSEARCH_HOST"]`） |
| `metadata.openclaw.os` | ❌ | 支持的操作系统（如 `["darwin", "linux"]`） |
| `metadata.openclaw.install` | ❌ | 安装说明列表（pip / apt / brew / 官方脚本） |

### 5.2 Layer 2 — H1 + Summary (LLM Reads)

First paragraph after frontmatter — LLM uses this to understand the skill at a high level:

```markdown
# OpenSearch Skill

Connect to OpenSearch (or Elasticsearch) clusters to query, search, and manage data.
```

### 5.3 Layer 3 — Body Sections (LLM Self-Read)

Structured sections that LLM reads to understand how to use the skill:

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

**Standard section names:**

| Section | Purpose |
|---------|---------|
| `## When to Use` | Define when to invoke this skill (intent boundary) |
| `## When NOT to Use` | Define when NOT to invoke (prevent misfire) |
| `## Commands` | List all supported operations with **complete invocation examples** — see 5.3.1 |
| `## Prerequisites` | What must be installed/configured before use |
| `## References` | Point to `references/` subdirectory files |
| `## Configuration` | Environment variables and config files |
| `## Troubleshooting` | Common errors and solutions |

#### 5.3.1 Commands Section — args Format Convention

**Critical**: The `Commands` section examples must show **complete command lines** because the LLM learns the `args` format from these examples.

```
## Commands

### List Indices
python scripts/opensearch_helper.py --action list-indices

### Cluster Health
python scripts/opensearch_helper.py --action cluster-health
```

The LLM will call: `skill_opensearch(args="--action list-indices")`

The `args` string is passed **as-is** to the helper script's `sys.argv`:

```python
# skill_invoke:
cmd = ["python3", script] + args.split()
# args="--action list-indices"
# cmd = ["python3", "scripts/opensearch_helper.py", "--action", "list-indices"]
# ✅ Correct: argparse sees --action list-indices
```

> ⚠️ **Anti-pattern** — do NOT write examples that omit the flag:
> ```
> python scripts/opensearch_helper.py list-indices    # ❌ WRONG
> ```
> LLM will call: `args="list-indices"` → argparse fails with "argument --action is required"

#### 5.3.2 SKILL.md Body Truncation Rule

The full SKILL.md body (up to 2000 characters) is embedded in the tool's `description` field.
All **Commands** examples must appear within the **first 2000 characters** of the body,
otherwise they may be truncated and the LLM cannot learn the correct `args` format.

Keep the body concise and put the most important command examples near the top.

---

## 6. Implementation Details

### 6.1 Skill Discovery

At startup, `load_skills()` scans the `skills/` directory:

```python
import os, re, yaml

def load_skills():
    """Scan skills/ and register each skill as a tool"""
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
                "body": body,  # Full body text for LLM context
            }
            print(f"✅ Loaded skill: {frontmatter['name']}")
        except Exception as e:
            print(f"⚠️  Skill {entry} failed to load: {e}")
            continue

    return skill_meta
```

### 6.2 SKILL.md Parsing (YAML + Body)

```python
def parse_skill_md(path):
    """Parse SKILL.md: return (frontmatter_dict, body_string)"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # Split frontmatter from body
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content.strip()

    fm_text = parts[1].strip()
    body = parts[2].strip()

    # Parse YAML frontmatter
    frontmatter = yaml.safe_load(fm_text) or {}

    return frontmatter, body
```

> **Note**: Uses `PyYAML` instead of regex for robust YAML parsing. Add `PyYAML` to dependencies.

### 6.3 Tool Registration

Each discovered skill is registered as a tool with **structured parameters** derived from the SKILL.md body:

```python
def register_skill_tools(skill_meta, TOOLS, TOOL_MAP):
    """Register each skill as a tool in TOOLS + TOOL_MAP"""
    for skill_name, meta in skill_meta.items():
        tool_name = f"skill_{meta['name']}"

        # Build structured parameters from skill body (simplified heuristic)
        params = build_skill_params(meta)

        # Build full description including body text for LLM context
        full_description = f"{meta['description']}\n\n{meta['body'][:2000]}"

        tool_def = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": full_description,
                "parameters": params
            }
        }
        TOOLS.append(tool_def)

        # Closure-safe registration with default sn=skill_name
        TOOL_MAP[tool_name] = lambda args, sn=skill_name: skill_invoke(sn, args)
```

**Parameter building heuristic** (simplified):

```python
def build_skill_params(meta):
    """Infer JSON Schema from SKILL.md body text.
    In v1, default to a flexible 'args' string.
    In v2, could parse structured param docs from body.
    """
    # v1: simple single-arg approach
    return {
        "type": "object",
        "properties": {
            "args": {
                "type": "string",
                "description": (
                    "Skill arguments as a single string. "
                    "IMPORTANT: include all flags and options — "
                    "pass the exact arguments the helper script expects. "
                    "Examples: "
                    "'--action list-indices', "
                    "'--action search --index myindex --query \"{\\\"match_all\\\":{}}\"'"
                )
            }
        },
        "required": ["args"]
    }
```

> **Why args includes full flags?**
> SKILL.md body examples show commands like `python scripts/opensearch_helper.py --action list-indices`.
> The LLM must pass `--action list-indices` as a whole string (not just `list-indices`),
> because the helper script uses `argparse` which expects flags like `--action`.
> See Section 6.3.1 for details.

### 6.4 Skill Invocation

```python
import subprocess, os, glob

def skill_invoke(skill_name: str, args: str) -> str:
    """Execute a skill's helper script"""
    meta = skill_meta.get(skill_name)
    if not meta:
        return f"Skill {skill_name} not found"

    scripts_dir = os.path.join(meta["dir"], "scripts")
    if not os.path.isdir(scripts_dir):
        return f"Skill {skill_name} has no scripts/ directory"

    # Discover executables: .py, .sh, or any file with executable bit
    executables = []
    for f in os.listdir(scripts_dir):
        fp = os.path.join(scripts_dir, f)
        if os.path.isfile(fp) and (f.endswith(".py") or f.endswith(".sh") or os.access(fp, os.X_OK)):
            executables.append(fp)

    if not executables:
        return f"Skill {skill_name} has no executable scripts"

    # Use the first executable found
    script = executables[0]

    # Determine interpreter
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

### 6.5 Skill Self-Context Loading (v2)

In v2, before calling a skill tool, inject relevant SKILL.md body text into the conversation context so the LLM knows exactly how to use it:

```python
def skill_get_context(skill_name: str) -> str:
    """Return SKILL.md body text for context injection"""
    meta = skill_meta.get(skill_name)
    if not meta:
        return ""
    return f"--- SKILL: {meta['name']} ---\n{meta['body'][:1500]}\n---"
```

> **Note**: This is a v2 enhancement. In v1, the SKILL.md body is included in the tool `description` field (truncated to 2000 chars), which achieves a similar effect at the cost of prompt tokens.

---

## 7. Skills Specification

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

**Invocation**: `skill_calc(args="2+2*3")`

> Note: The calc skill's helper script uses positional arguments (not flags),
> so `args="2+2*3"` is correct (no `--action` prefix needed).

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

**Invocation**: `skill_opensearch(args="--action list-indices")`

> ⚠️ **Important**: `args` must include `--action` prefix. LLM learns from the examples above.

---

## 8. Message Flow

```
User: "帮我查一下 OpenSearch 有哪些索引"

1. user_input → LLM with TOOLS (including skill_opensearch)
   Tool description includes full SKILL.md body text (up to 2000 chars)

2. LLM matches "查索引" → calls skill_opensearch(args="list-indices")

3. skill_opensearch → skill_invoke("opensearch-skill", "list-indices")

4. skill_invoke:
   a. Finds scripts/opensearch_helper.py
   b. Runs: python3 scripts/opensearch_helper.py list-indices
   c. (Reads OPENSEARCH_HOST/USER/PASS from environment)

5. Output returned to LLM

6. LLM responds to user
```

---

## 9. Security Considerations

1. **Argument validation**: Skill scripts receive raw arguments — sanitize or validate before execution
2. **Timeout**: All skill executions have 30s timeout to prevent hangs
3. **No shell=True**: Use `subprocess.run` with explicit argument list
4. **Skill trust**: Only load skills from the trusted `skills/` directory
5. **Environment variables**: Sensitive credentials should come from environment, not user input
6. **Script discovery**: Only execute files in `scripts/` subdirectory; respect executable bit

---

## 10. Adding New Skills

To add a new skill:

1. Create directory: `skills/<skill-name>/`
2. Create `SKILL.md` following the 3-layer format (see Section 5)
3. Add `scripts/` subdirectory with at least one executable script (`.py` or `.sh`)
4. (Optional) Add `references/` with configuration templates
5. Restart agent — skill auto-loaded and registered

**Minimal SKILL.md example:**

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

## 11. Files to Modify

| File | Change |
|------|--------|
| `main.py` | Add `load_skills()`, `skill_invoke()`, `parse_skill_md()`, `build_skill_params()`, update startup banner, register skill tools before chat loop |
| `requirements.txt` | Add `PyYAML` dependency |
| `skills/calc/scripts/calc.py` | Create (new skill) |
| `skills/opensearch-skill/SKILL.md` | Upgrade to full 3-layer format |
| `docs/skills-design.md` | This document |

---

## 12. Verification

1. **Startup**: `python main.py` shows loaded skills and their metadata
2. **calc**: `帮我计算 2+2*3` → LLM calls `skill_calc` → `4`
3. **opensearch**: `帮我查一下集群状态` → LLM calls `skill_opensearch(args="cluster-health")`
4. **Fallback**: Non-skill queries still go through normal LLM flow
5. **Built-in commands**: `/quit`, `/compact`, `/clear` still work
6. **Bad skill**: If a skill has no SKILL.md, it is silently skipped

---

## 13. Comparison: Original vs Updated Design

| Aspect | Original (v0) | Updated (v1) |
|--------|----------------|---------------|
| SKILL.md frontmatter | `name` + `description` | Full `metadata.openclaw` |
| SKILL.md body | Ignored | Included in tool `description` (LLM self-reads) |
| Tool parameters | `args: string` (unstructured) | `args: string` including full flags (e.g., `"--action list-indices"`) |
| Script discovery | First `.py` only | All `.py`, `.sh`, + executable bits |
| YAML parsing | Regex (brittle) | `PyYAML` (robust) |
| Error handling | None | Per-skill try/except, graceful skip |
| references/ | Not supported | Supported |
| install/dependencies | Not declared | Declared in frontmatter |
| When to Use / Not to Use | Not defined | Defined in body sections |
| Body section standard | None | H1 + When to Use + Commands + References |
| Commands examples convention | Not defined | Must include full flags so LLM learns correct `args` format |
