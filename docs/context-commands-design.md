# 上下文管理命令设计文档

## 一、目标

在 liAgent 交互模式（`chat_loop`）中新增三个上下文管理命令，实现上下文状态的查看、保存、加载功能。

---

## 二、核心数据结构

保存/加载以 **JSON 文件** 为载体，格式如下：

```json
{
  "saved_at": "2026-04-07 10:30:00",
  "description": "手动保存的对话上下文",
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ]
}
```

---

## 三、命令设计

### 3.1 `/context` — 查看当前上下文

**功能**：显示当前 `messages` 的简要摘要，不触发 LLM 调用。

**显示内容**：

| 信息项 | 内容 |
|--------|------|
| 消息数量 | `N 条消息（X 条 user, Y 条 assistant, Z 条 system）` |
| 总字符数 | `JSON 总长: XXXX chars` |
| 消息预览 | 每条消息显示 `role` + 内容前 80 字符 |

**示例输出**：

```
=== 当前上下文摘要 ===
消息数：5 条（2 user, 2 assistant, 1 system）
总字符数：1,234 chars

[0] system: "你是 liAgent..."
[1] user: "请计算2+3"
[2] assistant: "2 + 3 = 5"
[3] user: "列出所有索引"
[4] assistant: "您的OpenSearch集群中共有 78 个索引..."
```

---

### 3.2 `/savecontext [filepath]` — 保存上下文到文件

**参数**：`filepath`（可选）

- 有参数：以参数为文件名保存
- 无参数：自动生成 `context_YYYYMMDD_HHMMSS.json`

**行为**：
1. 将当前 `messages` 序列化为 JSON（含 `saved_at`、`description` 元信息）
2. 写入指定文件（覆盖已有文件时直接覆盖）
3. 打印保存结果（消息条数、字符数）

**示例**：

```
> /savecontext my_session.json
✅ 已保存 5 条消息到 my_session.json（1,234 chars）

> /savecontext
✅ 已保存 5 条消息到 context_20260407_103500.json（1,234 chars）
```

---

### 3.3 `/loadcontext <filepath>` — 从文件加载上下文

**参数**：`filepath`（必填）

**行为**：
1. 从文件读取 JSON
2. **完全替换**当前 `messages`（不是追加，是覆盖）
3. 按原样加载，不做任何自动补充
4. 打印加载结果（消息条数），**不触发 LLM 续写**
5. 等待用户下一条指令

**加载后示例**：

```
> /loadcontext my_session.json
✅ 已加载 5 条消息（覆盖当前上下文）
[已补充 SOUL.md system 消息]
>>> 请继续输入指令：
```

---

## 四、实现位置

在 `chat_loop()` 的命令处理块中，与现有 `/quit`、`/compact`、`/clear` 平级：

```python
while True:
    user_input = input("\n你：").strip()
    if not user_input:
        continue

    # ---- 现有命令 ----
    if user_input == "/quit":
        print("Agent：再见！")
        break
    if user_input == "/compact":
        messages = compact_context(messages)
        print("Agent：上下文压缩完成！")
        continue
    if user_input == "/clear":
        # ... /clear 逻辑
        continue

    # ---- 新增命令 ----
    if user_input.startswith("/context"):
        filepath = user_input.split(" ", 1)[1].strip() if " " in user_input else None
        cmd_context(messages)
        continue
    if user_input.startswith("/savecontext"):
        filepath = user_input.split(" ", 1)[1].strip() or None
        cmd_savecontext(messages, filepath)
        continue
    if user_input.startswith("/loadcontext"):
        filepath = user_input.split(" ", 1)[1].strip()
        messages = cmd_loadcontext(filepath)
        continue
```

### 辅助函数签名

```python
def cmd_context(messages: list):
    """打印 messages 摘要，不修改任何状态"""

def cmd_savecontext(messages: list, filepath: str = None) -> str:
    """保存 messages 到文件，返回实际保存的路径"""
    # 无 filepath 时：context_<timestamp>.json

def cmd_loadcontext(filepath: str) -> list:
    """从 JSON 文件加载 messages，按原样加载，不做任何自动补充"""
    # 返回新的 messages 列表（供 chat_loop 赋值）
```

---

## 五、设计要点

| 要点 | 说明 |
|------|------|
| `/context` 不触发 LLM | 只读统计，零成本 |
| `/loadcontext` 为覆盖而非追加 | 语义清晰：`load` = 替换当前状态 |
| SOUL.md 自动补充 | 加载的文件若缺 system 消息，自动补入，避免人设丢失 |
| 加载后不自动续写 | 等用户指令，防止误操作 |
| JSON 格式 | 与 `messages` 数据结构天然对齐，支持工具调用记录序列化 |
| 文件路径无参数时自动生成 | 用时间戳命名，避免手动冲突 |

---

## 六、边界情况处理

| 情况 | 处理方式 |
|------|---------|
| `/savecontext` 文件写入失败（如无权限） | 打印错误信息，不中断对话 |
| `/loadcontext` 文件不存在 | 打印错误信息，不修改当前 messages |
| `/loadcontext` 文件格式非法（非 JSON） | 打印错误信息，不修改当前 messages |
| `/loadcontext` 加载的文件已有 system 消息 | 原样保留 |
| `/loadcontext` 加载的文件无 system 消息 | 原样加载，不自动补充 |
| `/context` 消息为空 | 打印"上下文为空，当前无消息" |
| 连续执行两次 `/loadcontext` | 第二次覆盖第一次加载的内容，正常工作 |

---

## 七、扩展方向（暂不实现）

| 命令 | 说明 |
|------|------|
| `\appendcontext <filepath>` | 将文件中的消息追加到当前上下文，而非覆盖 |
| `\diffcontext <filepath>` | 对比当前上下文与文件的差异（哪些消息变了/多了/少了） |
| 自动保存 | 对话过程中定时（如每 N 轮）自动 `/savecontext`，防止意外丢数据 |
| 上下文加密 | 保存时用密码加密，加载时输入密码解密（敏感对话场景） |

---

---

## 八、自动上下文压缩机制

`compact_context` 在以下时机自动触发：

| 场景 | 是否触发 | 说明 |
|------|---------|------|
| `chat_loop` 交互模式 | ✅ 每次发消息前 | 仅当 history > 100 chars 时真正压缩 |
| `-p` 单次模式 | ❌ 不压缩 | 无累积，不必要 |
| 手动 `/compact` | ✅ 用户主动 | 强制压缩 |

**触发条件**：history（排除 system 消息）序列化后 `> 100` 字符时，才调用 LLM 生成摘要；不超过则直接原样返回，零成本。

```python
history_json = json.dumps(history, ensure_ascii=False)
if len(history_json) <= 100:
    return system_msgs + history  # 不足100字，直接返回，不调用 LLM
```

**system 消息永不被压缩**：`compact_context` 分离 system_msgs 和 history，只压缩后者，system 消息始终保持在 messages 首位。

---

*文档生成时间：2026-04-07*
