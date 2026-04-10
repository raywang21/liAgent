# Context Compact 处理策略

## 1. 概述

`compact_context` 将对话历史（非 system 消息）压缩为一条摘要，保留核心信息和关键事实，去除冗余表达和工具调用过程。压缩后用一条 `【历史对话摘要】...` assistant 消息替代整个历史。

**核心目标**：在模型上下文即将耗尽之前，主动释放空间，同时确保 system 消息（人设/Soul）永不丢失。

---

## 2. 触发条件

### 2.1 自动触发（阈值判断）

每次用户消息前自动调用，`compact_context(messages)` — `force=False`（默认）：

```
threshold_chars = int((context_window - buffer_tokens) * chars_per_token * threshold_ratio)
```

| 参数 | 值 | 说明 |
|------|-----|------|
| `context_window` | `LLM_CONTEXT_WINDOW()` | 模型上下文窗口（从 .env 或硬编码映射表获取） |
| `buffer_tokens` | 3000 | 预留给：本次 user message + assistant response + compact 操作本身 |
| `chars_per_token` | 3.5 | 平均换算（中文≈2 字符/token，英文≈4 字符/token） |
| `threshold_ratio` | 0.70 | 触发压缩时，历史 JSON 不超过 context 的 70% |

**触发判断**：当 `history_json` 字符数 **超过** `threshold_chars` 时，才执行压缩；未超过则直接返回原 messages（零开销）。

### 2.2 手动强制触发

两种场景，调用 `compact_context(messages, force=True)` — 跳过阈值检查，**无论历史多短都强制压缩**：

| 场景 | 触发方式 |
|------|---------|
| 交互模式 | 用户输入 `/compact` 命令 |
| CLI prompt 模式 | 附加 `--compact` 参数 |

**典型用途**：
- 历史积累了大量中间步骤（工具调用），想在继续之前做一次清理
- 切换话题前主动精简上下文
- CLI 场景下加载了一个大上下文文件，希望压缩后再发 prompt

---

## 3. 上下文窗口获取策略

`LLM_CONTEXT_WINDOW()` 的优先级（从高到低）：

```
环境变量 LLM_CONTEXT_WINDOW  →  硬编码映射表 MODEL_CONTEXT_WINDOWS  →  默认保守值 6000 token
```

### 3.1 硬编码映射表

```python
MODEL_CONTEXT_WINDOWS = {
    "gpt-4o": 128000,
    "claude-3-5-sonnet": 200000,
    "MiniMax-M2.7": 128000,
    "deepseek-chat": 64000,
    # ...
}
```

### 3.2 .env 配置覆盖

在 `.env` 中设置即可覆盖硬编码值：

```bash
LLM_CONTEXT_WINDOW=128000
```

适用场景：使用私有部署模型、未收录到映射表的新模型、或需要精确控制的情况。

---

## 4. 压缩执行流程

```
输入: messages = [system..., user..., assistant..., tool..., user..., assistant...]
  │
  ▼
分离: system_msgs = [system...]   history = [user, assistant, tool, user, assistant]
  │
  ▼
判断: force=False 时，比较 len(json.dumps(history)) 与 threshold_chars
  │      force=True 时，直接跳过阈值检查
  │
  ▼
调用 LLM:
  prompt = "将以下对话历史压缩为精简摘要，保留核心信息和关键事实，
            去除冗余（比如调用工具过程），压缩后不能超过100个字符：\n{history_json}"
  │
  ▼
输出: [system..., {"role": "assistant", "content": "【历史对话摘要】<LLM返回的摘要>"}]
```

**注意**：compact 操作本身也消耗 context（`buffer_tokens=3000` 包含这部分）。

---

## 5. 接口一览

### 函数签名

```python
def compact_context(messages: list, force: bool = False) -> list:
    """
    force=False：阈值触发，超过 context 70% 才压缩
    force=True：跳过阈值检查，强制压缩
    """
```

### 交互命令

| 命令 | 行为 |
|------|------|
| `/compact` | `compact_context(messages, force=True)` — 强制压缩 |

### CLI 参数

| 参数 | 效果 |
|------|------|
| `--compact` | 在 `--loadcontext` 之后、`user message` 发送之前，执行 `compact_context(messages, force=True)` |

**执行顺序示例**：
```bash
python main.py -p "继续刚才的任务" --loadcontext ctx.json --compact
# loadcontext → compact(force) → 发 prompt
```

---

## 6. 与 /context 命令的对比

| 命令 | 作用 |
|------|------|
| `/context` | 只读，展示当前消息数、字符数、每条消息预览 |
| `/compact` | 写操作，执行压缩摘要 |
| `/savecontext` | 写操作，将完整上下文（含 system）保存为 JSON |
| `/loadcontext` | 写操作，从 JSON 覆盖加载上下文（校验 Provider） |

---

## 7. 已知限制与未来方向

- **压缩质量依赖 LLM 能力**：摘要可能丢失细节，可考虑多次迭代压缩或人工审核摘要内容
- **token 估算为平均值**：`chars_per_token=3.5` 是均值，特定内容（大量代码/特殊字符）偏差可能较大
- **未区分消息重要性**：当前实现对所有非 system 消息一视同仁，未来可考虑保留最近 N 条消息不做压缩
- **compact 失败无回退**：如果 LLM 调用在 compact 过程中失败，当前会抛出异常（由 `llm_chat` 的错误处理兜底）
- **tool 消息处理**：工具调用结果目前直接丢弃，未来可选择性保留关键 tool 结果（如搜索结果、计算结果）

---

## 8. 相关文件

| 文件 | 职责 |
|------|------|
| `main.py:352` | `compact_context()` 实现 |
| `main.py:511` | `/compact` 命令调用入口 |
| `main.py:537` | 自动触发入口（每次 user message 前） |
| `main.py:650` | `--compact` CLI 参数处理 |
| `llm.py:52` | `MODEL_CONTEXT_WINDOWS` 映射表 |
| `llm.py:80` | `LLM_CONTEXT_WINDOW()` 函数 |
