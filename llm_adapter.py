"""
llm_adapter.py — LLM API 调用封装

从 main.py 提取，所有 LLM 相关调用集中在此。
"""

import json
import os
import re
import sys
import traceback
from datetime import datetime

import llm  # LLM 抽象层

# ============================================================================
# 路径和 SOUL
# ============================================================================
_SOUL_FILE = os.path.join(os.path.dirname(__file__), "SOUL.md")
SOUL_CONTENT = ""
if os.path.exists(_SOUL_FILE):
    with open(_SOUL_FILE, "r", encoding="utf-8") as f:
        SOUL_CONTENT = f.read().strip()
    if SOUL_CONTENT:
        print(f"[info] SOUL.md loaded ({len(SOUL_CONTENT)} chars)")
    else:
        print("[warn] SOUL.md is empty, skipping")
else:
    print("[warn] SOUL.md not found, running without permanent rules")

# 动态 SOUL 路径（由 main.py / onepass.py 传入）
EFF_SOUL_PATH = None

# ============================================================================
# System Message
# ============================================================================
def make_system_message(soul_path: str = None) -> dict | None:
    """构建 system message，注入当前日期。"""
    msg = llm.LLMAdapter.make_system_message(
        soul_path=soul_path,
        default_soul=_SOUL_FILE,
        eff_soul=EFF_SOUL_PATH,
    )
    if msg:
        today = datetime.now().strftime("%Y-%m-%d")
        msg["content"] = msg["content"].rstrip() + f"\n\n当前日期：{today}"
    return msg

# ============================================================================
# 文本清洗
# ============================================================================
def _strip_surrogates(text: str) -> str:
    """移除 Unicode 非法代理码点（U+D800..U+DFFF），防止 SDK 编码时报 surrogates not allowed"""
    return re.sub(r'[\ud800-\udfff]', '', text)


def _normalize_text(text) -> str:
    """规范化文本格式"""
    if not isinstance(text, str):
        return ""
    text = re.sub(r'\n\s*\n', '\n', text)
    text = re.sub(r'(?<=[^\s])\n(?=[^\s])', '', text)
    text = re.sub(r' +', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    return text.strip()


def extract_content(result) -> str | None:
    """
    从 LLM 返回的 content 中提取纯文本。
    支持两种格式：
    - 普通字符串：直接返回
    - MiniMax 列表格式：[{'type': 'text', 'text': '...'}, ...] → 拼接 text 字段
    """
    content = result.content
    if content is None:
        return None
    if isinstance(content, str):
        return content
    # MiniMax 等 provider 返回 content blocks 列表
    if isinstance(content, list):
        texts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text", "")
                if t:
                    texts.append(t)
        return "\n".join(texts) if texts else None
    return str(content)

# ============================================================================
# 错误提示
# ============================================================================
def _api_error_hint(err_str: str) -> str:
    """根据错误信息返回用户友好的提示"""
    if "520" in err_str or "500" in err_str:
        return "LLM 服务端（API Provider）偶发不稳定，可稍后重试。"
    if "401" in err_str or "unauthorized" in err_str.lower():
        return "API 认证失败，请检查 API Key 配置是否正确。"
    if "403" in err_str:
        return "API 无权限访问，请确认账户状态或配额。"
    if "429" in err_str or "rate_limit" in err_str.lower():
        return "请求频率超限，请稍后重试或降低调用频率。"
    if "timeout" in err_str.lower():
        return "请求超时，可尝试简化请求或检查网络状况。"
    if "connection" in err_str.lower() or "network" in err_str.lower():
        return "网络连接异常，请检查网络后重试。"
    return ""


def handle_error(err: Exception) -> str:
    """打印错误和提示，返回提示文本（供调用方打印）"""
    hint = _api_error_hint(str(err))
    print(f"Agent：❌ {type(err).__name__}：{err}")
    print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
    if hint:
        print(f"Agent：💡 {hint}")
    return hint

# ============================================================================
# LLM 调用（标准化接口）
# ============================================================================
def llm_chat(messages: list, tools: list = None):
    """调用 LLM，返回 NormalizedResult"""
    return llm.llm_chat(messages, tools=tools)


def normalize_tool_args(tool_call) -> dict:
    """从 tool_call 中提取参数字典"""
    adapter = llm.get_llm_adapter()
    return adapter.normalize_tool_args(tool_call)


def append_assistant_message(messages: list, result):
    """将 assistant 消息追加到 messages"""
    adapter = llm.get_llm_adapter()
    adapter.append_assistant_message(messages, result)


def append_tool_results(messages: list, tool_calls, results: dict):
    """将工具结果追加到 messages"""
    adapter = llm.get_llm_adapter()
    adapter.append_tool_results(messages, tool_calls, results)


def extract_preview(content: str) -> str:
    """从 content 中提取预览文本"""
    return llm.LLMAdapter.extract_preview(content)
