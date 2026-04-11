# Unicode 代理字符（Surrogate）问题排查与修复

## 问题现象

执行 `python main.py` 时，程序在以下两种场景崩溃退出（而非优雅退回交互界面）：

1. **场景 A**：LLM 返回的内容含有非法 Unicode 代理字符，打印时爆 `UnicodeEncodeError: 'utf-8' codec can't encode character '\udce3' in position X: surrogates not allowed`
2. **场景 B**：读取文件时文件不存在，程序直接抛出 `FileNotFoundError` 而非返回错误信息

---

## 根因分析

### 问题 1：Surrogate 字符导致崩溃

**技术背景**：
- Unicode 规范中，U+D800..U+DFFF 是**代理区（Surrogate Area）**，这些码点仅在 UTF-16 编码中作为代理对使用，不能直接出现在合法的 UTF-8 字符串中
- Python 字符串允许包含这些"未配对代理"（surrogate code points），但当它们被编码为 UTF-8 时（如发送给 LLM API 或打印到终端），会触发 `UnicodeEncodeError`
- `\udce3` 是典型的未配对代理字符，可能来源于 LLM 生成内容时引入

**触发链路**：
```
LLM 返回含非法代理字符的文本
  → 被存入 messages 历史
  → 下一轮 chat 时发给 Anthropic SDK
  → SDK 的 json.dumps 尝试 encode()
  → 抛出 UnicodeEncodeError
  → llm.py 内部异常，未返回 result
  → main.py 中 result.error 那层根本抓不到
```

### 问题 2：内置工具异常未捕获

- `read_file()` / `write_file()` 直接 `open()` 而无 try/except
- 文件不存在或无权限时异常直接穿透 main.py 退出

---

## 修复方案

### 修复 1：剥离代理字符（预防）

**新增函数** `_strip_surrogates()`：
```python
import re

def _strip_surrogates(text: str) -> str:
    """移除 Unicode 非法代理码点（U+D800..U+DFFF）"""
    return re.sub(r'[\ud800-\udfff]', '', text)
```

**在消息写入历史时过滤**（三处）：

```python
# 1. 用户输入进历史
messages.append({"role": "user", "content": _strip_surrogates(user_input)})

# 2. Assistant 回复进历史（process_result）
messages.append({"role": "assistant", "content": _strip_surrogates(reply) if reply else reply})

# 3. Tool 结果进历史（process_result）
results[tc.id] = _strip_surrogates(t_result) if t_result else t_result
```

### 修复 2：文件操作工具异常处理

```python
def read_file(file_path: str) -> str:
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return f"文件不存在：{file_path}"
    except PermissionError:
        return f"无权限读取：{file_path}"

def write_file(file_path: str, content: str) -> str:
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"文件写入成功，路径：{file_path}"
    except PermissionError:
        return f"无权限写入：{file_path}"
    except OSError as e:
        return f"写入失败：{e}"
```

### 修复 3：API 层异常拦截（止血）

在两处 `llm.llm_chat()` 调用外层包 try/except，确保异常不穿透：

```python
while True:
    try:
        result = llm.llm_chat(messages, tools=TOOLS)
    except UnicodeEncodeError as e:
        err = e
        hint = _api_error_hint(str(err))
        print(f"Agent：❌ {type(err).__name__}：{err}")
        print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
        if hint:
            print(f"Agent：💡 {hint}")
        print("Agent：回到交互界面，请重试。")
        messages = messages[:turn_start_len]  # 回滚本轮状态
        break
    if result.error is not None:
        # 原有逻辑继续...
```

> 关键：`UnicodeEncodeError` 在 `llm.llm_chat()` 内部（Anthropic SDK 的 `json.dumps` 阶段）抛出，`result.error` 判断不到，必须在外层捕获。

### 修复 4：堆坠信息输出（调试辅助）

新增 `import traceback`，在所有错误处理路径打印完整堆坠：

```python
print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
```

---

## 三道防线总结

| 层级 | 手段 | 目的 |
|------|------|------|
| **预防层** | `_strip_surrogates()` 过滤所有写入历史的消息 | 根本去除脏数据，API 请求绝不带非法字符 |
| **止血层** | `try/except UnicodeEncodeError` 包裹 `llm.llm_chat()` | 即使预防漏网，也保证不崩，能退回交互界面 |
| **工具层** | `read_file` / `write_file` 加 try/except | 文件操作异常不穿透，工具返回错误信息字符串 |

---

## 修改的文件

- `/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/main.py`

### 改动点汇总

| # | 位置 | 改动 |
|---|------|------|
| 1 | 顶部 import | 新增 `import traceback` |
| 2 | 新增函数 | `_strip_surrogates()` |
| 3 | `read_file()` | 加 FileNotFoundError / PermissionError 处理 |
| 4 | `write_file()` | 加 PermissionError / OSError 处理 |
| 5 | `process_result` assistant 分支 | `_strip_surrogates(reply)` |
| 6 | `process_result` tool 结果 | `_strip_surrogates(t_result)` |
| 7 | `chat_loop` 中的 `llm.llm_chat()` | 包 try/except UnicodeEncodeError |
| 8 | `args.prompt` 分支中的 `llm.llm_chat()` | 包 try/except UnicodeEncodeError |
| 9 | 两处错误处理 | 追加 traceback 打印 |

---

## 后续建议

1. **在 `llm.py` 的 API 请求入口增加一次历史消息过滤**，从根本上保证发出去的每条消息都不含代理字符
2. **考虑在 `_strip_surrogates` 中同时替换控制字符**（U+0000..U+001F），避免其他潜在 Unicode 问题
3. **增加单元测试**：用包含 surrogate 的 mock 消息验证过滤是否生效
