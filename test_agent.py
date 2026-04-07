#!/usr/bin/env python3
"""
liAgent 自动化测试脚本
用法:
    python test_agent.py              # 运行全部测试
    python test_agent.py --case 1     # 只运行第1个测试
    python test_agent.py --record     # 记录/更新预期结果
    python test_agent.py --verbose    # 显示完整输出
"""
import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
# 使用绝对路径，避免 /home/shiny/ 与 /mnt/d/ 路径混用导致文件找不到
_AGENT_DIR = Path("/home/shiny/ray-projects/JavaProjects/OtherTry/liAgent").resolve()
AGENT_MAIN = _AGENT_DIR / "main.py"
RECORD_FILE = _AGENT_DIR / "test_record.json"

# OpenSearch 环境变量（测试用例 3、4 需要）
OPENSEARCH_ENV = {
    "OPENSEARCH_HOST": "127.0.0.1",
    "OPENSEARCH_USER": "admin",
    "OPENSEARCH_PASS": "Caihong_100",
}


# ---------------------------------------------------------------------------
# 测试用例定义
# ---------------------------------------------------------------------------
@dataclass
class TestCase:
    id: int
    name: str
    prompt: str
    # 运行时
    actual: str = ""
    actual_rc: int = -1
    duration_ms: int = -1
    error: str = ""
    # 录制模式
    recorded: str = ""
    recorded_at: str = ""


CASES = [
    TestCase(
        id=1,
        name="基础对话",
        prompt="hi",
        recorded="你好！有什么我可以帮你的吗？",
    ),
    TestCase(
        id=2,
        name="数学计算",
        prompt="请计算2+3",
        recorded="5",
    ),
    TestCase(
        id=3,
        name="列出所有 OpenSearch 索引",
        prompt="请列出opensearch的所有索引",
        recorded=".opendistro_security",
    ),
    TestCase(
        id=4,
        name="查询指定索引前10条记录",
        prompt="请返回opensearch索引 '.shinylogm_license' 的前十条记录",
        recorded="",  # 索引可能不存在，灵活匹配
    ),
]


# ---------------------------------------------------------------------------
# 核心：调用 main.py
# ---------------------------------------------------------------------------
def run_prompt(prompt: str, timeout: int = 120) -> tuple[str, int]:
    """返回 (stdout, return_code)"""
    cmd = [sys.executable, str(AGENT_MAIN), "-p", prompt]
    try:
        env = {**os.environ, **OPENSEARCH_ENV}
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        return r.stdout.strip(), r.returncode
    except subprocess.TimeoutExpired:
        return f"[超时 {timeout}s]", -1
    except Exception as e:
        return f"[异常] {e}", -1


# ---------------------------------------------------------------------------
# 单个测试执行
# ---------------------------------------------------------------------------
def run_case(case: TestCase, verbose: bool = False) -> TestCase:
    t0 = time.time()
    out, rc = run_prompt(case.prompt)
    case.duration_ms = round((time.time() - t0) * 1000)
    case.actual = out
    case.actual_rc = rc

    if verbose:
        sep = "=" * 60
        print(f"\n{sep}")
        print(f"[case {case.id}] {case.name}")
        print(f"[prompt] {case.prompt}")
        print(f"[rc] {rc}  [cost] {case.duration_ms}ms")
        print(f"[output]\n{out[:500]}")
        if len(out) > 500:
            print(f"... (truncated, full {len(out)} chars)")
        print(sep)
    return case


# ---------------------------------------------------------------------------
# 录制 / 更新预期结果
# ---------------------------------------------------------------------------
def record_cases(cases: list[TestCase]):
    """用当前真实输出更新录制文件（人工确认后再提交）"""
    for c in cases:
        c.recorded = c.actual
    data = {
        "recorded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cases": [
            {
                "id": c.id,
                "name": c.name,
                "prompt": c.prompt,
                "recorded": c.recorded,
                "recorded_substring": len(c.recorded) > 80,  # 是否只匹配子串
            }
            for c in cases
        ],
    }
    with open(RECORD_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"✅ 录制结果已写入 {RECORD_FILE}，请人工确认后提交。")
    for c in cases:
        print(f"  [{c.id}] {c.name}: {c.recorded[:80]}{'...' if len(c.recorded) > 80 else ''}")


def load_record() -> dict:
    if RECORD_FILE.exists():
        with open(RECORD_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


# ---------------------------------------------------------------------------
# 结果判定
# ---------------------------------------------------------------------------
def check_case(case: TestCase, record: dict, strict: bool = False) -> tuple[bool, str]:
    """返回 (pass, detail)"""
    if case.actual_rc != 0:
        return False, f"进程返回码异常: {case.actual_rc}"

    # 异常关键字检查
    ERR_KEYWORDS = ["Traceback", "Error", "error", "❌", "Exception"]
    for kw in ERR_KEYWORDS:
        if kw in case.actual:
            return False, f"输出含错误关键字 '{kw}'"

    # 录制匹配（子串或全文）
    # 录制文件结构: {"cases": [{"id": 1, "recorded": "..."}]}
    rec = ""
    for c_dict in record.get("cases", []):
        if c_dict.get("id") == case.id:
            rec = c_dict.get("recorded", "")
            break
    if rec:
        if rec in case.actual:
            return True, f"✅ 命中录制（子串匹配）: '{rec[:50]}...'"
        if strict:
            return False, f"未命中录制（严格模式）: 期望包含 '{rec[:50]}...'"
        # 非严格模式：warn 但 pass（因为 LLM 输出有随机性）
        return True, f"⚠️ 未精确命中录制，但无异常关键字（宽松通过）"

    # 无录制：只做异常检查
    return True, "✅ 无异常（未录制标准答案）"


# ---------------------------------------------------------------------------
# 打印摘要
# ---------------------------------------------------------------------------
def print_summary(cases: list[TestCase], record: dict):
    print("\n" + "=" * 60)
    print("📊 测试摘要")
    print("=" * 60)
    all_pass = True
    for c in cases:
        passed, detail = check_case(c, record, strict=False)
        icon = "✅" if passed else "❌"
        print(f"  [{c.id}] {icon} {c.name:<30} {c.duration_ms:>6}ms  {detail[:50]}")
        if not passed:
            all_pass = False
    print("=" * 60)
    print(f"  总计: {len(cases)} 个测试  "
          f"通过: {sum(1 for c in cases if check_case(c, {}, False)[0])}  "
          f"失败: {sum(1 for c in cases if not check_case(c, {}, False)[0])}")
    print("=" * 60)
    return all_pass


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="liAgent 测试脚本")
    parser.add_argument("--case", "-c", type=int, choices=[1, 2, 3, 4],
                        help="只运行指定编号的测试用例")
    parser.add_argument("--record", "-r", action="store_true",
                        help="以录制模式运行：用真实输出更新预期结果")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="显示每个用例的完整输出")
    parser.add_argument("--strict", "-s", action="store_true",
                        help="严格匹配：必须命中录制内容才算通过")
    args = parser.parse_args()

    # 选择用例
    cases = [c for c in CASES if args.case is None or c.id == args.case]

    if args.record:
        # 录制模式：先跑，保存结果
        for c in cases:
            print(f"正在录制 [{c.id}] {c.name} ...")
            run_case(c, verbose=True)
        record_cases(cases)
        return

    # 正常测试模式
    record = load_record()
    if not record:
        print("⚠️  未找到录制文件 test_record.json，部分检查跳过（可用 --record 录制）")

    for c in cases:
        print(f"测试 [{c.id}] {c.name} ... ", end="", flush=True)
        run_case(c, verbose=args.verbose)
        passed, detail = check_case(c, record, strict=args.strict)
        print(f"{'✅' if passed else '❌'} ({c.duration_ms}ms)  {detail[:60]}")

    all_pass = print_summary(cases, record)
    sys.exit(0 if all_pass else 1)


if __name__ == "__main__":
    main()
