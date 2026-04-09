# LLM 抽象层设计方案

**版本：** v1.0  
**日期：** 2026-04-09  
**目标：** 对应用程序屏蔽 OpenAI / Anthropic 格式差异，切 Provider 只需改 `.env`

---

## 一、现状问题

当前代码中，`llm_chat()` 已做了一层统一返回，但仍有 **4 处** `LLM_PROVIDER == "anthropic"` 判断散落在应用层：

| 位置 | 差异内容 |
|------|---------|
| `process_result()` | assistant content：str vs list；tool_result：独立 user 消息 vs 合并 |
| `_append_assistant_message()` | 同上 |
| `cmd_context()` | preview 提取需判断 content 是 str 还是 list |
| `compact_context()` | system 消息提取逻辑不同 |

---

## 二、设计目标

1. **应用层零判断** — `main.py` 中不出现 `LLM_PROVIDER`
2. **统一返回值** — 所有 Provider 返回相同的 `NormalizedResult`
3. **Provider 可切换** — 只需改 `.env` 的 `LLM_PROVIDER`，无需改动任何应用代码
4. **消息历史兼容** — `savecontext` / `loadcontext` 带 Provider 元数据，跨实现隔离

---

## 三、核心数据结构

### 3.1 统一返回值（NormalizedResult）

```python
@dataclass
class NormalizedResult:
    """llm_chat() 的统一返回格式，对应用层屏蔽 OpenAI / Anthropic 差异"""
    content: str | None           # 纯文本回复（始终为 str 或 None）
    tool_calls: list[ToolCall]   # 统一结构的工具调用列表
    stop_reason: str | None      # stop 原因（end_turn / stop_sequence 等）
    raw: Any                      # 原始响应对象（保留给调试用）

@dataclass
class ToolCall:
    """统一工具调用格式，无论哪家 Provider"""
    name: str                     # 工具名，如 "read_file"
    arguments: dict              # 参数字典（非 JSON 字符串）
    id: str                       # 工具调用 ID
```

### 3.2 统一消息格式（MessageContent）

Anthropic 的 assistant content 是 blocks 列表，OpenAI 是纯字符串，统一抽象为 `MessageContent`：

```python
# content 字段的合法类型
MessageContent = str | list[dict]   # str = OpenAI, list = Anthropic blocks
```

---

## 四、模块设计（llm.py）

### 4.1 文件结构

```
liAgent/
├── main.py            # 应用层（零 LLM_PROVIDER 判断）
└── llm.py            # LLM 抽象层（唯一需要判断 Provider 的地方）
```

### 4.2 类层次

```
LLMAdapter          # 抽象基类
├── OpenAIAdapter   # OpenAI 特定实现
└── AnthropicAdapter # Anthropic 特定实现
```

### 4.3 LLMAdapter 基类

```python
class LLMAdapter(ABC):
    @property
    @abstractmethod
    def provider(self) -> str: ...

    @abstractmethod
    def chat(self, messages: list[dict], tools: list | None, temperature: float | None) -> NormalizedResult:
        """发送对话请求，返回统一格式结果"""

    @abstractmethod
    def append_assistant_message(self, messages: list[dict], result: NormalizedResult) -> None:
        """将 assistant 消息追加到 messages 历史（格式自适配）"""

    @abstractmethod
    def normalize_tool_args(self, tool_call) -> dict:
        """从原始 tool_call 中提取参数字典（OpenAI=obj, Anthropic=dict）"""

    @staticmethod
    def extract_preview(content: MessageContent) -> str:
        """从任意格式的 content 提取预览字符串（str 或 list）"""
        ...

    @staticmethod
    def extract_system_message(messages: list[dict]) -> dict | None:
        """从 messages 中提取 system 消息（OpenAI 用 role=system，Anthropic 用单独的 system 参数）"""
        ...

    @staticmethod
    def make_tool_result_blocks(tool_calls: list[ToolCall], results: dict[str, str]) -> list[dict]:
        """构建 tool_result blocks（OpenAI 用独立 tool 消息，Anthropic 合并到 user 消息）"""
        ...
```

### 4.4 OpenAIAdapter 实现要点

```python
class OpenAIAdapter(LLMAdapter):
    def chat(self, messages, tools, temperature):
        response = client.chat.completions.create(
            model=LLM_MODEL, messages=messages, tools=tools,
            tool_choice="auto", temperature=temperature or LLM_TEMPERATURE,
            timeout=LLM_TIMEOUT,
        )
        msg = response.choices[0].message
        tool_calls = []
        for tc in (msg.tool_calls or []):
            tool_calls.append(ToolCall(
                name=tc.function.name,
                arguments=json.loads(tc.function.arguments),  # string → dict
                id=tc.id,
            ))
        return NormalizedResult(
            content=msg.content,
            tool_calls=tool_calls,
            stop_reason=response.choices[0].finish_reason,
            raw=msg,
        )

    def append_assistant_message(self, messages, result):
        messages.append(result.raw.to_dict())  # 直接复用 OpenAI 原始格式

    def make_tool_result_blocks(self, tool_calls, results):
        # OpenAI：每条结果独立成一条 role=tool 消息
        return []  # 由调用方直接 append 到 messages
```

### 4.5 AnthropicAdapter 实现要点

```python
class AnthropicAdapter(LLMAdapter):
    def chat(self, messages, tools, temperature):
        system_msg = self.extract_system_message(messages)
        history = [m for m in messages if m["role"] != "system"]
        anthropic_tools = convert_tools_to_anthropic(tools) if tools else None

        response = client.messages.create(
            model=LLM_MODEL,
            system=system_msg["content"] if system_msg else "",
            messages=history,
            tools=anthropic_tools,
            temperature=temperature or LLM_TEMPERATURE,
            max_tokens=4096, timeout=LLM_TIMEOUT,
        )
        tool_calls, text_parts, stop_reason = parse_anthropic_tool_calls(response)
        return NormalizedResult(
            content="\n".join(text_parts) if text_parts else None,
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            raw=response,
        )

    def append_assistant_message(self, messages, result):
        # Anthropic：assistant content 是 blocks 列表
        content = []
        for tc in result.tool_calls:
            content.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.arguments})
        if result.content:
            content.append({"type": "text", "text": result.content})
        messages.append({"role": "assistant", "content": content})

    def make_tool_result_blocks(self, tool_calls, results):
        # Anthropic：所有结果合并进一条 user 消息的 content 列表
        blocks = []
        tc_map = {tc.id: tc.name for tc in tool_calls}
        for t_id, t_result in results.items():
            blocks.append({
                "type": "tool_result",
                "tool_use_id": t_id,
                "content": t_result,
            })
        return [{"role": "user", "content": blocks}]
```

### 4.6 工厂函数

```python
_llm_adapter: LLMAdapter | None = None

def get_llm_adapter() -> LLMAdapter:
    global _llm_adapter
    if _llm_adapter is None:
        provider = os.environ.get("LLM_PROVIDER", "openai")
        if provider == "anthropic":
            _llm_adapter = AnthropicAdapter()
        else:
            _llm_adapter = OpenAIAdapter()
    return _llm_adapter

# 应用层统一调用
def llm_chat(messages, tools=None, temperature=None) -> NormalizedResult:
    return get_llm_adapter().chat(messages, tools, temperature)
```

---

## 五、应用层重构（main.py）

### 5.1 process_result() 重构后

```python
def process_result(messages: list, result: NormalizedResult) -> tuple[list, str | None]:
    """处理一次 LLM 调用结果，统一接口"""
    if not result.tool_calls:
        reply = result.content
        messages.append({"role": "assistant", "content": reply})
        return messages, reply

    # 追加 assistant 消息
    get_llm_adapter().append_assistant_message(messages, result)

    # 执行工具调用
    results = {}
    for tc in result.tool_calls:
        args = get_llm_adapter().normalize_tool_args(tc)
        t_result = TOOL_MAP[tc.name](**args)
        print(f"[tool] {tc.name}: {args}")
        print(f"[tool result] {t_result[:200] if t_result else '(empty)'}")
        results[tc.id] = t_result

    # 追加 tool 结果（格式自适配）
    for block in get_llm_adapter().make_tool_result_blocks(result.tool_calls, results):
        messages.append(block)

    return messages, None
```

### 5.2 cmd_context() 重构后

```python
def cmd_context(messages):
    adapter = get_llm_adapter()
    # ...
    preview = adapter.extract_preview(m.get("content", ""))
    # ...
```

### 5.3 compact_context() 重构后

```python
def compact_context(messages):
    adapter = get_llm_adapter()
    system_msgs = [m for m in messages if m.get("role") == "system"]
    history = [m for m in messages if m.get("role") != "system"]
    # ...
```

---

## 六、savecontext / loadcontext 增强（方案 B）

### 6.1 问题背景

OpenAI 和 Anthropic 的 messages 格式不兼容：

| 差异点 | OpenAI | Anthropic |
|-------|--------|-----------|
| assistant content | `"hello"` 字符串 | `[{"type":"text","text":"hello"}]` 列表 |
| tool_use 位置 | `msg.tool_calls` 独立字段 | 放在 assistant.content 列表里 |
| tool result | 独立 `role=tool` 消息 | 合并进 `role=user` 消息的 content |

跨 Provider 加载 messages 本身就不安全（Anthropic → OpenAI 转换不可逆），因此采用**加元数据 + 强制校验**方案。

### 6.2 实现

```python
def cmd_savecontext(messages: list, filepath: str = None) -> str:
    """保存 messages 到 JSON，附加 Provider 元数据"""
    import time
    if not filepath:
        filepath = f"context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    payload = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "provider": LLM_PROVIDER,          # ← 记录来源 Provider
        "description": "手动保存的对话上下文",
        "messages": messages,
    }
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        total_chars = len(json.dumps(payload, ensure_ascii=False))
        print(f"✅ 已保存 {len(messages)} 条消息到 {filepath}（{total_chars} chars，Provider={LLM_PROVIDER}）")
        return filepath
    except Exception as e:
        print(f"❌ 保存失败：{e}")
        return ""


def cmd_loadcontext(filepath: str) -> list | None:
    """从 JSON 加载 messages，校验 Provider 是否匹配"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as e:
        print(f"❌ 加载失败：{e}")
        return None

    saved_provider = payload.get("provider", "unknown")
    if saved_provider != LLM_PROVIDER:
        print(f"❌ Provider 不匹配：保存时为 {saved_provider}，当前为 {LLM_PROVIDER}")
        print(f"   请切换回 {saved_provider} 后再加载，或开启新对话。")
        return None

    messages = payload.get("messages", [])
    print(f"✅ 已加载 {len(messages)} 条消息（Provider={saved_provider}）")
    return messages
```

### 6.3 使用流程

```
[Anthropic 模式] 用户中途保存
   → context_20260409.json {"provider": "anthropic", "messages": [...]}
   ↓
[切换 .env] LLM_PROVIDER=openai
   ↓
[Anthropic 模式] 用户尝试加载
   → ❌ 报错：Provider 不匹配，保存时为 anthropic，当前为 openai
   ↓
[用户] 切回 .env LLM_PROVIDER=anthropic
   ↓
[Anthropic 模式] 重新加载
   → ✅ 成功
```

---

## 七、文件改动清单

| 文件 | 改动类型 | 说明 |
|------|---------|------|
| `llm.py` | 新增 | LLM 抽象层，含 `LLMAdapter` / `OpenAIAdapter` / `AnthropicAdapter` |
| `main.py` | 重构 | 移除所有 `LLM_PROVIDER` 判断，改调用 `get_llm_adapter()` |
| `docs/llm_abstraction_design.md` | 新增 | 本文档 |

---

## 八、迁移步骤

| 阶段 | 改动 | 风险 | 验证方式 |
|------|------|------|---------|
| **Phase 1** | 新建 `llm.py`，搬入 `llm_chat`/`convert_tools`/`parse_anthropic_tool_calls`，返回 `NormalizedResult` | 低（纯新增）| `python -c "from llm import llm_chat; print('ok')"` |
| **Phase 2** | `process_result()` 改为接收 `NormalizedResult` | 低（内部逻辑）| 跑 test_agent.py 全部通过 |
| **Phase 3** | `cmd_context()` / `compact_context()` 改用 `adapter.extract_preview()` | 低 | 交互测试 `/context` 命令 |
| **Phase 4** | `cmd_savecontext` / `cmd_loadcontext` 加 Provider 校验 | 低 | 保存 → 切换 .env → 加载 → 验证报错 |
| **Phase 5** | `main.py` 顶部 import 替换 | 中 | 全部测试通过 |

**验收标准：** `main.py` 源码中不出现字符串 `"anthropic"`（Provider 判断全部在 `llm.py` 内）

---

*文档生成时间：2026-04-09*
