"""
llm.py — LLM 抽象层

对应用程序屏蔽 OpenAI / Anthropic 的格式差异。
Provider 由 .env 的 LLM_PROVIDER 环境变量决定（openai | anthropic）。
应用层代码不出现任何 LLM_PROVIDER 判断。
"""
import os
import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

# ============================================================================
# 加载 .env（让 llm.py 独立可用）
# ============================================================================
def _load_env(env_file: str = None, *, override: bool = False):
    """加载 .env 文件到环境变量
    env_file:  explicit path, None = 默认 .env（与 main.py 同目录）
    override:  False = setdefault（保留已有变量）；True = 强制覆盖（--env 参数用）
    """
    path = env_file or os.path.join(os.path.dirname(__file__), ".env")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().split("#")[0].strip()
                if override:
                    os.environ[key] = val
                else:
                    os.environ.setdefault(key, val)

_load_env()  # 默认加载（main.py 在 argparse 后会决定是否覆盖）

# ============================================================================
# 配置（始终从环境变量实时读取，不缓存）
# ============================================================================
def LLM_PROVIDER(): return os.environ.get("LLM_PROVIDER", "openai")
def LLM_BASE_URL(): return os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
def LLM_API_KEY(): return os.environ.get("LLM_API_KEY", "")
def LLM_MODEL(): return os.environ.get("LLM_MODEL", "deepseek-chat")
def LLM_TEMPERATURE(): return float(os.environ.get("LLM_TEMPERATURE")) if os.environ.get("LLM_TEMPERATURE") is not None else None
def LLM_TIMEOUT(): return int(os.environ.get("LLM_TIMEOUT", "30"))

# ============================================================================
# Model → Context Window 映射表（单位：token）
# ============================================================================
MODEL_CONTEXT_WINDOWS = {
    # OpenAI
    "gpt-4o": 128000,
    "gpt-4o-mini": 128000,
    "gpt-4-turbo": 128000,
    "gpt-4": 8192,
    "gpt-3.5-turbo": 16385,
    # Anthropic
    "claude-3-5-sonnet": 200000,
    "claude-3-5-haiku": 200000,
    "claude-3-opus": 200000,
    "claude-3-sonnet": 200000,
    "claude-3-haiku": 200000,
    # MiniMax
    "MiniMax-M2.7": 128000,
    "MiniMax-M2.1": 128000,
    "MiniMax-M1": 128000,
    # DeepSeek
    "deepseek-chat": 64000,
    "deepseek-coder": 128000,
    # 通义
    "qwen-plus": 32768,
    "qwen-turbo": 8192,
    # 硅基流动等兼容 OpenAI 格式
    "Pro/deepseek-ai/DeepSeek-V3": 64000,
    "Pro/deepseek-ai/DeepSeek-R1": 64000,
}

def LLM_CONTEXT_WINDOW():
    """
    获取当前模型的上下文窗口大小（token）。
    优先级：环境变量 LLM_CONTEXT_WINDOW > 硬编码映射表 > 默认保守值 6000。
    """
    # 显式配置优先
    override = os.environ.get("LLM_CONTEXT_WINDOW")
    if override:
        return int(override)
    # 映射表次之
    model = LLM_MODEL()
    return MODEL_CONTEXT_WINDOWS.get(model, 6000)

# ============================================================================
# 统一返回值结构
# ============================================================================

@dataclass
class ToolCall:
    """统一工具调用格式，无论哪家 Provider"""
    name: str
    arguments: dict    # 参数始终是 dict（非 JSON 字符串）
    id: str


@dataclass
class NormalizedResult:
    """
    llm_chat() 的统一返回格式，对应用层屏蔽 OpenAI / Anthropic 差异。
    - content:     纯文本回复（始终为 str 或 None）
    - tool_calls: 统一结构的工具调用列表
    - stop_reason: stop 原因（end_turn / stop_sequence 等）
    - raw:        原始响应对象（保留给调试用）
    - error:      异常对象（始终为 Exception 或 None）
    """
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    stop_reason: str | None = None
    raw: Any = None
    error: Exception | None = None


# ============================================================================
# LLM 客户端初始化
# ============================================================================

_client = None
_client_provider = None  # track which provider the cached client is for

def get_client():
    """Return a LLM client, re-initializing if LLM_PROVIDER has changed (supports hot-reload after .env load)"""
    global _client, _client_provider
    current_provider = os.environ.get("LLM_PROVIDER", "openai")
    current_base = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com")
    current_key = os.environ.get("LLM_API_KEY", "")

    if _client is None or _client_provider != current_provider:
        if current_provider == "anthropic":
            import anthropic as _anthropic
            _client = _anthropic.Anthropic(
                api_key=current_key,
                base_url=current_base if current_base else None,
            )
        else:
            from openai import OpenAI as _OpenAI
            _client = _OpenAI(
                base_url=current_base,
                api_key=current_key,
            )
        _client_provider = current_provider
    return _client


# ============================================================================
# 工具格式转换（OpenAI → Anthropic）
# ============================================================================

def convert_tools_to_anthropic(tools: list) -> list:
    """将 OpenAI 格式工具列表转换为 Anthropic 格式"""
    result = []
    for t in tools:
        fn = t.get("function", {})
        params = fn.get("parameters", {})
        result.append({
            "name": fn["name"],
            "description": fn.get("description", ""),
            "input_schema": {
                "type": "object",
                "properties": params.get("properties", {}),
                "required": params.get("required", [])
            }
        })
    return result


def parse_anthropic_tool_calls(response) -> tuple[list[ToolCall], str]:
    """解析 Anthropic 响应中的工具调用"""
    tool_calls = []
    text_parts = []

    for block in response.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "tool_use":
            tool_calls.append(ToolCall(
                name=block.name,
                arguments=block.input,
                id=block.id,
            ))

    stop_reason = getattr(response, "stop_reason", None)
    return tool_calls, "\n".join(text_parts), stop_reason


# ============================================================================
# LLMAdapter 抽象基类
# ============================================================================

class LLMAdapter(ABC):
    @property
    @abstractmethod
    def provider(self) -> str:
        """返回 Provider 标识字符串（'openai' | 'anthropic'）"""

    # --------------------------------------------------------------------------
    # 核心对话
    # --------------------------------------------------------------------------
    @abstractmethod
    def chat(self, messages: list, tools: list | None, temperature: float | None,
             timeout: int | None) -> NormalizedResult:
        """发送对话请求，返回统一格式结果"""

    # --------------------------------------------------------------------------
    # 消息历史操作
    # --------------------------------------------------------------------------
    @abstractmethod
    def append_assistant_message(self, messages: list, result: NormalizedResult) -> None:
        """将 assistant 消息追加到 messages 历史（格式自适配）"""

    @abstractmethod
    def append_tool_results(self, messages: list, tool_calls: list[ToolCall],
                             results: dict[str, str]) -> None:
        """将工具执行结果追加到 messages（格式自适配）"""

    # --------------------------------------------------------------------------
    # 工具调用解析
    # --------------------------------------------------------------------------
    @abstractmethod
    def normalize_tool_args(self, tool_call: ToolCall) -> dict:
        """从 ToolCall 中提取参数字典（子类可按需调整）"""

    # --------------------------------------------------------------------------
    # 静态工具
    # --------------------------------------------------------------------------
    @staticmethod
    def extract_preview(content: str | list | None) -> str:
        """从任意格式的 content 提取预览字符串"""
        if not content:
            return ""
        if isinstance(content, str):
            return content[:80].replace("\n", " ") + ("..." if len(content) > 80 else "")
        # list → Anthropic blocks
        parts = []
        for b in content:
            if isinstance(b, dict):
                if b.get("type") == "text":
                    parts.append(b.get("text", ""))
                elif b.get("type") == "tool_use":
                    parts.append(f"[tool_use:{b.get('name', '')}]")
                elif b.get("type") == "tool_result":
                    tool_content = b.get("content", "")
                    snippet = tool_content[:40] if isinstance(tool_content, str) else str(tool_content)[:40]
                    parts.append(f"[tool_result:{snippet}]")
        raw = " ".join(parts)
        return raw[:80].replace("\n", " ") + ("..." if len(raw) > 80 else "")

    @staticmethod
    def extract_system_message(messages: list) -> dict | None:
        """从 messages 中提取 system 消息"""
        return next((m for m in messages if m.get("role") == "system"), None)

    @staticmethod
    def make_system_message(soul_path: str | None = None,
                             default_soul: str = "SOUL.md",
                             eff_soul: str | None = None) -> dict | None:
        """加载 SOUL.md 文件，返回 system 消息
        soul_path:  直接指定路径（最高优先级）
        default_soul:  未指定时用的默认文件名（相对目录）
        eff_soul:     EFF_SOUL_PATH 全局变量值（None 则用 default_soul）
        """
        if soul_path:
            path = soul_path
        else:
            eff = eff_soul or os.environ.get("EFF_SOUL_PATH")
            path = eff if eff else default_soul
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            return None
        return {"role": "system", "content": content}


# ============================================================================
# OpenAI 适配器
# ============================================================================

class OpenAIAdapter(LLMAdapter):
    provider = "openai"

    def chat(self, messages, tools, temperature, timeout=None):
        client = get_client()
        eff_temp = temperature if temperature is not None else LLM_TEMPERATURE()
        eff_timeout = timeout if timeout is not None else LLM_TIMEOUT()
        params = {
            "model": LLM_MODEL(),
            "messages": messages,
            "timeout": eff_timeout,
        }
        if eff_temp is not None:
            params["temperature"] = eff_temp
        if tools:
            params["tools"] = tools
            params["tool_choice"] = "auto"

        response = client.chat.completions.create(**params)
        msg = response.choices[0].message

        tool_calls = []
        for tc in (msg.tool_calls or []):
            tool_calls.append(ToolCall(
                name=tc.function.name,
                arguments=json.loads(tc.function.arguments),  # string → dict
                id=tc.id,
            ))

        return NormalizedResult(
            content=msg.content,
            tool_calls=tool_calls,
            stop_reason=response.choices[0].finish_reason,
            raw=msg,
        )

    def append_assistant_message(self, messages, result: NormalizedResult):
        # OpenAI 直接用 to_dict() 格式
        messages.append(result.raw.to_dict())

    def append_tool_results(self, messages, tool_calls: list[ToolCall], results: dict[str, str]):
        # OpenAI：每条结果独立成一条 role=tool 消息
        tc_map = {tc.id: tc.name for tc in tool_calls}
        for t_id, t_result in results.items():
            messages.append({
                "role": "tool",
                "tool_call_id": t_id,
                "name": tc_map.get(t_id, ""),
                "content": t_result,
            })

    def normalize_tool_args(self, tool_call: ToolCall) -> dict:
        return tool_call.arguments


# ============================================================================
# Anthropic 适配器
# ============================================================================

class AnthropicAdapter(LLMAdapter):
    provider = "anthropic"

    def chat(self, messages, tools, temperature, timeout=None):
        client = get_client()
        eff_temp = temperature if temperature is not None else LLM_TEMPERATURE()
        eff_timeout = timeout if timeout is not None else LLM_TIMEOUT()
        system_msg = self.extract_system_message(messages)
        history = [m for m in messages if m["role"] != "system"]
        anthropic_tools = convert_tools_to_anthropic(tools) if tools else None

        kwargs = {
            "model": LLM_MODEL(),
            "system": system_msg["content"] if system_msg else "",
            "messages": history,
            "tools": anthropic_tools,
            "max_tokens": 4096,
            "timeout": eff_timeout,
        }
        if eff_temp is not None:
            kwargs["temperature"] = eff_temp
        response = client.messages.create(**kwargs)

        tool_calls, text_parts, stop_reason = parse_anthropic_tool_calls(response)
        return NormalizedResult(
            content="\n".join(text_parts) if text_parts else None,
            tool_calls=tool_calls,
            stop_reason=stop_reason,
            raw=response,
        )

    def append_assistant_message(self, messages, result: NormalizedResult):
        # Anthropic：assistant content 是 blocks 列表
        content = []
        for tc in result.tool_calls:
            content.append({
                "type": "tool_use",
                "id": tc.id,
                "name": tc.name,
                "input": tc.arguments,
            })
        if result.content:
            content.append({"type": "text", "text": result.content})
        messages.append({"role": "assistant", "content": content})

    def append_tool_results(self, messages, tool_calls: list[ToolCall], results: dict[str, str]):
        # Anthropic：所有结果合并进一条 user 消息的 content 列表
        blocks = []
        for t_id, t_result in results.items():
            blocks.append({
                "type": "tool_result",
                "tool_use_id": t_id,
                "content": t_result,
            })
        messages.append({"role": "user", "content": blocks})

    def normalize_tool_args(self, tool_call: ToolCall) -> dict:
        return tool_call.arguments


# ============================================================================
# 工厂函数
# ============================================================================

_llm_adapter: LLMAdapter | None = None


def get_llm_adapter() -> LLMAdapter:
    """返回当前配置的 LLM 适配器（单例）"""
    global _llm_adapter
    if _llm_adapter is None:
        if LLM_PROVIDER() == "anthropic":
            _llm_adapter = AnthropicAdapter()
        else:
            _llm_adapter = OpenAIAdapter()
    return _llm_adapter


# ============================================================================
# 对外统一接口（应用层调用入口）
# ============================================================================

def llm_chat(messages: list, tools: list | None = None,
              temperature: float | None = None,
              timeout: int | None = None) -> NormalizedResult:
    """统一对话接口，屏蔽 OpenAI / Anthropic 格式差异。异常不抛，返回 NormalizedResult(error=...)"""
    try:
        return get_llm_adapter().chat(messages, tools, temperature, timeout)
    except Exception as e:
        return NormalizedResult(content=None, error=e)
