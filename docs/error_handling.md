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
def llm_chat(messages, tools=None, temperature=None) -> NormalizedResult:
    for attempt in range(3):
        try:
            return get_llm_adapter().chat(messages, tools, temperature)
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
