# liAgent 提示词与上下文机制详解

> 生成时间：2026-04-13
> 参与讨论：Ray 与 不二

---

## 一、消息角色与去向总览

在 liAgent（基于 OpenAI-compatible API）中，所有内容最终都进入 `messages` 数组或作为 API 请求的顶层参数。以下是完整的分类：

| 内容 | 消息角色 | 是否在 messages 里 | 备注 |
|------|---------|-------------------|------|
| SOUL.md | `role: system` | ✅ 是 | 系统人设，始终保留 |
| 用户输入 | `role: user` | ✅ 是 | 用户原始提问 |
| LLM 回复 | `role: assistant` | ✅ 是 | LLM 的回答或工具调用决策 |
| 工具执行结果（含 Skill body） | `role: tool` | ✅ 是 | read_file 等工具的返回值 |
| Tool Definition | 无（API 顶层参数 `tools=`） | ❌ 否 | 独立于 messages，作为请求体平级参数 |
| Skill body（未读取时） | 无 | ❌ 否 | 不在任何地方，仅在 tool description 中有 hint |

---

## 二、Tool Definition 的定位

Tool Definition **不属于任何消息角色**，它是独立于 `messages` 的 API 请求顶层参数：

```python
response = client.chat.completions.create(
    model="xxx",
    messages=messages,    # system / user / assistant / tool 消息都在这里
    tools=TOOLS,         # ← 和 messages 平级，不在 messages 里
    tool_choice="auto"
)
```

实际 HTTP 请求体结构：

```json
{
  "model": "xxx",
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "..."}
  ],
  "tools": [                      // ← messages 外部的独立参数
    {
      "type": "function",
      "function": {
        "name": "read_file",
        "description": "读取本地文件内容",
        "parameters": {...}
      }
    }
  ]
}
```

**LLM 看到的是**：`messages`（对话历史）+ `tools`（可用工具列表），两者平级地参与请求。

---

## 三、Skill body 的加载机制

### 设计原则：按需加载，不预装

`load_skills()` 和 `register_skill_tools()` 的处理逻辑：

1. 解析每个 `SKILL.md`，只提取 frontmatter 的 `description` 字段
2. 将 skill 注册为 LLM 工具，tool definition 的 `description` 只包含：
   - frontmatter 的 description
   - 一个 hint：*"如需完整使用说明，请调用 read_file 工具读取：`skills/<name>/SKILL.md`"*
3. **Skill body（SKILL.md 正文）不预装进任何 message**

### 运行时读取流程

```
用户: "帮我用 opensearch 技能列出所有索引"
    ↓
LLM 决定调用 read_file 工具
    ↓
read_file("skills/opensearch/SKILL.md") 执行
    ↓
SKILL.md 内容作为字符串返回
    ↓
adapter.append_tool_results() → messages.append({
    "role": "tool",
    "tool_call_id": "xxx",
    "name": "read_file",
    "content": "<SKILL.md 全文>"      // ← Skill body 在这里
})
    ↓
下一轮 LLM 调用时，messages 包含完整内容
```

---

## 四、上下文窗口消耗

**所有在 `messages` 里的内容都算 token，都会占用 context window。**

包括：
- `role: system`
- `role: user`
- `role: assistant`
- `role: tool`（工具返回结果原封不动地存入）

Tool Definition 作为 `tools=` 参数也会消耗 token，但规模远小于 tool 结果。

### 按需加载的优点

- 不预装 → 每次对话开头不占 token，哪怕用不上该 skill
- 运行时读取 → 只有真正用到时才占 token

### 按需加载的代价

- 多轮对话中每次用到 skill 都会累加 token 消耗
- 读得越多，context 消耗越快

---

## 五、compact_context 压缩机制

当 history JSON 超过 context window 的 70%（默认）时，触发压缩：

```python
system_msgs = [m for m in messages if m.get("role") == "system"]
history = [m for m in messages if m.get("role") != "system"]  # user + assistant + tool 全部在一起
# ↓ 然后把整个 history 压缩成一条摘要
```

### 压缩前
```
system: SOUL.md
user: 帮我用 opensearch
assistant: 来读一下 SKILL.md
tool: <SKILL.md 5000字全文>      ← 重点压缩对象
assistant: 根据内容，执行了...
tool: <执行结果 2000字>
...
```

### 压缩后
```
system: SOUL.md
assistant: 【历史对话摘要】用户问 opensearch 技能用法，已读取 SKILL.md，执行了 list-indices 查询，返回了 XX 条索引...
```

### 压缩规则

| 内容 | 是否被压缩 |
|------|-----------|
| system 消息（SOUL.md） | ❌ 不压缩，始终保留 |
| user 消息 | ✅ 压缩，细节丢失，只留核心意图 |
| assistant 消息 | ✅ 压缩 |
| tool 消息（Skill body、执行结果等） | ✅ 压缩，重点压缩对象 |
| compact 结果 | ✅ 压缩为单条摘要消息 |

---

## 六、设计决策总结

1. **Skill body 不预装进 system message** → 省 context，按需读取
2. **Tool Definition 不在 messages 里** → 独立 API 参数，不走消息历史
3. **Tool 结果（role: tool）会占用 context** → 累加机制，长对话会触发压缩
4. **压缩机制保护 context window** → system 保留，history 压缩为摘要

---

*文档版本：v1.0*
