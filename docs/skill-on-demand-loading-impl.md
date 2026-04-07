# 按需加载改造指南（方案一）

## 目标

改造 liAgent 的 Skill 系统，实现「轻量注册 + 按需读取」：

- **注册时**：只把 `name` + `description` 放入 tool description，上下文极小
- **需要时**：LLM 主动调用 `read_file` 读取完整 SKILL.md
- **不改**：已有 `read_file` 工具，无需新增

---

## 改动概览

| 位置 | 改动内容 |
|------|---------|
| `parse_skill_md()` | 不变 |
| `load_skills()` | 不变 |
| `register_skill_tools()` | **改这里**：description 只放 name + description + read_file 路径提示 |
| `skill_invoke()` | 不变 |
| SOUL.md / SKILL.md | 不变 |

---

## 核心改动：`register_skill_tools()`

### 改动前（旧逻辑）

```python
full_description = f"{meta['description']}\n\n{meta['body'][:2000]}"
```

所有 skill 的完整 body 都塞进 tool description，每次调用都带一大串上下文。

### 改动后（新逻辑）

```python
# 轻量级 tool description
read_file_hint = f"如需完整使用说明，请调用 read_file 工具读取：{{\"file_path\": \"skills/{entry}/SKILL.md\"}}"
full_description = f"{meta['description']}\n\n{read_file_hint}"
```

只保留描述 + 一个提示，initial context 大幅缩小。

---

## 具体代码改动

### 找到 `register_skill_tools()` 函数，修改 tool description 部分

```python
# 原代码（约第 150 行附近）
full_description = f"{meta['description']}\n\n{meta['body'][:2000]}"

# 改为：
read_file_hint = (
    f"如需完整使用说明（包括命令示例、参数说明等），"
    f"请调用 read_file 工具读取：{{\"file_path\": \"skills/{entry}/SKILL.md\"}}"
)
full_description = f"{meta['description']}\n\n{read_file_hint}"
```

### 可选：精简 tool 参数，移除 body 截断逻辑

```python
# 原代码
params = {
    "type": "object",
    "properties": {
        "args": {
            "type": "string",
            "description": (
                "Skill arguments as a single string. "
                "IMPORTANT: include all flags and options — "
                "pass the exact arguments the helper script expects. "
                "Examples: "
                "'--action list-indices', "
                "'--action search --index myindex --query \"{\\\"match_all\\\":{}}\"'"
            )
        }
    },
    "required": ["args"]
}

# 保持不变（这个 args 参数设计仍然合理）
```

---

## 验证方式

### 1. 检查注册输出

启动 `python main.py`，观察：

```
✅ Loaded skill: opensearch
✅ Loaded skill: calc
```

### 2. 检查 tool description 是否变小

```python
# 在 register_skill_tools() 末尾加一行调试：
for t in TOOLS:
    if t["function"]["name"].startswith("skill_"):
        print(f"  {t['function']['name']}: {len(t['function']['description'])} chars")
```

改造前：每个 skill 约 2000+ chars
改造后：每个 skill 约 300-500 chars

### 3. 模拟 LLM 读取完整 SKILL.md

```bash
python main.py --prompt "帮我查一下 opensearch 有哪些索引，用 --action list-indices"
```

正常情况下 LLM 应该：
1. 看到 tool description 里的 `read_file` 提示
2. 调用 `read_file("skills/opensearch-skill/SKILL.md")`
3. 读到完整命令示例
4. 正确调用 `skill_opensearch(args="--action list-indices")`

---

## LLM 侧的配合

改动对 LLM 是透明的，只要 tool description 里有 `read_file` 路径提示，LLM 会自然地主动读取。

可以给 LLM 一个 system prompt（放在 SOUL.md 里）：

```markdown
## Skill 使用约定

当你看到某个 skill tool 的 description 里提到「调用 read_file 读取」时，
意味着你需要先读取完整 SKILL.md 了解详细用法，再决定如何调用该 skill。
```

---

## 改动对照表

```diff
- full_description = f"{meta['description']}\n\n{meta['body'][:2000]}"
+ read_file_hint = (
+     f"如需完整使用说明（包括命令示例、参数说明等），"
+     f"请调用 read_file 工具读取：{{\"file_path\": \"skills/{entry}/SKILL.md\"}}"
+ )
+ full_description = f"{meta['description']}\n\n{read_file_hint}"
```

一行替换，轻松搞定。

---

## FAQ

**Q: 这样 LLM 会不会不知道完整 SKILL.md 里的命令格式？**

A: 不会。LLM 在第一次调用该 skill 时会「觉得不够清楚」，然后主动调用 `read_file` 读取。如果模型足够智能，它会在需要时读取；如果模型不够智能，可以加一条 system prompt 引导它：「调用 skill 工具前，先 `read_file` 查看完整 SKILL.md」。

**Q: 需不需要改 `skill_invoke()`？**

A: 不需要，`skill_invoke()` 只负责执行脚本，与 context 加载策略无关。

**Q: 对话历史里的 SKILL.md 内容会被 compact 压缩掉吗？**

A: 如果 SKILL.md 是通过 `read_file` 工具调用返回的，它会存在 messages 历史里。compact 时如果被压缩掉，LLM 下次会用的时候需要重新读取。这是预期行为——按需加载，不占用永久 context。

**Q: 原来嵌入 body[:2000] 的方案还能用吗？**

A: 能，但没必要。新方案更轻量、更灵活。body[:2000] 的方案可以作为 fallback（当 read_file 失败时）。

---

## 下一步

1. 修改 `register_skill_tools()` 的 description 生成逻辑
2. 测试验证 tool description 变小
3. 实际调用 skill，确认 LLM 能通过 `read_file` 获取完整内容
4. （可选）更新 SOUL.md 加一条 skill 使用约定
