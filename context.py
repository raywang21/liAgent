"""
context.py — 上下文管理（main.py 和 onepass.py 共用）
"""

import json
import os
import time

import llm


def ctx_usage(messages: list) -> tuple[int, int, float]:
    """返回 (history_chars, threshold_chars, usage_percent)"""
    history = [m for m in messages if m.get("role") != "system"]
    history_json = json.dumps(history, ensure_ascii=False)
    context_window = llm.LLM_CONTEXT_WINDOW()
    buffer_tokens = 3000
    threshold_ratio = 0.70
    chars_per_token = 3.5
    threshold_chars = int((context_window - buffer_tokens) * chars_per_token * threshold_ratio)
    history_len = len(history_json)
    pct = (history_len / threshold_chars * 100) if threshold_chars > 0 else (float('-inf') if history_len > 0 else 0.0)
    return history_len, threshold_chars, pct


def cmd_context(messages: list):
    if not messages:
        print("上下文为空，当前无消息。")
        return
    total_chars = len(json.dumps(messages, ensure_ascii=False))
    counts = {"system": 0, "user": 0, "assistant": 0, "tool": 0}
    for m in messages:
        counts[m.get("role", "unknown")] = counts.get(m.get("role"), 0) + 1
    print(f"=== 当前上下文摘要 ===")
    print(f"消息数：{len(messages)} 条（{counts['user']} user, {counts['assistant']} assistant, {counts['system']} system, {counts['tool']} tool）")
    print(f"总字符数：{total_chars} chars\n")
    for i, m in enumerate(messages):
        role = m.get("role", "?")
        content = m.get("content", "")
        preview = content[:60].replace("\n", " ") if isinstance(content, str) else str(content)[:60]
        print(f"  [{i}] {role}: \"{preview}\"")


def cmd_savecontext(messages: list, filepath: str = None) -> str:
    if not filepath:
        filepath = f"context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    filepath = os.path.abspath(filepath)
    payload = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "provider": llm.LLM_PROVIDER(),
        "description": "手动保存的对话上下文",
        "messages": messages,
    }
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        total_chars = len(json.dumps(payload, ensure_ascii=False))
        print(f"✅ 已保存 {len(messages)} 条消息到 {filepath}（{total_chars} chars，Provider={llm.LLM_PROVIDER()}）")
        return filepath
    except Exception as e:
        print(f"❌ 保存失败：{e}")
        return ""


def cmd_loadcontext(filepath: str):
    filepath = os.path.abspath(filepath)
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as e:
        print(f"❌ 加载失败：{e}")
        return None
    saved_provider = payload.get("provider", "unknown")
    if saved_provider != llm.LLM_PROVIDER():
        print(f"❌ Provider 不匹配：保存时为 {saved_provider}，当前为 {llm.LLM_PROVIDER()}")
        return None
    messages = payload.get("messages", [])
    print(f"✅ 已加载 {len(messages)} 条消息（Provider={saved_provider}）")
    return messages


def compact_context(messages: list, force: bool = False):
    """压缩对话历史，保留 system 消息，将非 system 消息压缩为一条摘要。"""
    system_msgs = [m for m in messages if m.get("role") == "system"]
    history = [m for m in messages if m.get("role") != "system"]
    history_json = json.dumps(history, ensure_ascii=False)

    if not force:
        context_window = llm.LLM_CONTEXT_WINDOW()
        buffer_tokens = 3000
        threshold_ratio = 0.70
        chars_per_token = 3.5
        threshold_chars = int((context_window - buffer_tokens) * chars_per_token * threshold_ratio)
        if len(history_json) <= threshold_chars:
            return system_msgs + history

    compact_prompt = f"将以下对话历史压缩为精简摘要，保留核心信息和关键事实，去除冗余（比如调用工具过程），压缩后不能超过100个字符：\n{history_json}"
    result = llm.llm_chat([{"role": "user", "content": compact_prompt}], temperature=0, timeout=120)
    if result.error is not None:
        print(f"[compact] 压缩失败：{type(result.error).__name__}: {result.error}")
        return system_msgs + history
    if result.content is None:
        print(f"[compact] 压缩失败：content is None（API 无返回）")
        return system_msgs + history
    compressed = [{"role": "assistant", "content": f"【历史对话摘要】{result.content}"}]
    return system_msgs + compressed
