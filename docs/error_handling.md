# liAgent 错误处理文档

## 1. 设计原则

**双向让步方案**：

- **`llm.py`（底层）**：做弹性处理——`llm_chat()` 捕获所有异常，不抛给调用方，而是封装进 `NormalizedResult.error` 字段返回
- **`main.py`（上层）**：保留决策权——调用方检查 `result.error` 是否为 `None`，自行决定如何恢复（回到交互 / 退出 / 重试）

这样既避免了每个调用方重复写 try-except，又保留了不同场景的不同恢复策略。

---

## 2. 接口变更

### `NormalizedResult` 新增 `error` 字段

```python
@dataclass
class NormalizedResult:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    raw: Any = None
    error: Exception | None = None   # ← 新增
```

- `error` 为 `None` → 本次调用正常
- `error` 不为 `None` → 发生了异常，`error` 即异常对象

---

## 3. 调用方检查方式

### 交互模式（chat_loop）

```python
while True:
    result = llm.llm_chat(messages, tools=TOOLS)
    if result.error is not None:
        err = result.error
        hint = _api_error_hint(str(err))
        print(f"Agent：❌ {type(err).__name__}：{err}")
        if hint:
            print(f"Agent：💡 {hint}")
        print("Agent：回到交互界面，请重试。")
        messages.pop()  # 弹掉刚才追加的 user message
        break           # 回到外层 while True，等用户下一条命令
    messages, reply = process_result(messages, result)
    if reply is not None:
        break
```

### 单次模式（--prompt）

```python
while True:
    result = llm.llm_chat(messages, tools=TOOLS)
    if result.error is not None:
        err = result.error
        hint = _api_error_hint(str(err))
        print(f"❌ {type(err).__name__}：{err}")
        if hint:
            print(f"💡 {hint}")
        break
    messages, reply = process_result(messages, result)
    if reply is not None:
        print(f"[reply] {_normalize_text(reply)}")
        break
```

---

## 4. 用户提示函数 `_api_error_hint()`

根据错误信息关键字返回友好提示：

| 错误关键字 | 提示 |
|-----------|------|
| `520` / `500` | LLM 服务端（API Provider）偶发不稳定，可稍后重试。 |
| `401` / `unauthorized` | API 认证失败，请检查 API Key 配置是否正确。 |
| `403` | API 无权限访问，请确认账户状态或配额。 |
| `429` / `rate_limit` | 请求频率超限，请稍后重试或降低调用频率。 |
| `timeout` | 请求超时，可尝试简化请求或检查网络状况。 |
| `connection` / `network` | 网络连接异常，请检查网络后重试。 |

---

## 5. 交互模式下的用户交互流程

```
你：查询某索引
  → LLM 调用触发 520 错误
Agent：❌ InternalServerError：Error code: 500 - unknown error, 520 (1000)
Agent：💡 LLM 服务端（API Provider）偶发不稳定，可稍后重试。
Agent：回到交互界面，请重试。
你：（重新输入命令）
```

用户不会因为网络抖动或 API 偶发错误被踢出程序。

---

## 6. 未来扩展建议

### retry 机制（放在 llm.py 底层）

如果需要在底层自动重试，可以这样扩展：

```python
def llm_chat(messages, tools=None, temperature=None, timeout=None) -> NormalizedResult:
    for attempt in range(3):
        try:
            return get_llm_adapter().chat(messages, tools, temperature, timeout)
        except Exception as e:
            if attempt == 2:  # 最后一次尝试也失败
                return NormalizedResult(content=None, error=e)
            # 指数退避后重试
            time.sleep(2 ** attempt)
```

上层不需要任何改动。

### 多 Provider 统一错误类

可以在 `llm.py` 里定义自己的异常体系：

```python
class LLMError(Exception): pass
class LLMAPIError(LLMError): pass  # 4xx/5xx
class LLMNetworkError(LLMError): pass
class LLMTimeoutError(LLMError): pass
```

然后在 `llm_chat()` 里把不同来源的异常转换成统一类型，上层判断更精确。

---

## 7. Timeout 参数设计

### 参数传递链路

```
compact_context / chat_loop / prompt 模式
  → llm.llm_chat(messages, tools, temperature, timeout)
      → LLMAdapter.chat(messages, tools, temperature, timeout)
          → OpenAIAdapter / AnthropicAdapter
              → 实际 HTTP 请求 timeout
```

### 层级说明

| 层级 | 参数名 | 作用 |
|------|--------|------|
| `llm_chat()` | `timeout: int \| None` | 应用层传入，透传给 adapter |
| `LLMAdapter.chat()` | `timeout: int \| None` | 抽象方法签名，所有 adapter 实现 |
| `OpenAIAdapter` | `timeout=eff_timeout` | 直接作为 `timeout` 参数传给 HTTP client |
| `AnthropicAdapter` | `timeout=eff_timeout` | 直接作为 `timeout` 参数传给 HTTP client |

### 生效规则

```
传入 timeout → 用传入值
未传 timeout（None）→ fallback 到 LLM_TIMEOUT() → 读 .env 的 LLM_TIMEOUT → 硬编码默认 30s
```

### 各调用方超时设置

| 调用场景 | timeout 参数 | 实际超时 |
|---------|-------------|---------|
| chat_loop（交互模式） | 不传（None） | 30s（.env 默认） |
| prompt 模式（`-p`） | 不传（None） | 30s（.env 默认） |
| compact_context（压缩） | 显式传 `120` | **120s**（防止大上下文超時） |

**设计理由**：正常对话响应快，30s 足够；compact 涉及大段历史 JSON 压缩，容易触及 30s 上限，扩为 120s。

---

## 8. Temperature 参数设计

### `LLM_TEMPERATURE()` 行为

```python
def LLM_TEMPERATURE():
    val = os.environ.get("LLM_TEMPERATURE")
    return float(val) if val is not None else None   # 未配置时返回 None，不再默认 0.0
```

| .env 配置 | `LLM_TEMPERATURE()` 返回 | 效果 |
|-----------|--------------------------|------|
| 未配置 | `None` | 不传 temperature 参数，API 使用自己默认 |
| `LLM_TEMPERATURE=0.7` | `0.7` | 传 `temperature=0.7` |
| `LLM_TEMPERATURE=0.0` | `0.0` | 传 `temperature=0.0`，确定性输出 |

### adapter 层处理逻辑

```python
eff_temp = temperature if temperature is not None else LLM_TEMPERATURE()
if eff_temp is not None:
    params["temperature"] = eff_temp   # 只在有值时传，None 时不传参
```

**效果**：
- 正常 prompt（不传 temperature）且 .env 未配置 → API 决定默认（通常 0.7~1.0）
- 正常 prompt（不传 temperature）且 .env 配置 `LLM_TEMPERATURE=0.7` → 传 `0.7`
- compact（显式传 `temperature=0`）→ 强制 `0.0`，摘要结果确定

### Temperature 传递链路

```
compact_context → llm.llm_chat(..., temperature=0)
                      → adapter.chat(..., temperature=0)
                          → HTTP 请求带 "temperature": 0.0

chat_loop / prompt → llm.llm_chat(messages, tools=TOOLS)
                        → adapter.chat(..., temperature=None)
                            → LLM_TEMPERATURE() → .env 或 None
                                → eff_temp is not None? 是 → 带温度参数
                                → eff_temp is None? → 不传 temperature，API 默认
```

---

## 9. 相关文件

| 文件 | 关键符号 |
|------|---------|
| `llm.py:46` | `LLM_TEMPERATURE()` — 未配置返回 `None` |
| `llm.py:52` | `MODEL_CONTEXT_WINDOWS` — 模型上下文窗口映射表 |
| `llm.py:80` | `LLM_CONTEXT_WINDOW()` — 优先 .env > 映射表 > 默认 6000 |
| `llm.py:208` | `LLMAdapter.chat()` 抽象方法签名（含 timeout） |
| `llm.py:291` | `OpenAIAdapter.chat()` 实现 |
| `llm.py:350` | `AnthropicAdapter.chat()` 实现 |
| `llm.py:429` | `llm_chat()` 统一入口（含 timeout 透传） |
| `main.py:374` | compact 调用：`llm.llm_chat(..., temperature=0, timeout=120)` |
| `main.py:541` | chat_loop 调用：`llm.llm_chat(messages, tools=TOOLS)` |
| `main.py:654` | prompt 模式调用：`llm.llm_chat(messages, tools=TOOLS)` |
