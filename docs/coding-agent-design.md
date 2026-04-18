# liAgent Coding Agent 设计方案

> 日期：2026-04-17（2026-04-18 第二版修订）
> 目标：给定一个 Task，由 Generator 编写代码，Evaluator 测试，失败则循环改进，直到 PASS

---

## 背景与定位

本文档是**层次化代码生产线**的一部分：

```
PRD → Feature Spec → Task List → Task（输入）→ Generator → Evaluator
```

**Task 是输入，不是内部状态。** Task 来自层次化生产线的上游（Human 选择 + LLM 分解），本模块只负责：**拿到一个 Task，执行它，通过 Evaluator 测试，失败则循环改进**。

---

## 核心差距分析

| 能力 | 当前 liAgent | Coding Agent |
|------|-------------|--------------|
| 输入粒度 | messages 对话（无结构） | 一个明确的 Task（目标 + 验收标准） |
| 状态管理 | messages 历史（无持久化） | Task 是输入，Todo List 仅在 LLM 上下文 |
| 执行循环 | 单次 LLM 调用 | Generator ↔ Evaluator 循环直到 PASS |
| 失败处理 | 无 | Evaluator 失败结果反馈给 Generator 重试 |
| 文件变更感知 | 无 | 通过 git status/diff 感知 |
| destructive 拦截 | 直接 shell_exec | GitGuard 在 Generator 层拦截 |

---

## 新增模块

```
liAgent/
    # 现有（保持不动）
    main.py
    onepass.py
    llm_adapter.py
    tools.py
    agent_core.py
    context.py

    # 新增
    generator.py      # 接收 Task，维护内部 Todo List，执行代码编写
    evaluator.py      # 独立 LLM 调用，测试 Generator 产出
    git_guard.py      # Git 状态感知 + destructive 命令拦截
    codemode.py       # 入口：python codemode.py -t task_001.md
```

> **重大变化**：不再维护 `task_state.py`。Task 来自外部输入，Todo List 只存在于 LLM 上下文，不持久化。

---

## 核心概念区分

| | Task | Todo List |
|---|---|---|
| **持久化** | ✅ 是，来自上游 `.md` 文件 | ❌ 否，只在 LLM 上下文 |
| **生命周期** | 整个执行过程 | 单次 LLM 调用 |
| **谁来管理** | 上游 pipeline（Human + LLM） | Generator 自行维护 |
| **示例** | `task_001_implement_rss_fetch.md` | `["[~] 修复去重逻辑", "[x] 实现时间戳比较", "[ ] 添加持久化"]` |

---

## 设计决策

### 文件变更感知：Git 命令

**结论：用 Git 命令，不维护 FileTracker。**

每次工具调用返回后，向 context 注入 `git status --porcelain` 和 `git diff --stat`。Git 是权威来源，不会漏掉任何变更。

### destructive 操作拦截：放在 Generator 层

**结论：GitGuard 放在 generator.py，不放在 shell 工具底层。**

- Shell 工具层做语法级检查（参数格式、空值等）
- GitGuard 做语义级检查（git 状态、destructive 语义）

---

## 核心模块设计

### `generator.py`

```python
@dataclass
class GeneratorResult:
    success: bool
    code: str | None
    attempts: int
    eval_passed: bool = False  # 是否通过了 Evaluator


class Generator:
    """
    接收 Task，维护内部 Todo List，按 Todo 执行代码编写。
    通过 git status/diff 感知文件变更。
    """

    def __init__(self, task: Task, tools: list, tool_map: dict):
        self.task = task
        self.tools = tools
        self.tool_map = tool_map
        self.git_guard = GitGuard()
        self.max_retries = 3

    def run(self) -> GeneratorResult:
        """
        执行代码编写主循环。
        产出：生成的代码文件列表 + 最终状态
        """
        system_prompt = self._build_system_prompt()

        for attempt in range(self.max_retries):
            messages = [{"role": "system", "content": system_prompt}]
            messages.append({
                "role": "user",
                "content": f"""你是代码生成专家（Generator）。
当前任务：
{self.task.content}

请维护一个 Todo List 来跟踪进度（仅在上下文中，无需输出到结果）：
- [ ] 待办事项
- [x] 已完成事项
- [~] 进行中事项

每次决定调用工具前，先更新 Todo List 状态。
完成所有 Todo 后，返回代码摘要。"""
            })

            # 记录上次失败原因（首次尝试无失败信息）
            if attempt > 0 and self.last_failure:
                messages.append({
                    "role": "user",
                    "content": f"""上次尝试失败，Evaluator 反馈：
{self.last_failure}

请根据失败原因修改代码，然后返回代码摘要。"""
                })

            # Generator LLM 循环
            loop_result = self._run_llm_loop(messages)
            if not loop_result.is_complete:
                # Generator 未正常完成（达到 max_turns），继续尝试
                continue

            # Generator 声称完成 → 交给 Evaluator 测试
            eval_result = self.evaluator.test()

            if eval_result.passed:
                # ★ PASS：自动 git commit
                commit_msg = f"feat: {self.task.name} - evaluator passed"
                self.git_guard.commit(commit_msg)
                return GeneratorResult(
                    success=True,
                    code=loop_result.code,
                    attempts=attempt + 1,
                    eval_passed=True
                )
            else:
                # FAIL：收集失败信息，继续重试
                self.receive_feedback(eval_result.failures)
                # 注意：这里不 git commit，Generator 在当前工作区继续修改

        return GeneratorResult(success=False, attempts=self.max_retries)

    def _run_llm_loop(self, messages: list[dict]) -> LoopResult:
        """
        单次 Generator LLM 调用循环。
        LLM 决定调用工具 → GitGuard 检查 → 执行 → 注入 git 变更 → 继续或结束
        """
        max_turns = 30

        for turn in range(max_turns):
            response = llm(messages)

            if response.finish:
                return LoopResult(is_complete=True, code=response.content)

            for call in response.tool_calls:
                # GitGuard 检查（仅 shell_exec）
                if call.name == "shell_exec":
                    safe, reason = self.git_guard.is_safe(call.arguments["command"])
                    if not safe:
                        messages.append({
                            "role": "user",
                            "content": f"⚠️ 命令被拦截: {call.arguments['command']}\n原因: {reason}"
                        })
                        continue

                # 执行工具
                result = execute_tools([call], self.tool_map)
                messages.append({"role": "tool", "content": result})

                # 注入 git 变更感知
                if call.name in ("write_file", "edit_file", "shell_exec"):
                    git_summary = self.git_guard.get_working_summary()
                    messages.append({
                        "role": "system",
                        "content": f"【文件变更】\n{git_summary}"
                    })

        return LoopResult(is_complete=False, code=None)

    def _build_system_prompt(self) -> str:
        return f"""你是代码生成专家（Generator）。
当前任务：{self.task.goal}
验收标准：
{self.task.acceptance_criteria}

请严格按照验收标准编写代码。
每次决定调用工具前，先更新 Todo List 状态。
完成所有 Todo 后，返回：
1. 代码摘要（改了哪些文件、主要逻辑）
2. 当前 git status"""

    def receive_feedback(self, failures: list[EvaluatorFailure]):
        """接收 Evaluator 失败反馈，存入供下次尝试使用"""
        self.last_failure = "\n\n".join(f.format_for_generator() for f in failures)
```

### `evaluator.py`

```python
@dataclass
class EvaluatorResult:
    passed: bool
    reason: str
    failures: list[EvaluatorFailure]

@dataclass
class EvaluatorFailure:
    test_name: str
    reason: str
    location: str | None  # 文件 + 行号
    suggestion: str        # 修改建议

    def format_for_generator(self) -> str:
        return f"""失败测试：{self.test_name}
原因：{self.reason}
位置：{self.location or "未知"}
建议：{self.suggestion}"""


class Evaluator:
    """
    独立的代码评测模块。
    不复用 Generator 的 LLM 上下文，保证评测公正性。
    """

    def __init__(self, task: Task):
        self.task = task

    def test(self, code: str | None = None) -> EvaluatorResult:
        """
        对 Generator 产出的代码进行评测。
        code 为 None 时，从 git diff 获取最新变更。
        """
        if code is None:
            code = self._get_code_from_git()

        prompt = f"""你是代码评审专家（Evaluator）。
任务目标：{self.task.goal}
验收标准：
{self.task.acceptance_criteria}

待评测代码：
{code}

请执行以下步骤：
1. 逐条对照验收标准，判断代码是否满足
2. 分析代码逻辑正确性
3. 检查边界条件和错误处理
4. 运行测试用例（如有）

输出格式：
```
结论：PASS 或 FAIL

失败列表（如有）：
- 测试：<名称>
  原因：<具体原因>
  位置：<文件:行号>
  建议：<修改建议>
```"""

        result = llm([{"role": "user", "content": prompt}])
        return self._parse_result(result.content)

    def _get_code_from_git(self) -> str:
        """从 git diff 获取本次变更的代码"""
        status = subprocess.run(
            ["git", "diff", "--stat"],
            capture_output=True, text=True
        )
        diff = subprocess.run(
            ["git", "diff"],
            capture_output=True, text=True
        )
        return f"变更文件：\n{status.stdout}\n\n变更内容：\n{diff.stdout}"

    def _parse_result(self, content: str) -> EvaluatorResult:
        passed = "结论：PASS" in content or content.startswith("PASS")
        failures = []

        if not passed:
            # 简单解析失败列表（实际可用更 robust 的解析）
            blocks = content.split("失败列表")
            if len(blocks) > 1:
                failure_texts = blocks[1].split("- 测试：")
                for ft in failure_texts[1:]:
                    lines = ft.strip().split("\n")
                    failures.append(EvaluatorFailure(
                        test_name=lines[0].strip(),
                        reason=next((l for l in lines if l.startswith("  原因：")), "").replace("  原因：", "").strip(),
                        location=next((l for l in lines if l.startswith("  位置：")), None),
                        suggestion=next((l for l in lines if l.startswith("  建议：")), "").replace("  建议：", "").strip()
                    ))

        return EvaluatorResult(passed=passed, reason=content, failures=failures)
```

### `git_guard.py`

```python
class GitGuard:
    """
    Git 状态感知 + destructive 命令拦截。
    位于 generator.py 层，shell_exec 执行前过一遍此模块。
    """

    def is_safe(self, command: str) -> tuple[bool, str]:
        """返回 (是否安全, 原因说明)"""

        # 危险命令：直接拦截
        dangerous = [
            "rm -rf /",
            "rm -rf .",
            "dd if=",
            "> /etc/passwd",
        ]
        for d in dangerous:
            if d in command:
                return False, f"危险命令：{d}"

        # 警告命令：提示但放行（可在配置中改为拦截）
        warning = [
            "git reset --hard",
            "git push -f",
            "git rebase",
        ]
        for w in warning:
            if w in command:
                return False, f"危险操作：{w}，已拦截。如需执行请手动操作。"

        return True, "允许"

    def get_status(self) -> str:
        """返回 git status --porcelain"""
        result = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True, text=True
        )
        return result.stdout.strip() or "（工作区干净）"

    def get_diff(self, path: str = None) -> str:
        """返回 git diff"""
        cmd = ["git", "diff"]
        if path:
            cmd.append(path)
        result = subprocess.run(cmd, capture_output=True, text=True)
        return result.stdout.strip() or "（无变更）"

    def get_working_summary(self) -> str:
        """返回变更摘要（供 LLM 感知改了什么）"""
        return f"""变更文件:
{self.get_status()}

diff 统计:
{self.get_diff('--stat')}"""

    def commit(self, message: str) -> bool:
        """
        执行 git add . && git commit。
        仅在 Evaluator PASS 时调用。
        返回是否提交成功。
        """
        try:
            # 先检查是否有变更
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True, text=True
            )
            if not status.stdout.strip():
                return False  # 无变更，无需提交

            subprocess.run(["git", "add", "."], check=True)
            subprocess.run(
                ["git", "commit", "-m", message],
                check=True,
                capture_output=True, text=True
            )
            return True
        except subprocess.CalledProcessError:
            return False
```

### `codemode.py`（入口）

```bash
# 执行单个 Task
python codemode.py -t task_001_implement_rss_fetch.md

# 内部流程：
# 1. 加载 task_001_implement_rss_fetch.md
# 2. Generator 接收 Task，维护 Todo List，执行代码编写
# 3. Evaluator 测试（独立 LLM 上下文）
#    → PASS：自动 git commit，Task 完成
#    → FAIL：失败信息反馈给 Generator，重试（最多 3 次）
#    → 全部失败：工作区有变更但不提交，人工介入
```

---

## Generator ↔ Evaluator 执行循环

```
┌─────────────────────────────────────────┐
│  codemode.py                             │
│  加载 Task.md                             │
└────────────────┬────────────────────────┘
                 ↓
┌─────────────────────────────────────────┐
│  Generator                              │
│  Todo List（仅上下文）                    │
│  按 Todo 执行代码编写                      │
│  GitGuard 检查命令                         │
│  git status/diff 注入 context             │
└────────────────┬────────────────────────┘
                 ↓ 产出代码
┌─────────────────────────────────────────┐
│  Evaluator（独立 LLM 上下文）             │
│  对照验收标准测试                          │
└────────────────┬────────────────────────┘
                 ↓
         ┌───────┴───────┐
        PASS            FAIL
         ↓               ↓
   git commit       失败信息反馈
   (Task 完成)      给 Generator
                    继续修改
                      ↓
                 （循环直到 PASS）
```

### Git 提交策略

| 场景 | 是否提交 | 原因 |
|------|---------|------|
| **Evaluator PASS** | ✅ **自动提交** | 代码通过评测，是一个有效的 checkpoint |
| **Evaluator FAIL** | ❌ **不提交** | 失败代码不应进入历史，后续 Generator 在当前工作区继续修改，无需 `git commit` |
| **Generator 全部失败** | ❌ **不提交** | 人工介入决定如何处理，不自动提交错误状态 |

**失败时工作区状态**：有变更但未提交。人工介入后可选择：
- `git diff` 查看 Generator 改了什么
- 手动修复后自行提交
- `git checkout -- .` 放弃变更，重新开始

---

## 与现有模块的关系

```
codemode.py（入口）
    ↓
generator.py（代码编写核心）
    ↓ 调用
evaluator.py（独立评测）← 独立 LLM 调用，不复用 generator 上下文
    ↓ 反馈
generator.py（重试）
    ↓
llm_adapter.py  ←  LLM 调用（复用）
tools.py        ←  工具注册（复用）
agent_core.py   ←  execute_tools（复用）
context.py      ←  ctx_usage（复用）
git_guard.py    ←  新增（位于 generator 层）
```

---

## 实现优先级

```
P0（必须）:
  - generator.py（代码编写 + Todo List 管理）
  - evaluator.py（独立评测）
  - git_guard.py（destructive 命令拦截）
  - codemode.py（入口）

P1（重要）:
  - 人工介入机制（Generator 全部失败时）
  - 评测失败时的反馈格式（failure.format_for_generator()）

P2（增强）:
  - --retry-limit 参数配置
  - Evaluator 测试用例自动运行（单元测试集成）
```

---

## 与层次化代码生产线的关系

本文档定义**单个 Task 的执行机制**。

`层次化代码生产线设计.md` 定义**从 PRD 到 Task 的全流程**。

两者关系：

```
PRD.md
   ↓
Feature Specs
   ↓
Task List.md
   ↓ 人工选择
Task（输入）
   ↓
本模块：Generator + Evaluator 循环
   ↓
Task 完成 → 回到 Task List → 继续下一个 Task
```

---

## 讨论：是否复用 main.py/onepass.py？

**不直接复用。** 原因：

- main.py/onepass.py 是**对话式**设计（用户实时输入/输出）
- Coding agent 需要**全自动循环**，不需要交互输入
- 本模块只调用 llm_adapter + tools，不走 main.py/onepass.py 的入口逻辑

但 llm_adapter.py、tools.py、agent_core.py 可以**完全复用**。
