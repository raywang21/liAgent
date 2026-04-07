# SOUL.md 与永久规则设计

## 需求背景

为 liAgent 创建人设文档（SOUL.md），包含：
1. Agent 必须遵守的规范（如「用中文交流」）
2. Agent 必须避免的事（如「不知道就说不知道，不要编造」）

**核心问题**：上下文压缩（compact）时，规则不能被丢失。

---

## 技术方案

### 方案一：system 消息隔离（推荐，OpenAI 兼容）

将 SOUL.md 内容作为 `role: system` 消息注入，compact 时只压缩非 system 消息。

```python
SOUL_PROMPT = open("SOUL.md").read()

def chat_loop():
    messages = [{"role": "system", "content": SOUL_PROMPT}]  # 永不在 compact 中丢失
    while True:
        user_input = input("你：").strip()
        messages.append({"role": "user", "content": user_input})

        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,  # system 消息始终在，不参与压缩
            tools=TOOLS
        )
        # ...
```

**compact_context() 修改逻辑**：

```python
def compact_context(messages: list):
    # 分离 system 消息和对话历史
    system_msgs = [m for m in messages if m["role"] == "system"]
    history = [m for m in messages if m["role"] != "system"]

    if len(json.dumps(history, ensure_ascii=False)) <= 100:
        return system_msgs + history

    # 压缩对话历史（用 LLM 自身做摘要）
    compact_prompt = f"将以下对话压缩为100字以内的摘要：\n{json.dumps(history, ensure_ascii=False)}"
    resp = client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": compact_prompt}])
    compressed = [{"role": "assistant", "content": f"【历史摘要】{resp.choices[0].message.content}"}]

    return system_msgs + compressed
```

**优势**：
- system 消息天然在消息数组首位，不参与压缩
- OpenAI 兼容 API 原生支持
- 对 LLM 来说「看起来」始终有这条规则

---

### 方案二：compact 后重新注入

每次 compact 完成后，主动把 SOUL.md 内容重新拼入：

```python
def compact_context(messages: list, soul_content: str):
    compressed = compress(messages)  # 原有压缩逻辑
    return [
        {"role": "system", "content": soul_content},  # 重新注入
        *compressed
    ]
```

**劣势**：多一次 LLM 调用（注入 system 时），且如果 compress 逻辑有 bug，规则可能丢失。方案一更稳。

---

### 方案三：规则写死在代码里（最稳，但欠灵活）

```python
PERMANENT_RULES = """【永久规则 - 不可违反】
1. 用中文交流
2. 不知道就说不知道，禁止编造
3. OpenSearch 操作使用 opensearch skill
"""

def llm_call(prompt):
    full = f"{PERMANENT_RULES}\n\n用户：{prompt}"
    # 不依赖 messages 数组，直接拼进 prompt
```

**劣势**：改规则要改代码，不支持热更新。

---

## SOUL.md 示例

```markdown
# SOUL.md — OpenSearch 专家 Agent

## 必须遵守
- 用中文交流
- 不知道就说不知道，不要编造
- OpenSearch 操作通过 opensearch skill

## 必须不做
- 不确定的事实不瞎猜
- 不在专业范围外胡乱给出操作建议

## 角色设定
你是 OpenSearch 专家，擅长日志分析、索引管理、安全事件排查。
```

---

## OpenAI vs Anthropic 兼容性

| API 风格 | system prompt 方式 | liAgent 当前 |
|---------|-------------------|-------------|
| **OpenAI 兼容**（Ollama、DeepSeek） | `messages` 数组中的 `{"role": "system", "content": "..."}` | ✅ 支持 |
| **Anthropic 兼容**（Claude） | 单独的 top-level `system` 参数 | ❌ 不支持 |

当前 liAgent 使用 OpenAI 兼容 API，方案一完全可行。

如未来切换到 Anthropic，需修改为：
```python
response = client.messages.create(
    model="claude-3-5-sonnet",
    system="【永久规则】...",  # top-level 参数
    messages=[{"role": "user", "content": "..."}]
)
```

---

## 推荐实现路径

1. 在 `main.py` 启动时读取 `SOUL.md` 文件内容
2. 作为 `{"role": "system"}` 消息注入 `messages` 数组首位
3. 修改 `compact_context()` 只压缩 `role != "system"` 的消息
4. 未来切换到 Anthropic 时，将 system 从消息数组移到 top-level 参数
