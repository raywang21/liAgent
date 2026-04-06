# liAgent Skills System Design Document

## 1. Overview

**Project**: liAgent — Minimal AI Agent with Long-term Memory

**Goal**: Integrate the existing `skills/` directory into the agent's tool system, enabling the LLM to automatically invoke skills based on natural language input.

**Location**: `/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/`

---

## 2. Background

### 2.1 Existing Architecture

The agent (`main.py`) is a single-file Python application with:

- **LLM Backend**: Ollama (OpenAI-compatible API)
- **Tool System**: `TOOLS` array (OpenAI function-calling schema) + `TOOL_MAP` dict for execution
- **Memory**: Short-term (in-memory context) + Long-term (vector-based via `sentence-transformers`)
- **Commands**: `/quit`, `/compact`, `/clear`

### 2.2 Existing Skill Structure

Skills exist in `skills/` directory with standardized structure:

```
skills/
└── opensearch-skill/
    ├── SKILL.md              # Frontmatter: name, description
    ├── scripts/
    │   └── opensearch_helper.py  # CLI helper (curl-based)
    ├── aggs_top_ips.json
    ├── test.json
    └── response.json
```

**SKILL.md Frontmatter**:
```yaml
---
name: opensearch
description: Access and manage OpenSearch/Elasticsearch clusters...
---
```

The `description` field serves as the **intent trigger** for the LLM.

### 2.3 Problem

The `skills/` directory exists but is **not wired** into the agent. The LLM has no knowledge of these skills because they are not registered in the `TOOLS` array.

---

## 3. Design

### 3.1 Design Principle

**"Don't invent new mechanisms — reuse existing ones."**

The agent already has a proven tool invocation system (function calling via `TOOLS` + `TOOL_MAP`). We extend this system to support skills by:

1. **Dynamic discovery** — Scan `skills/` at startup
2. **Convert skill → tool** — Register each skill as a tool with its `description` as the LLM intent trigger
3. **Skill execution** — Run the skill's helper script via existing `shell_exec`

### 3.2 Architecture

```
User Input
    │
    ▼
┌─────────────────────────────────────────────┐
│  LLM (tool_choice="auto", tools=TOOLS)      │
│  TOOLS includes skill-derived tools:         │
│  - skill_opensearch (description from SKILL)│
│  - skill_calc (description from SKILL)      │
└─────────────────────────────────────────────┘
    │ LLM decides to call skill_opensearch
    ▼
┌─────────────────────────────────────────────┐
│  TOOL_MAP["skill_opensearch"](args)         │
└─────────────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────────────┐
│  skill_invoke("opensearch-skill", args)    │
│  → python scripts/opensearch_helper.py ...   │
└─────────────────────────────────────────────┘
```

---

## 4. File Structure

```
/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/
├── main.py
├── skills/
│   ├── calc/
│   │   └── scripts/
│   │       └── calc.py              # 新建：计算技能 helper
│   └── opensearch-skill/
│       ├── SKILL.md                 # 已有
│       └── scripts/
│           └── opensearch_helper.py  # 已有
└── docs/
    └── skills-design.md             # 本文档
```

---

## 5. Implementation Details

### 5.1 Skill Discovery

At startup, `load_skills()` scans the `skills/` directory:

```python
def load_skills():
    """Scan skills/ and register each skill as a tool"""
    skills_dir = os.path.join(os.path.dirname(__file__), "skills")
    for entry in os.listdir(skills_dir):
        skill_path = os.path.join(skills_dir, entry)
        if not os.path.isdir(skill_path):
            continue

        # Find SKILL.md
        skmd = os.path.join(skill_path, "SKILL.md")
        if not os.path.exists(skmd):
            continue

        # Parse frontmatter
        name, description = parse_skill_md(skmd)

        skill_name = entry  # e.g., "opensearch-skill"
        skill_meta[skill_name] = {
            "dir": skill_path,
            "name": name,
            "description": description,
        }
```

### 5.2 Tool Registration

Each discovered skill is registered as a tool in the `TOOLS` array:

```python
TOOLS = [
    # ... existing tools ...
]

# Dynamic skill tools
for skill_name, meta in skill_meta.items():
    TOOLS.append({
        "type": "function",
        "function": {
            "name": f"skill_{meta['name']}",  # e.g., "skill_opensearch"
            "description": meta['description'],
            "parameters": {
                "type": "object",
                "properties": {
                    "args": {"type": "string", "description": "skill arguments"}
                },
                "required": ["args"]
            }
        }
    })

    TOOL_MAP[f"skill_{meta['name']}"] = lambda args, sn=skill_name: skill_invoke(sn, args)
```

### 5.3 Skill Invocation

```python
def skill_invoke(skill_name: str, args: str) -> str:
    """Execute a skill's helper script"""
    skill_dir = skill_meta[skill_name]["dir"]
    scripts_dir = os.path.join(skill_dir, "scripts")

    # Find first Python script in scripts/
    for f in os.listdir(scripts_dir):
        if f.endswith('.py'):
            script = os.path.join(scripts_dir, f)
            result = subprocess.run(
                ["python", script] + args.split(),
                capture_output=True, text=True, timeout=30
            )
            return result.stdout or result.stderr

    return f"Skill {skill_name} has no executable script"
```

### 5.4 SKILL.md Frontmatter Parsing

```python
import re

def parse_skill_md(path):
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    m = re.search(r'^---\n(.*?)\n---', content, re.DOTALL)
    if not m:
        return None, None
    fm = {}
    for line in m.group(1).split('\n'):
        if ':' in line:
            k, v = line.split(':', 1)
            fm[k.strip()] = v.strip()
    return fm.get('name'), fm.get('description', '')
```

---

## 6. Skills Specification

### 6.1 calc

| Item | Value |
|------|-------|
| Directory | `skills/calc/` |
| Entry point | `scripts/calc.py` |
| Invocation | `skill_calc(args="2+2*3")` |
| Trigger description | "Calculate mathematical expressions (addition, subtraction, multiplication, division, power, etc.)" |
| Arguments | Math expression as string |

**calc.py**:
```python
#!/usr/bin/env python3
import sys, ast, operator

OPS = {ast.Add: operator.add, ast.Sub: operator.sub,
       ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.Pow: operator.pow, ast.Mod: operator.mod,
       ast.USub: operator.neg, ast.FloorDiv: operator.floordiv}

def eval_expr(node):
    if isinstance(node, ast.Constant): return node.value
    elif isinstance(node, ast.BinOp):
        return OPS[type(node.op)](eval_expr(node.left), eval_expr(node.right))
    elif isinstance(node, ast.UnaryOp):
        return OPS[type(node.op)](eval_expr(node.operand))
    raise ValueError(f"Unsupported: {type(node).__name__}")

if __name__ == "__main__":
    expr = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else sys.stdin.read().strip()
    tree = ast.parse(expr, mode="eval")
    print(f"结果：{eval_expr(tree.body)}")
```

### 6.2 opensearch-skill

| Item | Value |
|------|-------|
| Directory | `skills/opensearch-skill/` |
| Entry point | `scripts/opensearch_helper.py` |
| Invocation | `skill_opensearch(args="list-indices")` |
| Trigger description | From SKILL.md: "Access and manage OpenSearch/Elasticsearch clusters..." |
| Arguments | CLI arguments string |

**Supported arguments** (passed to `opensearch_helper.py`):
- `list-indices`
- `list-indices --pattern "logs-*"`
- `search --index my-index --query '{"match":{"title":"hello"}}'`
- `cluster-health`
- `count --index my-index`

---

## 7. Message Flow

```
User: "帮我查一下 OpenSearch 有哪些索引"

1. user_input → LLM with TOOLS (including skill_opensearch)
2. LLM matches "查索引" → calls skill_opensearch(args="list-indices")
3. skill_opensearch → skill_invoke("opensearch-skill", "list-indices")
4. skill_invoke → python skills/opensearch-skill/scripts/opensearch_helper.py list-indices
5. Output returned to LLM
6. LLM responds to user
```

---

## 8. Security Considerations

1. **Argument validation**: Skill scripts receive raw arguments from LLM — consider input sanitization
2. **Timeout**: All skill executions have 30s timeout
3. **Shell exec**: Use `subprocess.run` with explicit argument list, avoid `shell=True` where possible
4. **Skill trust**: Only load skills from trusted `skills/` directory

---

## 9. Adding New Skills

To add a new skill:

1. Create directory: `skills/<skill-name>/`
2. Add `SKILL.md` with frontmatter:
   ```yaml
   ---
   name: myskill
   description: What this skill does (used by LLM for intent matching)
   ---
   ```
3. Add helper script in `scripts/<helper>.py`
4. Restart agent — skill auto-loaded

---

## 10. Files to Modify

| File | Change |
|------|--------|
| `main.py` | Add `load_skills()`, `skill_invoke()`, `parse_skill_md()`, update startup banner |
| `skills/calc/scripts/calc.py` | Create (new skill) |
| `skills/opensearch-skill/` | No changes needed |
| `docs/skills-design.md` | This document |

---

## 11. Verification

1. **Startup**: `python main.py` shows loaded skills
2. **calc**: `帮我计算 2+2*3` → LLM calls `skill_calc` → result displayed
3. **opensearch**: `帮我查一下集群状态` → LLM calls `skill_opensearch` with appropriate args
4. **Fallback**: Non-skill queries still go through normal LLM flow
5. **Built-in commands**: `/quit`, `/compact`, `/clear` still work
