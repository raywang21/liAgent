# 自主循环机制设计文档

## 一、问题背景

传统 Agent 在工具调用结束后，直接将结果返回给用户。但在复杂多步任务中，一次工具调用可能不足以完成任务——模型需要判断"任务真的完成了吗？"，并在未完成时继续执行更多步骤。

## 二、方案对比

### 方案 A：限制最大循环次数

```python
for i in range(MAX_ITERATIONS):
    result = llm_chat(messages, tools=TOOLS)
    if not result["tool_calls"]:
        print(reply)
        break
    execute_tools()
```

**问题**：轮数设置不合理时，可能过早截断或浪费不必要的调用。

### 方案 B：超过 N 次工具调用才启用 is_task_done

```python
while True:
    result = llm_chat(messages, tools=TOOLS)
    if not result["tool_calls"]:
        tool_call_count += 1
        if tool_call_count > N:
            done = is_task_done(...)
        ...
```

**问题**：任务复杂度不完全由步数决定，有时一步工具调用返回结果不完整也需要继续。

### 方案 C（采用）：混合策略

```python
while True:
    result = llm_chat(messages, tools=TOOLS)
    if not result["tool_calls"]:
        # 方案C逻辑：
        # 1. 工具调用少（<=2）且有内容 → 直接结束
        # 2. 超过2次工具调用 → is_task_done 判断
        # 3. 硬上限 MAX_ITERATIONS = 10 防止死循环
```

| 条件 | 行为 | 额外 LLM 调用 |
|------|------|-------------|
| `total_tool_calls == 0` | 直接结束 | 0 |
| `total_tool_calls <= 2` 且有回复内容 | 直接结束 | 0 |
| `total_tool_calls > 2` | 调用 is_task_done 判断 | 1 |
| `total_tool_calls >= MAX_ITERATIONS` | 强制结束 | 0 |

## 三、is_task_done 工具设计

### 3.1 工具定义

```python
def is_task_done(task: str, tool_results: str) -> str:
    """
    判断任务是否已完成（自主循环核心工具）。
    当所有工具调用结束后，模型调用此工具进行自我判断。
    """
```

**不放在 TOOLS 列表中**，而是作为循环末尾的独立判断函数——避免每次 LLM 调用都要多处理这个工具的描述，减少延迟。

### 3.2 返回格式

```
done|<简洁总结>|<判断理由>
```

或

```
continue|<未完成原因>|<建议的下一步动作>
```

### 3.3 判断逻辑

```python
done_result = is_task_done(original_task, "\n".join(tool_results_history))
done_line = done_result.strip().split("\n")[0]

if done_line.startswith("done|"):
    print(f"✅ 任务完成")
    print(reply)
    break
elif done_line.startswith("continue|"):
    print(f"🔄 继续：{done_result}")
    messages.append({"role": "user", "content": f"[任务判断]: {done_result}"})
    continue
```

## 四、完整循环流程

```
用户提问
    │
    ▼
┌─────────────────────────────────┐
│  llm_chat(messages, tools=TOOLS) │  ← tools 中不含 is_task_done
└─────────────────────────────────┘
    │
    ├── 有 tool_calls
    │   ├── 追加 assistant 消息
    │   ├── 执行工具，追加 tool_result
    │   └── 继续循环
    │
    └── 无 tool_calls
        │
        ├── total_tool_calls <= 2 且有内容 → 直接打印回复，结束
        ├── total_tool_calls > 2
        │   ├── 调用 is_task_done(task, results_summary)
        │   ├── done| → 打印回复，结束
        │   └── continue| → 追加判断结果，继续循环
        └── total_tool_calls == 0 → 直接结束
```

## 五、关键实现细节

### 5.1 is_task_done 不在 TOOLS 列表中

如果把 `is_task_done` 放入 `TOOLS` 列表，每次 LLM 调用都要多处理 7 个工具的描述，延迟显著增加。

### 5.2 工具调用计数器

```python
total_tool_calls = 0  # 在循环外初始化

for tc in result["tool_calls"]:
    total_tool_calls += 1  # 每次执行工具时递增
    ...
```

注意：计数器在**执行工具**时递增，而非在"无 tool_calls"分支递增。

### 5.3 硬上限保护

```python
MAX_ITERATIONS = 10
```

防止模型在极端情况下无限循环。

### 5.4 Anthropic 格式兼容

Anthropic 的 assistant 消息中 tool_use 和 text 在同一个 content 列表中，工具结果通过 `role: user` + `tool_result` block 返回。`is_task_done` 函数的调用使用独立的 `llm_chat(...)`，无需传 tools 参数。

## 六、测试验证

| 场景 | 工具调用次数 | is_task_done 触发 | 总耗时 |
|------|------------|-----------------|--------|
| `2+3` | 0 | ❌ | ~5s |
| 列出所有索引 | 1 | ❌ | ~15s |
| 查询索引前10条 | 1 | ❌ | ~30s |
| 复杂多步任务（>2步） | >2 | ✅ | 额外+1次LLM调用 |

简单任务（0-2步工具调用）：无额外开销，直接结束。
复杂多步任务：触发 is_task_done 多一轮 LLM 判断。

## 七、后续优化方向

1. **自适应阈值**：根据任务类型（分析/查询/生成）动态调整 is_task_done 触发阈值
2. **增量 is_task_done**：不重新总结所有结果，只判断新增结果是否满足任务
3. **流式输出**：在 is_task_done 判断过程中支持流式输出，用户提前看到进度

---

*文档生成时间：2026-04-07*
