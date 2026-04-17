# liAgent Coding Agent 设计方案

> 日期：2026-04-17
> 目标：将 liAgent 从"对话 Agent"扩展为"Coding Agent"，支持跨多轮完成复杂代码任务

---

## 核心差距分析

| 能力 | 当前 | 真正的 Coding Agent |
|------|------|---------------------|
| 状态管理 | messages 历史（无持久化） | 独立 Task State（目标/进度/已完成/待办） |
| 跨会话记忆 | 无 | 需要记住"上一步做了什么、文件改了什么" |
| 文件变更感知 | 无 | 需要知道哪些文件被修改、当前状态 |
| 子任务分解 | 依赖 LLM 自行决定 | 需要主动规划并跟踪子任务 |
| Git 感知 | 无 | 需要知道文件 diff、commit 状态 |
| 执行隔离 | 直接 shell_exec | 沙箱/限制 destructive 操作 |
| 多轮稳定性 | 一般 | 需要错误回滚、重试机制 |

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
    task_state.py      # 任务状态管理（Task State）
    step_tracker.py    # 子任务步骤跟踪
    file_tracker.py    # 文件变更感知
    git_guard.py       # Git 状态 + destructive 命令拦截
    plan_executor.py   # Plan-and-Execute 驱动层（coding agent 核心）
    codemode.py        # 入口：python codemode.py -p "重构 auth 模块"
```

---

## 核心模块设计

### `task_state.py`

```python
@dataclass
class TaskStep:
    id: int
    description: str
    status: str  # pending | in_progress | completed | failed
    result: str | None
    error: str | None

@dataclass
class TaskState:
    task_id: str
    goal: str                          # 原始任务描述
    plan: list[TaskStep]              # 分解的子任务步骤
    completed_steps: list[int]        # 已完成的 step ids
    current_step: int | None
    file_changes: dict[str, str]      # path -> change_type (created/modified/deleted)
    created_at: str
    updated_at: str

    def to_messages(self) -> list[dict]:  # 转换为 LLM 可消费的 messages
        ...

def save_task(state: TaskState): ...
def load_task(task_id: str) -> TaskState | None: ...
def list_tasks() -> list[TaskState]: ...
```

### `step_tracker.py`

```python
class StepTracker:
    """管理 TaskStep 的状态转换"""

    def start_step(self, step_id: int): ...
    def complete_step(self, step_id: int, result: str): ...
    def fail_step(self, step_id: int, error: str): ...
    def get_pending_steps(self) -> list[TaskStep]: ...
    def is_complete(self) -> bool: ...
```

### `file_tracker.py`

```python
class FileTracker:
    """
    感知文件变更，维护工作区状态快照。
    每次工具调用（read_file/write_file/edit_file/shell_exec）后更新状态。
    """

    def record_read(self, path: str): ...
    def record_write(self, path: str, content: str): ...
    def record_edit(self, path: str): ...
    def record_shell(self, cmd: str): ...     # 分析命令是否有文件副作用
    def get_changed_files(self) -> dict[str, str]:
        """返回 {path: change_type}"""

    def snapshot(self) -> dict:
        """返回当前工作区快照，供 LLM 感知上下文"""
```

### `git_guard.py`

```python
class GitGuard:
    """
    Git 状态感知 + destructive 命令拦截。
    shell_exec 执行前过一遍此模块。
    """

    def is_safe(self, command: str) -> tuple[bool, str]:
        """返回 (是否安全, 原因说明)"""

    def get_status(self) -> str:
        """返回 git status --porcelain"""

    def get_diff(self, path: str = None) -> str:
        """返回 git diff（可选指定文件）"""

    def is_ignored(self, path: str) -> bool:
        """检查文件是否在 .gitignore 中"""
```

**拦截规则示例：**

| 命令 | 判断 | 原因 |
|------|------|------|
| `rm -rf /` | ❌ 拦截 | 危险 destructive 操作 |
| `rm -rf .` | ❌ 拦截 | 当前目录删除 |
| `git reset --hard` | ⚠️ 警告 | 丢失未提交更改 |
| `git push -f` | ⚠️ 警告 | 强制推送，破坏性 |
| `python main.py` | ✅ 允许 | 正常执行 |
| `git add . && git commit` | ✅ 允许 | 安全操作 |

### `plan_executor.py`

```python
class PlanExecutor:
    """
    Plan-and-Execute 驱动层。
    1. 根据 goal 生成 plan（分解为 TaskSteps）
    2. 按计划执行每步
    3. 收集结果，更新 state
    4. 每步结果反馈给 LLM，决定下一步或调整计划
    """

    def __init__(self, task_state: TaskState, tools: list, tool_map: dict):
        self.state = task_state
        self.tools = tools
        self.tool_map = tool_map
        self.file_tracker = FileTracker()
        self.git_guard = GitGuard()

    def run(self) -> str:
        """
        执行完整任务，返回最终报告。
        """
        # Step 1: 生成 plan
        plan = self._generate_plan()
        self.state.plan = plan

        # Step 2: 按计划执行
        for step in plan:
            self._execute_step(step)

            # 检查是否需要调整计划
            if self._should_replan():
                plan = self._generate_plan(adjusted=True)
                self.state.plan = plan

        # Step 3: 生成最终报告
        return self._generate_report()

    def _execute_step(self, step: TaskStep):
        """执行单个步骤：LLM 决定调用什么工具 → guard 检查 → 执行 → 记录"""
        ...

    def _generate_plan(self, adjusted=False) -> list[TaskStep]:
        """调用 LLM，基于 goal + 当前状态生成计划"""
        ...
```

### `codemode.py`（入口）

```bash
python codemode.py -p "重构 auth 模块"
python codemode.py --resume task_abc123     # 恢复未完成任务
python codemode.py --status task_abc123     # 查看任务状态
python codemode.py --list                   # 列出所有任务
python codemode.py --abort task_abc123      # 终止任务
```

---

## 与现有模块的关系

```
codemode.py（入口）
    ↓
plan_executor.py（Plan-and-Execute 核心）
    ↓ 调用
llm_adapter.py  ←  LLM 调用（复用）
tools.py        ←  工具注册（复用）
agent_core.py   ←  execute_tools（复用）
context.py      ←  ctx_usage（复用）
    ↓ 额外使用
task_state.py   ←  新增
step_tracker.py ←  新增（由 task_state 调用）
file_tracker.py ←  新增（由 plan_executor 调用）
git_guard.py    ←  新增（由 plan_executor 调用）
```

---

## Plan-and-Execute 驱动流程

```
用户: "重构 auth 模块"
         │
         ▼
┌─────────────────────────────────┐
│  Plan 阶段                       │
│  LLM 分析目标 + 工作区状态        │
│  → 生成 TaskStep 列表             │
│  例:                             │
│  Step 1: 分析现有 auth 代码结构     │
│  Step 2: 提取 auth 相关函数到 auth.py│
│  Step 3: 更新 main.py import      │
│  Step 4: 运行测试验证              │
│  Step 5: 提交 git                 │
└─────────────────────────────────┘
         │
         ▼ 确认计划（可调整）
┌─────────────────────────────────┐
│  Execute 阶段                    │
│  for each Step:                  │
│    LLM 决定调用哪个工具            │
│    GitGuard 检查命令安全           │
│    execute_tools() 执行           │
│    FileTracker 记录变更           │
│    StepTracker 更新状态            │
│    必要时回滚或调整计划             │
└─────────────────────────────────┘
         │
         ▼
┌─────────────────────────────────┐
│  完成报告                         │
│  汇总：改了什么文件、测试结果、      │
│  git diff摘要                      │
└─────────────────────────────────┘
```

---

## 实现优先级

```
P0（必须）:
  - task_state.py（任务状态持久化）
  - plan_executor.py（Plan-and-Execute 核心）
  - codemode.py（入口）

P1（重要）:
  - git_guard.py（destructive 命令拦截）
  - file_tracker.py（文件变更感知）

P2（增强）:
  - step_tracker.py（更细粒度的步骤跟踪）
  - --resume / --status / --abort 命令
```

---

## 讨论：是否复用 main.py/onepass.py？

**不直接复用。** 原因：

- main.py/onepass.py 是**对话式**设计（用户实时输入/输出）
- Coding agent 需要**全自动循环**，不需要交互输入
- 将 plan_executor 作为独立层，只调用 llm_adapter + tools，不走 main.py/onepass.py 的入口逻辑

但 llm_adapter.py、tools.py、agent_core.py 可以**完全复用**。

