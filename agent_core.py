"""
agent_core.py — 共用工具执行函数

onepass.py 和 main.py 都调用此模块中的 execute_tools()。
"""

from llm_adapter import (
    normalize_tool_args,
    append_assistant_message,
    append_tool_results,
    _strip_surrogates,
    handle_error,
)


def execute_tools(messages: list, result, tool_map: dict) -> bool:
    """
    将 assistant 消息追加到 messages，如有 tool_calls 则执行它们。

    返回值：
        True  - 有 tool_calls 并已执行完毕（继续循环）
        False - 无 tool_calls（result.content 即为最终回复，调用方应打印并 break）
    """
    # 始终追加 assistant 消息
    append_assistant_message(messages, result)

    if not result.tool_calls:
        return False

    # 有工具调用 → 执行
    results = {}
    for tc in result.tool_calls:
        args = normalize_tool_args(tc)
        print(f"[tool] {tc.name}: {args}")
        r = tool_map[tc.name](**args)
        print(f"[tool result] {str(r)[:200] if r else '(empty)'}")
        results[tc.id] = _strip_surrogates(r) if r else r

    append_tool_results(messages, result.tool_calls, results)
    return True
