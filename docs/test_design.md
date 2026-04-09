# liAgent 测试环节设计说明

## 一、概述

为 liAgent 程序设计了一套**命令行自动化测试框架**，用于在每次代码修改后快速验证核心功能是否正常。

### 测试文件

| 文件 | 说明 |
|------|------|
| `test_agent.py` | 测试脚本（入口） |
| `test_record.json` | 预期结果录制文件（自动生成） |

---

## 二、测试用例

| # | 用例名称 | 命令 | 验证内容 |
|---|---------|------|---------|
| 1 | 基础对话 | `hi` | LLM 正常回复，无异常 |
| 2 | 数学计算 | `请计算2+3` | 调用 calc skill，得 5 |
| 3 | 列出所有索引 | `请列出opensearch的所有索引` | 调用 list-indices，返回索引列表 |
| 4 | 查询指定索引 | `请返回opensearch索引 '.shinylogm_license' 的前十条记录` | 调用 search，返回真实数据 |

---

## 三、环境配置

### 3.1 代理设置（重要！）

OpenClaw 环境带有代理，skill 子进程会继承父进程的环境变量。如果需要取消代理，**由调用方在 shell 中执行**，skill 子进程不再自行 unset。

```bash
unset ALL_PROXY HTTP_PROXY HTTPS_PROXY all_proxy http_proxy https_proxy
```

取消代理后，可用以下命令验证 OpenSearch 是否正常访问：

```bash
curl -X GET "https://localhost:9200" -ku admin:Caihong_100
# 成功返回 JSON 表示 OpenSearch 正常
```

> ⚠️ 每次新开终端执行测试，都需要先执行 `unset` 命令取消代理。

### 3.2 OpenSearch 认证信息

OpenSearch 的认证信息统一配置在项目根目录的 `.env` 文件中：

```bash
# .env（项目根目录）
OPENSEARCH_HOST=https://localhost:9200
OPENSEARCH_USER=admin
OPENSEARCH_PASS=Caihong_100
```

**test_agent.py 不再单独硬编码 OPENSEARCH 变量**，而是完全复用 `.env` 的配置。

---

## 附录：环境变量加载链路

### 链路总览

```
用户 shell（或 CI 环境）
  │
  ├── export LLM_API_KEY="..."     ← 可选，优先级最高
  │
  ▼
python main.py                       ← 入口
  │
  ├── import llm
  │     → llm._load_env()          ← 唯一 .env 加载点
  │           os.environ.setdefault(...)  ← shell 已有变量不覆盖
  │
  ├── main.py argparse
  │     └── --env .env-file        ← override=True，强制重载指定文件
  │
  ├── import skills
  │     └── skill_invoke()
  │           → subprocess  ← 原样透传 os.environ，调用方负责 unset 代理
  │
  ▼
skills/*/scripts/*.sh 或 *.py
  → os.environ.get("OPENSEARCH_HOST")
  → os.environ.get("OPENSEARCH_USER")
  → os.environ.get("OPENSEARCH_PASS")
```

### 优先级（从高到低）

| 优先级 | 来源 | 说明 |
|--------|------|------|
| 1 | `export LLM_API_KEY=...` | shell 手动 export，setdefault 保证不覆盖 |
| 2 | `--env .env-other` | CLI 参数，override=True，强制覆盖所有变量 |
| 3 | `.env`（默认） | setdefault，仅补充缺失的变量 |
| 4 | 程序硬编码默认值 | LLM_TIMEOUT=30 等兜底值 |

### 关键设计原则

- **setdefault**：默认情况下，shell 中已有的环境变量不会被 `.env` 文件覆盖
- **唯一加载点**：所有 `.env` 加载集中在 `llm._load_env()`，main.py 不重复加载
- **代理管理由调用方负责**：skill 子进程原样透传 `os.environ`，调用方负责在 shell 中 unset 代理
- **业务变量透传**：`OPENSEARCH_*`、`LLM_*` 等业务变量透传到子进程，无需在 skill 脚本中单独配置

### .env 文件示例

```bash
# LLM 配置
LLM_PROVIDER=openai
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=sk-xxx
LLM_MODEL=deepseek-chat
LLM_TEMPERATURE=0.0
LLM_TIMEOUT=120

# OpenSearch 配置
OPENSEARCH_HOST=https://localhost:9200
OPENSEARCH_USER=admin
OPENSEARCH_PASS=Caihong_100
```

### 多环境切换示例

```bash
# 默认（.env）
python main.py -p "hi"

# 指定 env 文件
python main.py --env .env-OpenAI -p "hi"
python main.py -e .env.minimax -p "hi"

# shell 变量最高优先
export LLM_API_KEY="real-key-from-shell"
python main.py -p "hi"
# → 使用 shell 的 key，不会被 .env 覆盖
```

---

## 四、使用方法

### 4.1 运行全部测试

```bash
python3 /home/shiny/ray-projects/JavaProjects/OtherTry/liAgent/test_agent.py
```

### 4.2 运行指定用例

```bash
python3 test_agent.py --case 3    # 只跑第3个
python3 test_agent.py -c 3       # 同上，简写
```

### 4.3 录制 / 更新预期结果

首次运行后，用 `--record` 将当前真实输出保存为"标准答案"：

```bash
python3 test_agent.py --record
```

之后运行时，脚本会自动对比当前输出是否与录制结果一致。

> **注意**：LLM 输出有随机性，录制机制用于标记"预期输出"，判断逻辑为**子串匹配**（宽松），不使用 `--strict` 时只要没有异常关键字即算通过。

### 4.4 查看完整输出

```bash
python3 test_agent.py --verbose
```

### 4.5 严格匹配模式

```bash
python3 test_agent.py --strict
```

严格模式下，必须命中录制内容才算通过，适合 CI 场景。

---

## 五、判定逻辑

| 检查项 | 说明 | 优先级 |
|--------|------|--------|
| 进程返回码 | 必须为 0 | 最高 |
| 异常关键字 | 含 `Traceback`/`Error`/`Exception` 则失败 | 高 |
| 录制内容匹配 | 子串命中视为正常输出 | 中 |
| 超时保护 | 120s 超时强制结束 | 高 |

---

## 六、测试结果解读

```
============================================================
📊 测试摘要
============================================================
  [1] ✅ 基础对话                             6343ms  ✅ 无异常（未录制标准答案）
  [2] ✅ 数学计算                            13837ms  ✅ 无异常（未录制标准答案）
  [3] ✅ 列出所有 OpenSearch 索引              35502ms  ✅ 无异常（未录制标准答案）
  [4] ✅ 查询指定索引前10条记录                    21632ms  ✅ 无异常（未录制标准答案）
============================================================
  总计: 4 个测试  通过: 4  失败: 0
============================================================
```

- `✅` — 通过
- `❌` — 失败（进程返回码非0，或输出含异常关键字）
- `⚠️ 未找到 test_record.json` — 未录制，可忽略

---

## 七、添加新测试用例

在 `test_agent.py` 的 `CASES` 列表中添加 `TestCase` 对象：

```python
TestCase(
    id=5,
    name="新用例名称",
    prompt="用户输入的提示词",
    recorded="预期输出（可选）",
),
```

然后在 `main()` 的 `argparse` 部分注册新参数（可选）：

```python
parser.add_argument("--case", "-c", type=int, choices=[1, 2, 3, 4, 5],
                    help="只运行指定编号的测试用例")
```

---

## 八、工作流程建议

```
代码修改
   │
   ├── 运行测试（宽松模式，快速验证无异常）
   │   python3 test_agent.py
   │
   ├── 若失败 → 修复代码 → 重新运行
   │
   └── 若全部通过 → 录制新预期结果
       python3 test_agent.py --record
       │ （提交代码时同步提交 test_record.json）
       │
       └── 下次修改后 → 运行测试 --strict
           python3 test_agent.py --strict
```

---

## 九、注意事项

1. **超时设置**：DeepSeek API 响应较慢，`list-indices` 实际耗时约 20-35s，已将超时保护设为 120s
2. **OpenSearch 地址**：统一配置在 `.env` 文件的 `OPENSEARCH_HOST`，不再在 test_agent.py 中硬编码
3. **录制维护**：每次 LLM 模型或 prompt 模板变更后，建议重新 `--record`
4. **并发限制**：测试脚本顺序执行，不支持并发
5. **代理问题**：WSL 环境执行测试前，需先执行 `unset ALL_PROXY ...`（见 3.1 节），skill 子进程不再自行 unset

---

*文档更新时间：2026-04-09（环境变量链路重设计）*
