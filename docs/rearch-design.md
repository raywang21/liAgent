# liAgent 重构设计文档

> 日期：2026-04-17
> 目标：将单体 `main.py` 解耦为模块化架构，支持 onepass 和 ReAct 两种调用模式

---

## 文件结构

```
liAgent/
    main.py            # 重构后：交互模式入口，调用 llm_adapter + tools
    llm_adapter.py     # LLM API 调用封装（从 main.py 提取）
    tools.py           # 工具注册表 + skill_invoke（从 main.py 提取）
    onepass.py         # 入口1：单次执行模式，调用 llm_adapter + tools
    react.py           # 入口2：ReAct 显式推理循环
```

---

## 模块职责

### `llm_adapter.py`

从 main.py 提取，职责：

| 函数/变量 | 说明 |
|-----------|------|
| `llm_chat(messages, tools)` | 调用 LLM API，返回 `NormalizedResult` |
| `LLM_PROVIDER()` | 当前 Provider 名称 |
| `LLM_MODEL()` | 当前模型名称 |
| `LLM_TIMEOUT()` | 超时时间（秒） |
| `make_system_message(soul_path)` | 构建 system message dict |
| `get_llm_adapter()` | 获取当前 adapter 实例 |
| `_api_error_hint(err_str)` | 根据错误返回友好提示 |

`NormalizedResult` 结构：

```python
class NormalizedResult:
    content: str | None     # LLM 返回的文本
    tool_calls: list | None # 工具调用列表（通常为 None 或长度=1）
    error: Exception | None
```

---

### `tools.py`

从 main.py 提取，职责：

| 函数/变量 | 说明 |
|-----------|------|
| `TOOLS` | 工具定义列表（list of dict，符合 OpenAI tools 格式） |
| `TOOL_MAP` | 工具名 → 函数对象的映射 |
| `skill_invoke(skill_name, args, kwargs)` | 执行某个 skill |
| `load_skills()` | 扫描 skills/ 目录，加载所有 skill |
| `register_skill_tools()` | 将 skill 注册为 TOOLS 中的工具 |
| `compact_context(messages, force)` | 上下文压缩 |
| `parse_skill_md(path)` | 解析 SKILL.md 的 frontmatter |

内置工具（从 main.py 提取）：

- `read_file`
- `write_file`
- `edit_file`
- `shell_exec`
- `save_long_memory`
- `query_long_memory`

---

## 入口详解

### `onepass.py`

直接循环模式，等价于现有 `python main.py --prompt "..."` 逻辑。

```python
def main():
    parser.add_argument("-p", "--prompt", required=True)
    parser.add_argument("--savecontext")
    parser.add_argument("--loadcontext")
    parser.add_argument("--soul", "-s")
    parser.add_argument("--env", "-e")
    parser.add_argument("--compact", action="store_true")
    args = parser.parse_args()

    # 1. 初始化消息
    messages = _load_context(args.loadcontext)
    messages.append(make_system_message(args.soul))
    messages.append({"role": "user", "content": args.prompt})

    if args.compact:
        messages = compact_context(messages, force=True)

    # 2. Agent 循环
    while True:
        result = llm.llm_chat(messages, tools=TOOLS)
        if result.error:
            _handle_error(result.error)
            break
        if not result.tool_calls:
            print(result.content)
            break
        execute_tools(messages, result.tool_calls, TOOL_MAP)

    # 3. 保存上下文
    if args.savecontext:
        _save_context(messages, args.savecontext)
```

### `react.py`

ReAct 显式推理循环，外层循环每轮由 LLM 产出 `Thought / Action / Final Answer`。

#### ReAct 专用 System Prompt

```python
def make_react_system_message() -> dict:
    return {
        "role": "system",
        "content": """你是一个 ReAct Agent。每次回复必须严格遵循以下格式：

Thought: <分析当前情况，决定下一步行动>
Action: <工具名>__<工具参数JSON>
Observation: <等待工具执行结果，此处留空>

...（上述格式循环，直到可以给出最终回答）...

Final Answer: <最终回答>

规则：
- Thought 必须分析当前状态，不能省略
- Action 格式为 工具名__参数JSON，参数必须是合法 JSON
- 每轮只能执行一个 Action
- 当你有足够信息回答用户问题时，输出 Final Answer"""
    }
```

#### 解析正则

```python
import re

THOUGHT_RE = re.compile(r'^Thought:\s*(.+)$', re.MULTILINE)
ACTION_RE  = re.compile(r'^Action:\s*(\w+)(?:__(\{.+\}))?$', re.MULTILINE)
FINAL_RE   = re.compile(r'^Final Answer:\s*(.+)$', re.MULTILINE)
```

#### ReAct 循环

```python
def main():
    parser.add_argument("-p", "--prompt", required=True)
    parser.add_argument("--max-steps", type=int, default=15)
    parser.add_argument("--savecontext")
    args = parser.parse_args()

    messages = [
        make_react_system_message(),
        {"role": "user", "content": args.prompt}
    ]

    for step in range(args.max_steps):
        result = llm.llm_chat(messages, tools=TOOLS)
        if result.error:
            print(f"❌ {result.error}")
            break
        if not result.tool_calls:
            # LLM 直接回复（无工具调用），视为 Final Answer
            print(result.content)
            break

        reply = result.content or ""

        # 解析 ReAct 格式
        thought_m = THOUGHT_RE.search(reply)
        action_m  = ACTION_RE.search(reply)
        final_m   = FINAL_RE.search(reply)

        if thought_m:
            print(f"[Step {step+1}] Thought: {thought_m.group(1)}")

        if final_m:
            print(f"\n✅ Final Answer: {final_m.group(1)}")
            break

        if action_m:
            tool_name  = action_m.group(1)
            tool_args  = action_m.group(2)  # JSON string or None
            args_dict  = json.loads(tool_args) if tool_args else {}
            print(f"[Step {step+1}] Action: {tool_name}({args_dict})")

            if tool_name not in TOOL_MAP:
                tool_result = f"❌ 未知工具: {tool_name}"
            else:
                tool_result = TOOL_MAP[tool_name](**args_dict)

            print(f"[Step {step+1}] Observation: {str(tool_result)[:100]}...")
            messages.append({"role": "tool", "content": str(tool_result)})
        else:
            # 无 Action 格式但有 tool_calls（降级为直接执行）
            execute_tools(messages, result.tool_calls, TOOL_MAP)

    if args.savecontext:
        _save_context(messages, args.savecontext)
```

---

## 共用工具函数

### `execute_tools`

位于 `agent_core.py`（或直接内联在 onepass.py / react.py 中），被两入口共用。

```python
def execute_tools(messages: list, tool_calls: list, tool_map: dict):
    """执行工具调用，追加结果到 messages。"""
    adapter = llm.get_llm_adapter()
    results = {}
    for tc in tool_calls:
        args = adapter.normalize_tool_args(tc)
        print(f"[tool] {tc.name}: {args}")
        r = tool_map[tc.name](**args)
        print(f"[tool result] {str(r)[:200]}")
        results[tc.id] = _strip_surrogates(r) if r else r
    adapter.append_tool_results(messages, tool_calls, results)
```

---

## onepass vs react 核心对比

| | onepass | react |
|--|---------|-------|
| LLM 调用方式 | 隐式循环（直到无 tool_calls） | 显式每轮解析 Action |
| System Prompt | 普通（SOUL.md） | ReAct 格式指令 |
| 工具执行 | `execute_tools()` 自动执行 | 解析后按 Action 执行 |
| 适用场景 | 简单问答、快速任务 | 需要多步推理的任务 |
| 透明度 | 低（调用方无感知） | 高（每步 Thought 可观察） |

**两者底层共用同一套 LLM 调用 + 工具执行逻辑，区别仅在于：**
1. System Prompt 不同
2. react.py 多了 ReAct 格式解析层

---

## 迁移步骤

```
Step 1: 提取 llm_adapter.py
        - 从 main.py 移动 llm 相关代码
        - 验证 import 正常，API 接口不变

Step 2: 提取 tools.py
        - 从 main.py 移动 TOOLS / TOOL_MAP / skill_invoke
        - 验证 --list-skills 行为一致

Step 3: 重构 main.py
        - 改为 import llm_adapter + tools，移除 inline 代码
        - 保留 chat_loop() 交互逻辑
        - 验证重构后行为与原 main.py 完全一致

Step 4: 新建 onepass.py
        - 调用 llm_adapter + tools
        - 对比 python main.py --prompt "..." vs python onepass.py -p "..."
        - 确保输出完全一致

Step 5: 新建 react.py
        - 实现 ReAct 循环 + 解析
        - 用简单用例验证 Thought/Action/Observation 格式正确
```

---

## 关于 Agent 推理模式的讨论结论

> 日期：2026-04-17

### 背景

方案最初设想：引入 ReAct（Thought → Action → Observation 显式推理循环）作为 Agent 的核心推理模式，并额外考虑 Plan-and-Execute 模式。

### 三种模式的本质

| 模式 | 本质 |
|------|------|
| **onepass** | LLM 驱动，自动决定下一步执行什么工具 |
| **ReAct** | onepass + 把 Thought/Action 格式显式暴露给用户（可见推理过程） |
| **Plan-and-Execute** | onepass + 要求 LLM 先输出一个"计划"再执行（可提前审核计划） |

**结论：onepass 是底层机制，ReAct 和 Plan-and-Execute 是 onepass 的不同"展示层"。**

### ReAct 的真正价值

ReAct 的核心价值在于**"推理过程可见性"**，而非能力增强。在 onepass 模式下，LLM 内部已经能自动处理多步工具链（如"查地址 → 查天气"），用户直接拿到最终答案，全程无感。

```
onepass 模式：
用户：查北京天气
LLM 内部：location_tool → weather_tool → 返回结果
用户只看到：天气晴，26°C
```

ReAct 真正有优势的场景：
- 人工审核中间步骤（每一步 Thought 可见）
- 多路径探索（同时查A和B再对比）
- 推理过程调试（模型想错了，能看到卡在哪一步）

### Plan-and-Execute：onepass 天然支持

Plan-and-Execute 的"先规划再执行"在 onepass 下同样可以实现：

```
Step 1: LLM 输出"我将分3步：1)... 2)... 3)..."
Step 2: 执行第一步
Step 3: 执行第二步
Step 4: 执行第三步，汇总结果
```

**onepass 的循环不关心"计划"是谁生成的、是对内还是对外的**。它只负责：LLM 说做什么工具，就执行什么工具。

### 最终决策

```
当前实现：main.py（交互）+ onepass.py（单次执行）
暂缓：react.py（ReAct 入口）、plan.py（Plan-and-Execute 入口）

理由：
1. onepass 是核心底层机制，支持所有推理模式
2. 除非真正遇到需要"观察模型推理过程"的场景，
   否则 ReAct 是过度设计
3. Plan-and-Execute 可由 LLM 内部自发完成，无需额外架构
```

---

## 不再需要的代码

由于 onepass 和 react 都直接调用 `llm.llm_chat()` + `execute_tools()`，**不需要 `run_agent()` 函数**。

原 `main.py` 中的 `chat_loop()` 将被以下逻辑替代：
- `onepass.py` → 直接 while 循环（无 ReAct 解析）
- `react.py` → while 循环 + ReAct 格式解析

---

## 附录：完整调用层次图

```
用户
  │
  ├── python main.py
  │       │
  │       ├── make_system_message()       ← llm_adapter
  │       ├── llm.llm_chat()              ← llm_adapter
  │       ├── execute_tools()             ← 共用
  │       │       └── TOOL_MAP[name]()     ← tools.py
  │       └── chat_loop()                 ← main.py（交互循环）
  │
  ├── python onepass.py -p "..."
  │       │
  │       ├── make_system_message()       ← llm_adapter
  │       ├── llm.llm_chat()              ← llm_adapter
  │       ├── execute_tools()             ← 共用
  │       │       └── TOOL_MAP[name]()     ← tools.py
  │       └── compact_context()           ← tools.py
  │
  └── python react.py -p "..."
          │
          ├── make_react_system_message()  ← react.py
          ├── llm.llm_chat()              ← llm_adapter
          ├── ACTION_RE / THOUGHT_RE 解析 ← react.py
          └── TOOL_MAP[name]()             ← tools.py
```

**三个入口共用 `llm_adapter.py` 和 `tools.py`，无重复代码。**
