# Anthropic 格式支持实现方案

## 一、API 差异对照

| 差异项 | OpenAI 兼容 | Anthropic 兼容 |
|--------|------------|---------------|
| SDK | `openai` 包 | `anthropic` 包 |
| Client | `OpenAI(api_key, base_url)` | `Anthropic(api_key, base_url)` |
| API 端点 | `/v1/chat/completions` | `/v1/messages` |
| system | `{"role": "system"}` 放在 `messages` 数组中 | **独立的 top-level `system` 参数** |
| 消息格式 | `messages: [{"role": "user/assistant/system"...}]` | 同左 |
| 工具定义格式 | `{"type": "function", "function": {...}}` | `{"type": "tool", "name": "...", "description": "...", "input_schema": {...}}` |
| 工具调用（模型输出） | `{"role": "assistant", "tool_calls": [{"function": {"name": "...", "arguments": "..."}}]}` | `{"role": "assistant", "content": [{"type": "tool_use", "name": "...", "input": {...}}]}` |
| 工具结果回传 | `{"role": "tool", "tool_call_id": "...", "content": "..."}` | `{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "...", "content": "..."}]}` |
| tool_choice 参数 | `tool_choice="auto"` | Anthropic 无此参数，强制工具调用 |
| 多轮工具调用 | 循环直到无 tool_calls | 循环直到 stop_reason != "tool_use" |

---

## 二、配置

`.env` 中 `LLM_PROVIDER=anthropic` 时使用 Anthropic 格式。

## 三、核心抽象：`llm_chat()`

统一入口，屏蔽 OpenAI / Anthropic 差异：

```python
def llm_chat(messages: list, tools: list = None, temperature: float = None) -> dict:
    """
    统一对话接口。
    返回: {"content": str, "tool_calls": list[dict]}  兼容两种格式
    """
    eff_temp = temperature if temperature is not None else LLM_TEMPERATURE
    system_msg = next((m for m in messages if m["role"] == "system"), None)
    history = [m for m in messages if m["role"] != "system"]

    if LLM_PROVIDER == "anthropic":
        return _anthropic_chat(system_msg, history, tools, eff_temp)
    else:
        return _openai_chat(messages, tools, eff_temp)
```

---

## 四、工具格式转换

### OpenAI → Anthropic

```python
def convert_tools_to_anthropic(tools: list) -> list:
    result = []
    for t in tools:
        fn = t.get("function", {})
        params = fn.get("parameters", {})
        result.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": {
                "type": "object",
                "properties": params.get("properties", {}),
                "required": params.get("required", [])
            }
        })
    return result
```

### Anthropic → 标准格式（用于 tool_call 统一处理）

```python
def parse_anthropic_tool_calls(content: list) -> list:
    """从 Anthropic content block 中解析 tool_use 列表"""
    tool_calls = []
    for block in content:
        if block.get("type") == "tool_use":
            tool_calls.append({
                "name": block["name"],
                "arguments": block["input"]
            })
    return tool_calls
```

### 工具结果格式转换

```python
# OpenAI → Anthropic
def format_tool_result_for_anthropic(tool_call_id: str, content: str) -> dict:
    return {
        "role": "user",
        "content": [{
            "type": "tool_result",
            "tool_use_id": tool_call_id,
            "content": content
        }]
    }
```

---

## 五、Anthropic 多轮工具调用流程

```
LLM 回复
    │
    ├─ stop_reason == "end_turn" → 返回纯文本
    │
    └─ stop_reason == "tool_use" → 有工具调用
            │
            ├─ 解析 content 中的 tool_use blocks
            ├─ 执行每个工具
            ├─ 把工具结果格式化为 tool_result 消息
            ├─ 追加到 history
            └─ 循环调用 LLM（带新 tools 结果）
```

---

## 六、需要改动的位置

将所有 `client.chat.completions.create(...)` 替换为 `llm_chat(...)`：

| 位置 | 用途 |
|------|------|
| `compact_context()` | 上下文压缩时调用 LLM |
| `chat_loop()` | 交互模式主循环 |
| `-p` 单次模式 | prompt 模式两轮调用 |

---

## 七、实现步骤

1. 新增 `_openai_chat()`、`_anthropic_chat()`、`llm_chat()` 三个函数
2. 新增工具格式转换函数
3. 替换所有 `client.chat.completions.create` 为 `llm_chat`
4. 测试验证 OpenAI 格式（改回 `.env` 确认正常）
5. 测试验证 Anthropic 格式

---

*文档生成时间：2026-04-07*
