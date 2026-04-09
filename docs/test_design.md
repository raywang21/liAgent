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

OpenClaw 环境带有代理，执行测试前**必须先取消代理**，否则 curl 访问 OpenSearch 会走代理导致连接失败：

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

测试脚本通过**环境变量**注入 OpenSearch 认证信息：

```python
OPENSEARCH_ENV = {
    "OPENSEARCH_HOST": "127.0.0.1",
    "OPENSEARCH_USER": "admin",
    "OPENSEARCH_PASS": "Caihong_100",
}
```

如需修改地址或凭据，编辑 `test_agent.py` 开头的 `OPENSEARCH_ENV` 字典即可。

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

1. **超时设置**：DeepSeek API 响应较慢，`list-indices` 实际耗时约 35s，已将超时保护设为 120s
2. **OpenSearch 地址**：已配置为 `127.0.0.1:9200`，如需修改改 `OPENSEARCH_ENV`
3. **录制维护**：每次 LLM 模型或 prompt 模板变更后，建议重新 `--record`
4. **并发限制**：测试脚本顺序执行，不支持并发

---

*文档生成时间：2026-04-07*
