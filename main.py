#!/usr/bin/env python3
"""
main.py — liAgent 交互模式入口

重构后：调用 llm_adapter.py + tools.py，保留 chat_loop() 交互逻辑。
"""

import argparse
import json
import os
import sys
import time

import llm
from llm_adapter import (
    make_system_message,
    llm_chat,
    _normalize_text,
    _strip_surrogates,
    handle_error,
    EFF_SOUL_PATH,
    extract_content,
)
from tools import (
    TOOLS,
    TOOL_MAP,
    load_skills,
    register_skill_tools,
    skill_meta,
)
from agent_core import execute_tools
from context import cmd_context, cmd_savecontext, cmd_loadcontext, ctx_usage, compact_context

# ============================================================================
# 交互循环
# ============================================================================
def chat_loop(init_messages: list = None):
    print("=== 极简Agent启动成功，输入/quit退出，输入/compact压缩上下文，输入/clear清空上下文 ===")
    print("正在加载 skills...")
    loaded_skills = load_skills()
    register_skill_tools()
    if loaded_skills:
        print(f"✅ 共加载 {len(loaded_skills)} 个 skills: {', '.join(loaded_skills)}")
    else:
        print("⚠️  未加载任何 skills（skills/ 目录为空或格式不对）")

    messages = init_messages if init_messages is not None else []
    sys_msg = make_system_message()
    if sys_msg and not messages:
        messages.append(sys_msg)

    while True:
        _len, _thresh, _pct = ctx_usage(messages)
        if _thresh <= 0:
            usage_str = "⚠️<0%" if _len > 0 else "⚠️0%"
        else:
            usage_str = f"{_pct:.0f}%"
        user_input = input(f"\n你 [ctx {usage_str}]：").strip()
        if user_input == "/quit":
            print("Agent：再见！")
            break
        if user_input == "/compact":
            messages = compact_context(messages, force=True)
            print("Agent：上下文压缩完成！")
            continue
        if user_input == "/clear":
            messages = []
            if sys_msg:
                messages.append(sys_msg)
            print("Agent：上下文已清空！")
            continue
        if user_input.startswith("/context?"):
            # /context? → 追加消息，让 LLM 生成中文分析
            messages.append({"role": "user", "content": _strip_surrogates(user_input)})
            turn_start_len = len(messages)
            while True:
                result = llm_chat(messages, tools=TOOLS)
                if result.error is not None:
                    handle_error(result.error)
                    messages = messages[:turn_start_len]
                    break
                if not execute_tools(messages, result, TOOL_MAP):
                    break
            reply_text = extract_content(result)
            if reply_text:
                print(f"Agent：{_normalize_text(reply_text)}")
            continue

        if user_input == "/context":
            # /context → 本地打印消息结构，不调用 LLM
            cmd_context(messages)
            continue
        if user_input.startswith("/savecontext"):
            filepath = user_input.split(" ", 1)[1].strip() if " " in user_input else None
            cmd_savecontext(messages, filepath)
            continue
        if user_input.startswith("/loadcontext"):
            if " " not in user_input:
                print("❌ 请指定文件路径：/loadcontext <filepath>")
                continue
            filepath = user_input.split(" ", 1)[1].strip()
            loaded = cmd_loadcontext(filepath)
            if loaded is not None:
                messages = loaded
            continue

        messages = compact_context(messages)
        messages.append({"role": "user", "content": _strip_surrogates(user_input)})
        turn_start_len = len(messages)  # 记录本轮开始位置，用于错误回滚

        while True:
            result = llm_chat(messages, tools=TOOLS)
            if result.error is not None:
                handle_error(result.error)
                messages = messages[:turn_start_len]
                break
            if not execute_tools(messages, result, TOOL_MAP):
                # 无 tool_calls，result.content 即为最终回复
                break

        # 打印最终回复
        reply_text = extract_content(result)
        if reply_text:
            print(f"Agent：{_normalize_text(reply_text)}")


# ============================================================================
# 入口
# ============================================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="liAgent — 交互模式")
    parser.add_argument("--prompt", "-p", type=str, help="单次执行提示词（等价于 onepass.py -p）")
    parser.add_argument("--info", action="store_true", help="显示 Agent 信息和工具列表")
    parser.add_argument("--soul", "-s", type=str, default=None, help="指定 SOUL.md 文件路径")
    parser.add_argument("--env", "-e", type=str, default=None, help="指定 .env 文件路径")
    parser.add_argument("--savecontext", type=str, default=None, help="LLM 处理完提示词后保存上下文")
    parser.add_argument("--loadcontext", type=str, default=None, help="从指定 JSON 文件加载上下文")
    parser.add_argument("--compact", action="store_true", help="强制压缩上下文")
    args = parser.parse_args()

    # .env 覆盖
    if args.env:
        env_path = os.path.abspath(args.env)
        if os.path.exists(env_path):
            llm._load_env(env_path, override=True)
            print(f"[info] 使用自定义 env 文件: {env_path}")
        else:
            print(f"[warn] env 文件不存在: {env_path}，继续使用已加载的环境变量")

    # SOUL 路径
    if args.soul:
        import llm_adapter
        llm_adapter.EFF_SOUL_PATH = args.soul
        print(f"[info] 使用自定义 SOUL 文件: {args.soul}")

    # --loadcontext
    init_messages = None
    if args.loadcontext:
        loaded = cmd_loadcontext(args.loadcontext)
        if loaded is not None:
            init_messages = loaded

    # --info
    if args.info:
        loaded_skills = load_skills()
        register_skill_tools()
        print(f"=== liAgent 信息 ===")
        print(f"Provider: {llm.LLM_PROVIDER()}")
        print(f"Model: {llm.LLM_MODEL()}  (temperature={llm.LLM_TEMPERATURE()})")
        print(f"LLM Timeout: {llm.LLM_TIMEOUT()}s")
        print(f"Skills: {loaded_skills}")
        print(f"Tools: {len(TOOLS)} 个（{len(TOOLS) - len(loaded_skills)} 个内置 + {len(loaded_skills)} 个 skill）")
        for t in TOOLS:
            print(f"  - {t['function']['name']}")
        exit(0)

    # --prompt（单次执行模式，委托给 onepass.py）
    if args.prompt:
        messages = init_messages if init_messages is not None else []
        sys_msg = make_system_message()
        if sys_msg and not messages:
            messages.append(sys_msg)
        messages = compact_context(messages, force=args.compact)
        messages.append({"role": "user", "content": _strip_surrogates(args.prompt)})
        turn_start_len = len(messages)

        while True:
            result = llm_chat(messages, tools=TOOLS)
            if result.error is not None:
                handle_error(result.error)
                messages = messages[:turn_start_len]
                break
            if not execute_tools(messages, result, TOOL_MAP):
                break

        reply_text = extract_content(result)
        if reply_text:
            print(f"[reply] {_normalize_text(reply_text)}")

        if args.savecontext:
            cmd_savecontext(messages, args.savecontext)
        exit(0)

    # 默认进入交互循环
    chat_loop(init_messages)
