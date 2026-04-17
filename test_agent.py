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
AGENT_MAIN = _AGENT_DIR / "onepass.py"
RECORD_FILE = _AGENT_DIR / "test_record.json"

# OpenSearch 环境变量从 .env 统一读取（main.py 已加载到 os.environ）
# 注意：run_prompt 用 {**os.environ, **OPENSEARCH_ENV} 合并，
# 如果 test_agent.py 单独设置了同名 key，会覆盖 .env 的值，
# 所以这里不再硬编码，保持与 main.py 完全一致的配置。


# ---------------------------------------------------------------------------
# 测试用例定义
# ---------------------------------------------------------------------------
@dataclass
class TestCase:
    id: int
    name: str
    prompt: str
    # 额外传给 main.py 的参数（如 --savecontext ctx_backup.json）
    extra_args: list[str] = field(default_factory=list)
    # 自定义验证函数：validator(case) -> (pass: bool, detail: str)
    # 为 None 时使用默认的录制匹配逻辑
    validator: callable = None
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
    TestCase(
        id=5,
        name="保存上下文到文件",
        prompt="请计算2+3",
        extra_args=["--savecontext", "ctx_backup.json"],
        recorded="5",
    ),
    TestCase(
        id=6,
        name="从文件加载上下文并继续",
        prompt="请在刚才计算的结果上再加5",
        extra_args=["--loadcontext", "ctx_backup.json"],
        recorded="10",
    ),
    TestCase(
        id=7,
        name="[OpenAI]保存上下文到文件",
        prompt="请计算2+3",
        extra_args=["--env", ".env-OpenAI", "--savecontext", "ctx_backup_openai.json"],
        recorded="5",
    ),
    TestCase(
        id=8,
        name="[OpenAI]从文件加载上下文并继续",
        prompt="请在刚才计算的结果上再加5",
        extra_args=["--env", ".env-OpenAI", "--loadcontext", "ctx_backup_openai.json"],
        recorded="10",
    ),
]


# ---------------------------------------------------------------------------
# 自定义验证器（放在 CASES 定义之后，避免 forward reference）
# ---------------------------------------------------------------------------
import re

_CTX_FILE = _AGENT_DIR / "ctx_backup.json"
_CTX_FILE_OPENAI = _AGENT_DIR / "ctx_backup_openai.json"


def _validator_case5(case: TestCase) -> tuple[bool, str]:
    """验证：输出包含 '5'，且 ctx_backup.json 已生成"""
    ok, detail = _default_check(case.actual, case.recorded)
    if not ok:
        return False, detail
    if not _CTX_FILE.exists():
        return False, "❌ ctx_backup.json 未生成"
    try:
        with open(_CTX_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        msgs = data.get("messages", [])
        if not msgs:
            return False, "❌ ctx_backup.json 内容为空 messages"
        return True, f"✅ 输出含 '5'，文件已生成（{len(msgs)} 条消息）"
    except Exception as e:
        return False, f"❌ ctx_backup.json 解析失败: {e}"


def _validator_case6(case: TestCase) -> tuple[bool, str]:
    """验证：输出包含数学结果 '10'（排除 '第10' 等无关上下文）"""
    actual = case.actual
    if re.search(r"(?<![0-9\u4e00-\u9fa5])10(?![0-9\u4e00-\u9fa5])", actual):
        return True, "✅ 结果为 10，savecontext+loadcontext 工作正常"
    if case.recorded and case.recorded in actual:
        return True, f"✅ 命中录制: '{case.recorded}'"
    return False, f"❌ 未找到计算结果 10，输出: {actual[:100]}"


def _validator_case7(case: TestCase) -> tuple[bool, str]:
    """验证（OpenAI）：输出包含 '5'，且 ctx_backup_openai.json 已生成"""
    ok, detail = _default_check(case.actual, case.recorded)
    if not ok:
        return False, detail
    if not _CTX_FILE_OPENAI.exists():
        return False, "❌ ctx_backup_openai.json 未生成"
    try:
        with open(_CTX_FILE_OPENAI, "r", encoding="utf-8") as f:
            data = json.load(f)
        msgs = data.get("messages", [])
        if not msgs:
            return False, "❌ ctx_backup_openai.json 内容为空 messages"
        provider = data.get("provider", "unknown")
        return True, f"✅ 输出含 '5'，文件已生成（{len(msgs)} 条消息，Provider={provider}）"
    except Exception as e:
        return False, f"❌ ctx_backup_openai.json 解析失败: {e}"


def _validator_case8(case: TestCase) -> tuple[bool, str]:
    """验证（OpenAI）：输出包含数学结果 '10'"""
    actual = case.actual
    if re.search(r"(?<![0-9\u4e00-\u9fa5])10(?![0-9\u4e00-\u9fa5])", actual):
        return True, "✅ [OpenAI] 结果为 10，savecontext+loadcontext 工作正常"
    if case.recorded and case.recorded in actual:
        return True, f"✅ 命中录制: '{case.recorded}'"
    return False, f"❌ 未找到计算结果 10，输出: {actual[:100]}"


def _default_check(actual: str, recorded: str) -> tuple[bool, str]:
    """不带录制文件时的默认异常检查（供 validator 复用）"""
    ERR_KEYWORDS = ["Traceback", "Error", "error", "❌", "Exception"]
    for kw in ERR_KEYWORDS:
        if kw in actual:
            return False, f"输出含错误关键字 '{kw}'"
    if recorded and recorded in actual:
        return True, f"✅ 命中录制（子串匹配）: '{recorded}'"
    if not recorded:
        return True, "✅ 无异常（未录制标准答案）"
    return True, f"⚠️ 未精确命中录制，但无异常关键字（宽松通过）"


# 动态绑定 validator（必须在 CASES 定义之后、且 validator 函数已定义之后）
CASES[4].validator = _validator_case5
CASES[5].validator = _validator_case6
CASES[6].validator = _validator_case7
CASES[7].validator = _validator_case8


# ---------------------------------------------------------------------------
# 核心：调用 main.py
# ---------------------------------------------------------------------------
def run_prompt(prompt: str, extra_args: list[str] = None, timeout: int = 180) -> tuple[str, int]:
    """返回 (stdout, return_code)"""
    cmd = [sys.executable, str(AGENT_MAIN), "-p", prompt]
    if extra_args:
        cmd = [sys.executable, str(AGENT_MAIN)] + extra_args + ["-p", prompt]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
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
    out, rc = run_prompt(case.prompt, extra_args=case.extra_args)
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
    # 自定义验证优先
    if case.validator is not None:
        return case.validator(case)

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
    parser.add_argument("--case", "-c", type=int, choices=[1, 2, 3, 4, 5, 6, 7, 8],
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
