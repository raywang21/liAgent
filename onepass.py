#!/usr/bin/env python3
"""
onepass.py — 单次执行入口

等价于原 main.py 的 --prompt 模式，但专注于脚本/命令行调用场景。

用法：
    python onepass.py -p "你的问题"
    python onepass.py -p "..." --savecontext hist.json
    python onepass.py -p "..." --loadcontext hist.json
    python onepass.py --info
    python onepass.py -l
"""

import argparse
import os
import sys

# 路径：支持从 liAgent/ 目录执行
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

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
from context import compact_context, cmd_savecontext, cmd_loadcontext
from context import cmd_context, cmd_savecontext, cmd_loadcontext, ctx_usage


# ============================================================================
# Agent 循环
# ============================================================================
def agent_loop(messages: list) -> str | None:
    """执行 onepass 循环，返回最终回复文本。出错返回 None。"""
    from agent_core import execute_tools

    while True:
        result = llm_chat(messages, tools=TOOLS)
        if result.error is not None:
            handle_error(result.error)
            return None
        if not execute_tools(messages, result, TOOL_MAP):
            return extract_content(result)


# ============================================================================
# 主入口
# ============================================================================
if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser(description="liAgent — 单次执行模式")
    parser.add_argument("--prompt", "-p", type=str, help="单次执行提示词")
    parser.add_argument("--skill", nargs=2, metavar=("SKILL", "ARGS"),
                        help="直接调用 skill，跳过 LLM。例：--skill calc '2+2*3'")
    parser.add_argument("--list-skills", "-l", action="store_true", help="列出已加载的 skills")
    parser.add_argument("--info", action="store_true", help="显示 Agent 信息和工具列表")
    parser.add_argument("--soul", "-s", type=str, default=None,
                        help="指定 SOUL.md 文件路径")
    parser.add_argument("--env", "-e", type=str, default=None,
                        help="指定 .env 文件路径")
    parser.add_argument("--savecontext", type=str, default=None,
                        help="处理完提示词后，将上下文保存到指定 JSON 文件")
    parser.add_argument("--loadcontext", type=str, default=None,
                        help="在 LLM 处理之前，从指定 JSON 文件加载上下文")
    parser.add_argument("--compact", action="store_true",
                        help="强制压缩上下文（跳过阈值检查）")
    args = parser.parse_args()

    # .env 覆盖
    if args.env:
        env_path = os.path.abspath(args.env)
        if os.path.exists(env_path):
            llm._load_env(env_path, override=True)
            print(f"[info] 使用自定义 env 文件: {env_path}")
        else:
            print(f"[warn] env 文件不存在: {env_path}")

    # SOUL 路径
    if args.soul:
        import llm_adapter
        llm_adapter.EFF_SOUL_PATH = args.soul
        print(f"[info] 使用自定义 SOUL 文件: {args.soul}")

    # 加载 skills
    loaded_skills = load_skills()
    register_skill_tools()

    # --loadcontext
    init_messages = None
    if args.loadcontext:
        loaded = cmd_loadcontext(args.loadcontext)
        if loaded is not None:
            init_messages = loaded

    # --info
    if args.info:
        print(f"=== liAgent 信息 ===")
        print(f"Provider: {llm.LLM_PROVIDER()}")
        print(f"Model: {llm.LLM_MODEL()}  (temperature={llm.LLM_TEMPERATURE()})")
        print(f"LLM Timeout: {llm.LLM_TIMEOUT()}s")
        print(f"Skills: {loaded_skills}")
        print(f"Tools: {len(TOOLS)} 个（{len(TOOLS) - len(loaded_skills)} 个内置 + {len(loaded_skills)} 个 skill）")
        for t in TOOLS:
            print(f"  - {t['function']['name']}")
        exit(0)

    # --list-skills
    if args.list_skills:
        print(f"已加载 {len(loaded_skills)} 个 skills:")
        for name in loaded_skills:
            for sn, m in skill_meta.items():
                if m["name"] == name:
                    desc = m["description"][:60].replace("\n", " ")
                    print(f"  • {name}: {desc}...")
        exit(0)

    # --skill（跳过 LLM，直接调用 skill）
    if args.skill:
        skill_key, skill_args = args.skill
        matched = None
        for sn, m in skill_meta.items():
            if m["name"] == skill_key:
                matched = sn
                break
        if not matched:
            print(f"❌ 未找到 skill: {skill_key}，已加载: {loaded_skills}")
            exit(1)
        from tools import skill_invoke
        print(f">>> 调用 skill_{skill_key}(args=\"{skill_args}\")")
        result = skill_invoke(matched, args=skill_args)
        print(f"Result: {result}")
        exit(0)

    # --prompt
    if args.prompt:
        messages = init_messages if init_messages is not None else []
        sys_msg = make_system_message()
        if sys_msg and not messages:
            messages.append(sys_msg)
        messages = compact_context(messages, force=args.compact)
        messages.append({"role": "user", "content": _strip_surrogates(args.prompt)})

        reply = agent_loop(messages)

        if reply is not None:
            print(f"[reply] {_normalize_text(reply)}")

        if args.savecontext:
            cmd_savecontext(messages, args.savecontext)
        exit(0)

    # 无参数：打印帮助
    parser.print_help()
