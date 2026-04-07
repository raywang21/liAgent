# liAgent 自主循环执行方案

## 需求背景

让 liAgent 能够自动执行 PRD 中的用户故事，无需人工干预依次完成：
1. 阅读 `prd.json` 和 `progress.txt`
2. 选择优先级最高且 `passes: false` 的用户故事
3. 实现该故事
4. 运行质量检查（typecheck、lint、test）
5. Git 提交（格式：`feat: [Story ID] - [Story Title]`）
6. 更新 `prd.json`（`passes` → `true`）和 `progress.txt`
7. 重复直到所有故事完成

---

## 方案对比

### 方案 1：单次 Prompt 驱动（不推荐）

通过 `--prompt` 传入完整工作指令，依赖 LLM 自觉重复步骤 3-8。

**致命问题**：LLM 不会「保证输出某个标记再停」，可能在任意步骤中止，无法恢复。

| 关键缺陷 | 说明 |
|---------|------|
| 标记协议不可靠 | `[[NEXT_STORY]]` 只是 prompt 指令，LLM 可能直接给出普通回复然后结束 |
| 单轮执行不完整 | LLM 可能只描述「会做什么」而不真正调用工具 |
| 无错误恢复 | 一旦中止，流程断掉，无法从断点继续 |

**结论**：适合快速验证，不适合生产环境。

---

### 方案 1b：Prompt 埋标记 + 检测循环（改进版）

虽然标记协议本质上不可靠，但可以通过**更精确的 prompt 设计**提高成功率。

#### 标记协议设计

在 prompt 中明确要求 LLM 在特定时机输出特定标记：

```
## 你的任务

按以下步骤工作，完成后进入下一步：

STEP 1: 阅读 prd.json，了解所有用户故事
STEP 2: 选择优先级最高且 passes=false 的故事
STEP 3: 实现该故事（调用 read_file、write_file、shell_exec 等工具）
STEP 4: 运行质量检查（调用 shell_exec 执行 lint/typecheck/test）
STEP 5: Git 提交（调用 shell_exec 执行 git add / git commit）
STEP 6: 更新 prd.json（将对应故事的 passes 改为 true）和 progress.txt

## 停止规则（非常重要，必须严格遵守）

完成 STEP 6 后，不要输出任何解释性文字，直接输出以下两个标记之一：

- 如果 prd.json 中还有 passes=false 的故事 → 输出 exactly：`[[NEXT_STORY]]`
- 如果所有故事都已完成（passes=true）→ 输出 exactly：`[[ALL_DONE]]`

不要输出其他任何内容。格式错误将导致流程中断。
```

#### 调用层检测逻辑

```python
reply = llm_call(prompt)

if "[[NEXT_STORY]]" in reply:
    # 去除标记，保留其他可能有用的文字
    actual_reply = reply.replace("[[NEXT_STORY]]", "").strip()
    # 继续下一轮
    continue
elif "[[ALL_DONE]]" in reply:
    actual_reply = reply.replace("[[ALL_DONE]]", "").strip()
    print("全部完成")
    break
else:
    # 没有检测到标记，按失败处理（重试或跳过）
    print(f"未检测到终止标记，当作未完成处理：{reply[:100]}")
    handle_failure()
```

#### 标记协议的成功率提升技巧

| 技巧 | 说明 |
|------|------|
| **明确「不要解释」** | `[[NEXT_STORY]]` 前后禁止输出任何其他文字，LLM 更倾向于直接输出标记 |
| **给出格式示例** | 展示正确格式：`例子：[[NEXT_STORY]]` |
| **解释标记含义** | 告知 LLM 这个标记是用来驱动程序继续的，不是普通对话 |
| **设置「无标记 = 失败」预期** | Python 层检测不到标记就重试，降低单次失败的损失 |
| **限制回复长度** | prompt 里加 `你的回复应该很短，只包含必要的工具调用结果和标记` |

#### 残存风险

即使做了以上设计，LLM 仍可能在**任意步骤**突然给出一个「总结性回复」然后停止，而不是输出 `[[NEXT_STORY]]`。这是由 LLM 的本质决定的——它不是程序，不会严格遵守任何确定性协议。

因此标记协议**只能提高成功率，不能保证可靠性**。生产环境仍推荐方案 3。

---

### 方案 2：工具循环（改善方案）

给 liAgent 添加 `continue_agent` 工具：

```python
def continue_agent(args=None) -> str:
    """再次调用 LLM 继续执行"""
    return "AGENT_CONTINUE"
```

LLM 每次回复完毕调用此工具，程序重新发起一轮对话。

**问题**：仍依赖 LLM 自觉决定「什么时候继续」，不可控。

---

### 方案 3：Orchestrator 控制循环（推荐）

由 Python 层控制循环逻辑，LLM 只负责「决策」和「实现」。

**核心原则**：Python 检查状态，不信 LLM 的口头描述。

```python
while True:
    story = select_next_story()  # Python 读 prd.json
    if not story:
        break  # 全部完成

    # 通知 LLM 执行
    llm_call(f"实现 story {story['id']}: {story['title']}")

    # Python 检查：passes 变 true 了吗？
    prd = json.load(open("prd.json"))
    done = any(s["id"] == story["id"] and s.get("passes") for s in prd["user_stories"])

    if not done:
        # 没完成，继续重试同一 story
        continue
```

**优势**：

| 特性 | 说明 |
|------|------|
| 确定性控制 | 循环由 Python 驱动，不依赖 LLM 自觉 |
| 容错性强 | LLM 中途停止？Python 检查状态后重试 |
| 幂等安全 | 同一 story 可以多次调用，直到 passes 更新成功 |
| 状态驱动 | 以 prd.json 的实际状态为准，而非 LLM 的口头总结 |

---

## 推荐实现路径

1. 在 `main.py` 新增 `--auto` 参数
2. 实现 `run_autonomous_mode()` 函数：
   - 读取 `prd.json`
   - 按优先级排序选择待执行 story
   - 单轮调用 LLM 执行实现
   - 检查 `passes` 字段判断是否完成
   - 完成则更新 `prd.json` 和 `progress.txt`，继续下一个
   - 未完成则重试（最多 N 次后跳过并记录）
3. Git 提交由 `shell_exec` 工具完成
4. 质量检查由 `shell_exec` 调用 typecheck/lint/test

---

## 关键设计原则

> **LLM 不可靠没关系，Python 兜底。**

无论 LLM 在哪一步中止，orchestrator 都能通过状态检查发现并重试，最终把所有 story 跑完。
