# liAgent 使用说明文档

> 版本：v1.0
> 路径：`/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/main.py`

---

## 1. 项目概述

liAgent 是一个**极简 AI Agent 框架**，核心特点：

- **内置 5 个工具**：文件读写、Shell 执行、长期记忆（向量检索）
- **Skill 动态加载**：通过 `skills/` 目录按需加载自定义能力（Python/Shel 脚本）
- **上下文压缩**：自动阈值触发 + 手动压缩，保持对话上下文精简
- **多 LLM Provider 支持**：通过 `llm.py` 抽象层切换（OpenAI / MiniMax / 等）

---

## 2. 目录结构

```
liAgent/
├── main.py              # 主程序入口（Agent 核心逻辑）
├── llm.py               # LLM 抽象层（Provider 封装）
├── SOUL.md              # Agent 人设规则（加载到 System Message）
├── CLAUDE.md            # Claude 桌面工具说明（可选）
├── skills/              # Skill 目录
│   ├── calc/            # 计算器 Skill
│   ├── opensearch-skill/
│   └── soc-prospect-scan/
│       ├── SKILL.md     # Skill 定义（YAML frontmatter + 描述）
│       └── scripts/     # 可执行脚本（.py / .sh）
├── docs/                # 设计文档
├── context_*.json      # 保存的对话上下文快照
└── long_memory_db.json  # 长期记忆向量数据库
```

---

## 3. 运行方式

### 3.1 交互式对话（默认）

```bash
cd /home/shiny/ray-projects/JavaProjects/OtherTry/liAgent
python3 main.py
```

输出提示符：
```
你 [ctx 0%]：
```
支持命令：
| 命令 | 说明 |
|------|------|
| `/quit` | 退出 |
| `/compact` | 手动压缩上下文 |
| `/clear` | 清空上下文（保留 System Message） |
| `/context` | 显示当前上下文摘要 |
| `/savecontext [filepath]` | 保存上下文到 JSON |
| `/loadcontext <filepath>` | 从 JSON 加载上下文 |

---

### 3.2 单次提示词模式

```bash
python3 main.py -p "请分析今天上午的日志"
```

### 3.3 直接调用 Skill

```bash
python3 main.py --skill soc-prospect-scan "justech.com"
```

### 3.4 列出已加载的 Skills

```bash
python3 main.py --list-skills
```

### 3.5 显示 Agent 信息

```bash
python3 main.py --info
```

---

## 4. 命令行参数

| 参数 | 说明 |
|------|------|
| `-p, --prompt <text>` | 单次执行提示词（跳过交互模式） |
| `--skill <name> <args>` | 直接调用 Skill，跳过 LLM |
| `-l, --list-skills` | 列出已加载的 Skills |
| `--info` | 显示 Agent 信息和工具列表 |
| `-s, --soul <path>` | 指定 SOUL.md 路径（替代默认 `./SOUL.md`） |
| `-e, --env <path>` | 指定 .env 文件路径 |
| `--savecontext <path>` | 处理完提示词后保存上下文到 JSON |
| `--loadcontext <path>` | 处理前从 JSON 加载上下文 |
| `--compact` | 强制压缩上下文（配合 `--loadcontext` 使用） |

---

## 5. 内置工具（TOOLS）

| 工具名 | 功能 | 说明 |
|--------|------|------|
| `read_file` | 读取文件 | 传入 `file_path` |
| `write_file` | 写入文件 | 传入 `file_path` 和 `content` |
| `shell_exec` | 执行 Shell 命令 | 传入 `command`，**超时 300 秒** |
| `save_long_memory` | 保存记忆 | 传入 `content`，用向量数据库持久化 |
| `query_long_memory` | 检索记忆 | 传入 `query`，返回相似记忆 |

---

## 6. Skill 系统

### 6.1 Skill 目录结构

```
skills/<skill-name>/
├── SKILL.md        # 必须：Skill 定义文件
└── scripts/        # 必须：可执行脚本目录
    ├── script1.py  # 或 .sh
    └── script2.sh
```

### 6.2 SKILL.md 格式

```yaml
---
name: <skill-name>          # 唯一标识
description: <描述>         # 工具说明（会写入 Tool description）
homepage: <url>             # 可选
metadata:                   # 可选，额外元数据
  author: xxx
  version: "1.0"
---
# 正文：Skill 使用说明（支持 Markdown）
```

**加载流程：**
1. 扫描 `skills/` 下所有子目录
2. 查找 `SKILL.md`，解析 YAML frontmatter
3. 提取 `name`、`description`
4. 扫描 `scripts/` 目录，自动选择第一个可执行脚本
5. 注册为 `skill_<name>` 工具

### 6.3 Skill 调用约定

**参数传递：**
- Skill 工具接受一个参数 `args`（字符串）
- 内部通过 `shell_quote` 拼接成命令行
- `.py` 脚本 → `python3 "script.py" <args>`
- `.sh` 脚本 → `bash "script.sh" <args>`

**超时限制：** 300 秒（`subprocess.run(timeout=300)`）

**返回值：** 脚本的 stdout（returncode==0）或 stderr（returncode!=0）

---

## 7. 上下文压缩机制

### 7.1 自动压缩（阈值触发）

- 当 history JSON 超过 context window 的 **70%** 时自动触发
- 计算公式：`threshold_chars = (context_window - 3000) × 3.5 × 0.70`
- 压缩方式：调用 LLM 将对话历史压缩为 100 字符以内的摘要
- System Message 始终保留，不参与压缩

### 7.2 手动压缩

```bash
# 交互式
/compact

# 命令行
python3 main.py --compact -p "分析日志"
```

---

## 8. 长期记忆系统

基于 **SentenceTransformer（all-MiniLM-L6-v2）** 向量检索：

- `save_long_memory(content)` — 追加到 `long_memory_db.json`
- `query_long_memory(query)` — 语义检索，返回相似度 > 0.5 的记忆

**适用场景：** 用户说"记得上次你说..."时，Agent 主动查询相关记忆。

---

## 9. System Message 构建

System Message 由 `make_system_message()` 生成，内容来源：

1. **SOUL.md**（默认，位于 `main.py` 同目录）
2. 可通过 `--soul` 参数覆盖：`python3 main.py --soul /path/to/custom.md`

---

## 10. LLM 配置（llm.py）

通过 `.env` 文件配置：

```bash
LLM_PROVIDER=openai          # 或 minimax
LLM_MODEL=gpt-4o-mini
LLM_API_KEY=sk-xxx
LLM_TIMEOUT=120               # 秒
```

---

## 11. 关键代码路径

| 功能 | 代码位置 |
|------|---------|
| Skill 扫描/加载 | `load_skills()` 第 136 行 |
| Skill 注册为工具 | `register_skill_tools()` 第 221 行 |
| Skill 执行 | `skill_invoke()` 第 226 行 |
| Shell 执行（含超时） | `shell_exec()` 第 114 行（**超时 300 秒**） |
| 上下文压缩 | `compact_context()` 第 366 行 |
| 工具调用处理 | `process_result()` 第 483 行 |
| 对话主循环 | `chat_loop()` 第 506 行 |
| CLI 入口 | `if __name__ == "__main__"` 第 630 行 |

---

## 12. 注意事项

1. **Shell 超时 300 秒**：`shell_exec` 和 `skill_invoke` 均使用 `subprocess.run(timeout=300)`
2. **Skill 脚本选择**：自动选择 `scripts/` 目录下**字典序第一个**可执行文件
3. **Skill 参数传递**：统一通过 `args` 字符串传入，不支持命名参数展开
4. **上下文保存兼容性**：保存和加载时校验 `LLM_PROVIDER`，Provider 不一致时拒绝加载
5. **非交互 shell**：所有操作在非交互环境执行，不加载 `~/.bashrc`

---

_本文档由 OpenClaw 根据 main.py 源码自动生成（2026-04-15）_
