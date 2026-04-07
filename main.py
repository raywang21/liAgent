import json
import os
import subprocess
import yaml

from openai import OpenAI
from sentence_transformers import SentenceTransformer, util
import numpy as np

# --------------------------------------------------------------------------
# 加载 .env 环境变量文件
# --------------------------------------------------------------------------
_env_file = os.path.join(os.path.dirname(__file__), ".env")
if os.path.exists(_env_file):
    with open(_env_file, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            # 去掉值中的 inline 注释（# 后面的内容）
            val = val.strip().split("#")[0].strip()
            os.environ[key] = val

# --------------------------------------------------------------------------
# 加载 SOUL.md（人设规则）
# --------------------------------------------------------------------------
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

# CLI soul 文件路径（解析 args 后覆盖，None 表示使用默认 SOUL.md）
EFF_SOUL_PATH = None

# ============================================================================
# 长期记忆向量库
# ============================================================================
LONG_MEMORY_DB = "long_memory_db.json"
_embedding_model = None  # lazy load


def _get_embedding_model():
    global _embedding_model
    if _embedding_model is None:
        print("[info] 加载 embedding 模型（首次较慢）...", file=sys.stderr)
        from sentence_transformers import SentenceTransformer
        _embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
    return _embedding_model


def load_memory_db():
    try:
        with open(LONG_MEMORY_DB, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {"docs": [], "embeddings": []}


def save_memory_db(data):
    with open(LONG_MEMORY_DB, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def save_long_memory(content: str) -> str:
    data = load_memory_db()
    data["docs"].append(content)
    emb = _get_embedding_model()
    data["embeddings"].append(emb.encode(content).astype(np.float32).tolist())
    save_memory_db(data)
    return f"✅ 记忆已保存：{content[:30]}..."


def query_long_memory(query: str, top_k=2) -> str:
    data = load_memory_db()
    docs = data["docs"]
    embs = data["embeddings"]
    if not docs:
        return "暂无长期记忆"
    q_emb = _get_embedding_model().encode(query).astype(np.float32)
    db_embs = np.array(embs, dtype=np.float32)
    scores = np.dot(q_emb, db_embs.T) / (np.linalg.norm(q_emb) * np.linalg.norm(db_embs, axis=1) + 1e-8)
    top_idx = np.argsort(scores)[::-1][:top_k]
    memories = [docs[i] for i in top_idx if scores[i] > 0.5]
    if not memories:
        return "未找到相关记忆"
    return "📌 相关记忆：\n" + "\n".join(memories)


# ============================================================================
# 内置工具函数
# ============================================================================
def is_task_done(task: str, tool_results: str) -> str:
    """
    判断任务是否已完成（自主循环核心工具）。

    当所有工具调用结束后，模型调用此工具进行自我判断。
    返回格式：done|<总结>|<理由>  或  continue|<未完成原因>|<建议下一步>
    """
    prompt = f"""你是一个任务完成判断专家。

原始任务：{task}

工具执行结果汇总：
{tool_results}

请严格判断：任务是否已完整完成？

完成标准（必须全部满足）：
1. 用户的问题已经被完整回答
2. 所有必要的工具调用已执行
3. 结果已准备好返回给用户

如果已完成，返回：
done|<简洁总结>|<判断理由>

如果未完成（缺少信息、结果不够、需要进一步操作等），返回：
continue|<未完成原因>|<建议的下一步动作>

直接返回以上格式，不要有其他解释文字。"""

    # 用独立的 LLM 调用做自我判断，不用再传 tools
    done_llm = llm_chat([{"role": "user", "content": prompt}])
    return (done_llm["content"] or "").strip()


# ============================================================================
def read_file(file_path: str) -> str:
    """读取本地文件内容"""
    with open(file_path, "r", encoding="utf-8") as f:
        return f.read()


def write_file(file_path: str, content: str) -> str:
    """写入内容到本地文件"""
    with open(file_path, "w", encoding="utf-8") as f:
        f.write(content)
    return f"文件写入成功，路径：{file_path}"


def shell_exec(command: str) -> str:
    """执行 shell 命令（仅用于安全环境，禁止执行未知命令）"""
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=10)
        return f"执行结果：\nstdout:{result.stdout}\nstderr:{result.stderr}"
    except Exception as e:
        return f"命令执行失败：{str(e)}"


# ============================================================================
# Skill 系统
# ============================================================================

# 全局 skill 注册表
skill_meta: dict = {}
_skills_registered = False  # 防止重复注册


# --------------------------------------------------------------------------
# SKILL.md 解析
# --------------------------------------------------------------------------
def parse_skill_md(path: str):
    """解析 SKILL.md，返回 (frontmatter_dict, body_string)"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    # Split: ---frontmatter---body
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content.strip()

    fm_text = parts[1].strip()
    body = parts[2].strip()

    try:
        frontmatter = yaml.safe_load(fm_text) or {}
    except yaml.YAMLError:
        frontmatter = {}

    return frontmatter, body


# --------------------------------------------------------------------------
# Skill 发现与加载
# --------------------------------------------------------------------------
def load_skills():
    """扫描 skills/ 目录，加载所有有效的 skill"""
    skills_dir = os.path.join(os.path.dirname(__file__), "skills")
    loaded = []

    if not os.path.isdir(skills_dir):
        print(f"⚠️  skills/ 目录不存在: {skills_dir}")
        return loaded

    for entry in os.listdir(skills_dir):
        skill_path = os.path.join(skills_dir, entry)
        if not os.path.isdir(skill_path):
            continue

        skmd = os.path.join(skill_path, "SKILL.md")
        if not os.path.exists(skmd):
            continue

        try:
            frontmatter, body = parse_skill_md(skmd)
            name = frontmatter.get("name")
            description = frontmatter.get("description", "")

            if not name:
                print(f"⚠️  Skill {entry} 缺少 name 字段，跳过")
                continue

            skill_meta[entry] = {
                "dir": skill_path,
                "name": name,
                "description": description,
                "homepage": frontmatter.get("homepage", ""),
                "metadata": frontmatter.get("metadata", {}),
                "body": body,
            }
            print(f"✅ Loaded skill: {name}")
            loaded.append(name)

        except Exception as e:
            print(f"⚠️  Skill {entry} 加载失败: {e}")
            continue

    return loaded


# --------------------------------------------------------------------------
# Skill 工具注册
# --------------------------------------------------------------------------
def register_skill_tools():
    """将所有已加载的 skill 注册为 LLM 工具（幂等：重复调用无副作用）"""
    global _skills_registered
    if _skills_registered:
        return  # 已注册过，直接跳过

    # 预防性去重：跳过已存在的 tool name
    existing_names = {t["function"]["name"] for t in TOOLS}

    for skill_name, meta in skill_meta.items():
        tool_name = f"skill_{meta['name']}"
        if tool_name in existing_names:
            continue  # 跳过已注册的工具

        # 拼接完整 description（description + read_file 提示，不再塞入 body）
        # 按需加载：LLM 看到提示后会主动 read_file 获取完整 SKILL.md
        read_file_hint = (
            f"如需完整使用说明（包括命令示例、参数说明等），"
            f"请调用 read_file 工具读取：{{\"file_path\": \"skills/{skill_name}/SKILL.md\"}}"
        )
        full_description = f"{meta['description']}\n\n{read_file_hint}"

        # opensearch skill 特殊：支持 size/top 参数（LLM 经常想把 size 放在 JSON 外面）
        if meta["name"] == "opensearch":
            params = {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list-indices", "get-mapping", "search", "get-doc", "cluster-health", "cat", "count", "index-stats"]},
                    "index": {"type": "string", "description": "Target index name"},
                    "pattern": {"type": "string"},
                    "query": {"type": "string", "description": "Query JSON string (must be valid JSON, include size/from inside the JSON under the 'query' key)"},
                    "size": {"type": "integer", "description": "Number of results to return. IMPORTANT: place inside 'query' JSON, e.g. --query '{\"query\":{\"match_all\":{}}, \"size\":10}'"},
                    "from": {"type": "integer"},
                    "doc_id": {"type": "string"},
                    "cat_target": {"type": "string"},
                },
                "required": ["action"]
            }
        else:
            params = {
                "type": "object",
                "properties": {
                    "args": {
                        "type": "string",
                        "description": "Skill arguments as a single string. Include all flags and options."
                    }
                },
                "required": ["args"]
            }

        tool_def = {
            "type": "function",
            "function": {
                "name": tool_name,
                "description": full_description,
                "parameters": params
            }
        }
        TOOLS.append(tool_def)

        # 闭包安全注册，用默认参数 sn=skill_name 捕获当前值
        # 支持两种调用方式：
        #   skill_opensearch(args="--action list-indices")  ← 标准方式
        #   skill_opensearch(action="list-indices")         ← LLM 自由发挥方式
        TOOL_MAP[tool_name] = lambda args=None, sn=skill_name, **kwargs: skill_invoke(sn, args, kwargs)

    _skills_registered = True


# --------------------------------------------------------------------------
# Skill 执行
# --------------------------------------------------------------------------
def skill_invoke(skill_name: str, args: str = None, kwargs: dict = None) -> str:
    """执行指定 skill 的 helper 脚本

    支持两种调用方式：
      skill_invoke("calc", args="2+2*3")
      skill_invoke("opensearch", kwargs={"action": "list-indices"})
    """
    meta = skill_meta.get(skill_name)
    if not meta:
        return f"Skill {skill_name} not found"

    scripts_dir = os.path.join(meta["dir"], "scripts")
    if not os.path.isdir(scripts_dir):
        return f"Skill {skill_name} has no scripts/ directory"

    # 从 kwargs 重建 args 字符串：action="list-indices" → "--action list-indices"
    # 也支持 '--action' = "list-indices"（LLM 自由发挥时 key 已含 --）
    # 注意：JSON 值中的双引号需要特殊处理，避免 shell 转义问题
    # 策略：把所有值整体用单引号包裹；JSON 值内的单引号替换为 '\''（shell 续写）
    def shell_quote(s):
        """把字符串安全地包裹在单引号中，处理值内嵌单引号的情况"""
        s = str(s).replace("'", "'\\''")
        return f"'{s}'"

    if kwargs:
        reconstructed = []
        for k, v in kwargs.items():
            k_norm = k.lstrip("-")
            if v is True:
                reconstructed.append(f"--{k_norm}")
            elif v is not False and v is not None:
                reconstructed.append(f"--{k_norm}")
                reconstructed.append(shell_quote(v))
        if args:
            reconstructed.append(shell_quote(args))
        args = " ".join(reconstructed)
    elif not args:
        args = ""

    # 发现可执行文件：.py, .sh, 或有 executable 位的文件
    executables = []
    for f in os.listdir(scripts_dir):
        fp = os.path.join(scripts_dir, f)
        if os.path.isfile(fp) and (f.endswith(".py") or f.endswith(".sh") or os.access(fp, os.X_OK)):
            executables.append((fp, f))

    if not executables:
        return f"Skill {skill_name} has no executable scripts"

    # 按文件名排序，取第一个
    script, script_name = sorted(executables)[0]

    # 构建命令
    # 注意：args 中可能包含 JSON 等复杂字符串（如 {"match_all": {}}），
    # 不能用 str.split() 或 shlex.split() 拆分（会破坏 JSON）。
    # 改用 shell=True，让 shell 正确处理引用和空格。
    # args 来自 LLM（受信任输出），非用户输入，安全性可控。
    if script_name.endswith(".py"):
        cmd_str = f'python3 "{script}" {args}'
    elif script_name.endswith(".sh"):
        cmd_str = f'bash "{script}" {args}'
    else:
        cmd_str = f'"{script}" {args}'

    try:
        result = subprocess.run(cmd_str, capture_output=True, text=True, timeout=30, env=os.environ, shell=True, stdin=subprocess.DEVNULL)
        output = result.stdout if result.returncode == 0 else result.stderr
        return output if output else f"(exit code {result.returncode}, no output)"
    except subprocess.TimeoutExpired:
        return f"Skill {skill_name} timed out after 30s"
    except Exception as e:
        return f"Skill {skill_name} error: {e}"


# ============================================================================
# LLM 配置（统一格式，OpenAI / Anthropic 通用）
# ============================================================================
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openai")  # openai | anthropic
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1")
LLM_API_KEY  = os.environ.get("LLM_API_KEY", "")
LLM_MODEL    = os.environ.get("LLM_MODEL", "deepseek-chat")
LLM_TEMPERATURE = float(os.environ.get("LLM_TEMPERATURE", "0.0"))
LLM_TIMEOUT  = int(os.environ.get("LLM_TIMEOUT", "30"))

if LLM_PROVIDER == "anthropic":
    import anthropic
    client = anthropic.Anthropic(
        api_key=LLM_API_KEY,
        base_url=LLM_BASE_URL if LLM_BASE_URL else None,
    )
else:
    client = OpenAI(
        base_url=LLM_BASE_URL,
        api_key=LLM_API_KEY,
    )

# ============================================================================
# LLM 统一调用接口（OpenAI / Anthropic 双格式支持）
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


def parse_anthropic_tool_calls(response) -> tuple[list, str]:
    """解析 Anthropic 响应中的工具调用
    返回: (tool_calls_list, text_content)
    tool_calls_list 元素: {"name": str, "arguments": dict, "id": str}
    """
    tool_calls = []
    text_parts = []
    stop_reason = getattr(response, "stop_reason", None)

    for block in response.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "tool_use":
            tool_calls.append({
                "name": block.name,
                "arguments": block.input,
                "id": block.id,
            })
    return tool_calls, "\n".join(text_parts), stop_reason


def llm_chat(messages: list, tools: list = None, temperature: float = None) -> dict:
    """统一对话接口，屏蔽 OpenAI / Anthropic 格式差异
    返回: {"content": str|None, "tool_calls": list|None, "raw": response}
    """
    eff_temp = temperature if temperature is not None else LLM_TEMPERATURE

    if LLM_PROVIDER == "anthropic":
        system_msg = next((m for m in messages if m["role"] == "system"), None)
        history = [m for m in messages if m["role"] != "system"]
        anthropic_tools = convert_tools_to_anthropic(tools) if tools else None

        response = client.messages.create(
            model=LLM_MODEL,
            system=system_msg["content"] if system_msg else "",
            messages=history,
            tools=anthropic_tools,
            temperature=eff_temp,
            max_tokens=4096,
            timeout=LLM_TIMEOUT,
        )
        tool_calls, text_parts, stop_reason = parse_anthropic_tool_calls(response)
        # 分离 text 和 tool_use blocks
        text_block = [{"type": "text", "text": t} for t in text_parts if t]
        tool_blocks = [{"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]} for tc in tool_calls]
        assistant_content = tool_blocks + text_block  # tool_use 放前面，text 放后面（Anthropic 惯例）
        return {
            "content": "\n".join(text_parts) if text_parts else None,
            "tool_calls": tool_calls if tool_calls else None,
            "stop_reason": stop_reason,
            "raw": response,
            "assistant_content": assistant_content,  # 用于直接拼入 messages 历史
        }
    else:
        params = {
            "model": LLM_MODEL,
            "messages": messages,
            "temperature": eff_temp,
            "timeout": LLM_TIMEOUT,
        }
        if tools:
            params["tools"] = tools
            params["tool_choice"] = "auto"
        response = client.chat.completions.create(**params)
        msg = response.choices[0].message
        return {
            "content": msg.content,
            "tool_calls": msg.tool_calls if hasattr(msg, "tool_calls") and msg.tool_calls else None,
            "raw": msg,
        }


# ============================================================================
# 工具注册表（内置工具 + 动态 skill 工具）
# ============================================================================
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取本地文件内容",
            "parameters": {"type": "object", "properties": {"file_path": {"type": "string", "description": "要读取的文件路径"}}, "required": ["file_path"]}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "写入内容到本地文件",
            "parameters": {"type": "object", "properties": {"file_path": {"type": "string", "description": "要写入的文件路径"}, "content": {"type": "string", "description": "要写入的内容"}}, "required": ["file_path", "content"]}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "shell_exec",
            "description": "执行shell命令",
            "parameters": {"type": "object", "properties": {"command": {"type": "string", "description": "要执行的shell命令"}}, "required": ["command"]}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_long_memory",
            "description": "当用户提到需要记忆什么东西时，保存下来",
            "parameters": {
                "type": "object",
                "properties": {"content": {"type": "string", "description": "要记住的内容"}},
                "required": ["content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_long_memory",
            "description": "当用户提到要回忆什么东西时，检索记忆",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "检索关键词"}},
                "required": ["query"]
            }
        }
    },
]

TOOL_MAP = {
    "read_file": read_file,
    "write_file": write_file,
    "shell_exec": shell_exec,
    "save_long_memory": save_long_memory,
    "query_long_memory": query_long_memory,
}


# ============================================================================
# 上下文压缩
# ============================================================================
def make_system_message(soul_path: str = None) -> dict:
    """返回 SOUL.md 对应的 system 消息，始终保持在 messages 首位
    soul_path: 指定文件路径，None 则用默认 ./SOUL.md
    """
    path = soul_path or (EFF_SOUL_PATH if EFF_SOUL_PATH else _SOUL_FILE)
    if not os.path.exists(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        content = f.read().strip()
    if not content:
        return None
    return {"role": "system", "content": content}


def _normalize_text(text: str) -> str:
    """清理 MiniMax 等模型输出中字符间多余空格/换行的干扰"""
    if not text:
        return ""
    import re
    # 把字符间多余的换行和空格压缩为单个换行或空格
    text = re.sub(r'\n\s*\n', '\n', text)        # 多余空行
    text = re.sub(r'(?<=[^\s])\n(?=[^\s])', '', text)  # 字符间单个换行
    text = re.sub(r' +', ' ', text)             # 多余空格
    text = re.sub(r' *\n *', '\n', text)       # 换行两边的空格
    return text.strip()


def compact_context(messages: list):
    """上下文压缩：system 消息永远保留，只压缩对话历史"""
    system_msgs = [m for m in messages if m.get("role") == "system"]
    history = [m for m in messages if m.get("role") != "system"]

    history_json = json.dumps(history, ensure_ascii=False)
    if len(history_json) <= 100:
        return system_msgs + history  # 无需压缩

    compact_prompt = f"将以下对话历史压缩为精简摘要，保留核心信息和关键事实，去除冗余（比如调用工具过程），压缩后不能超过100个字符：\n{history_json}"
    compact_response = llm_chat([{"role": "user", "content": compact_prompt}])
    compressed = [{"role": "assistant", "content": f"【历史对话摘要】{compact_response['content']}"}]
    return system_msgs + compressed


# ============================================================================
# 上下文管理命令
# ============================================================================

def cmd_context(messages: list):
    """打印当前 messages 摘要，不修改状态"""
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
    def _get_preview(content):
        """从 content 中提取预览字符串，支持 str 或 list（Anthropic content blocks）"""
        if isinstance(content, list):
            # Anthropic content blocks：提取 text 和 tool_use
            parts = []
            for b in content:
                if isinstance(b, dict):
                    if b.get("type") == "text":
                        parts.append(b.get("text", ""))
                    elif b.get("type") == "tool_use":
                        parts.append(f"[tool_use:{b.get('name','')}]")
            raw = " ".join(parts)
        else:
            raw = str(content) if content else ""
        return raw[:80].replace("\n", " ") + ("..." if len(raw) > 80 else "")

    for i, m in enumerate(messages):
        role = m.get("role", "?")
        content = m.get("content", "")
        preview = _get_preview(content)
        print(f"  [{i}] {role}: \"{preview}\"")


def cmd_savecontext(messages: list, filepath: str = None) -> str:
    """保存 messages 到 JSON 文件，返回实际保存路径"""
    import time
    if not filepath:
        filepath = f"context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    payload = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "description": "手动保存的对话上下文",
        "messages": messages
    }
    try:
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        total_chars = len(json.dumps(payload, ensure_ascii=False))
        print(f"✅ 已保存 {len(messages)} 条消息到 {filepath}（{total_chars} chars）")
        return filepath
    except Exception as e:
        print(f"❌ 保存失败：{e}")
        return ""


def cmd_loadcontext(filepath: str) -> list:
    """从 JSON 文件加载 messages，按原样加载，不做任何自动补充"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            payload = json.load(f)
        messages = payload.get("messages", [])
    except Exception as e:
        print(f"❌ 加载失败：{e}")
        return None  # None 表示失败，chat_loop 不修改 messages

    print(f"✅ 已加载 {len(messages)} 条消息（覆盖当前上下文）")
    return messages


# ============================================================================
# 对话主循环
# ============================================================================
def chat_loop():
    # 启动时加载 skill
    print("=== 极简Agent启动成功，输入/quit退出, 输入/compact压缩上下文, 输入/clear清空上下文 ===")
    print("正在加载 skills...")
    loaded_skills = load_skills()
    register_skill_tools()
    if loaded_skills:
        print(f"✅ 共加载 {len(loaded_skills)} 个 skills: {', '.join(loaded_skills)}")
    else:
        print("⚠️  未加载任何 skills（skills/ 目录为空或格式不对）")

    messages = []
    sys_msg = make_system_message()
    if sys_msg:
        messages.append(sys_msg)

    while True:
        user_input = input("\n你：").strip()
        if user_input == "/quit":
            print("Agent：再见！")
            break
        if user_input == "/compact":
            messages = compact_context(messages)
            print("Agent：上下文压缩完成！")
            continue
        if user_input == "/clear":
            messages = []
            if sys_msg:
                messages.append(sys_msg)
            print("Agent：上下文已清空！")
            continue

        # ---- 上下文管理命令 ----
        if user_input.startswith("/context"):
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
        messages.append({"role": "user", "content": user_input})

        tool_results_history = []
        while True:
            result = llm_chat(messages, tools=TOOLS)
            tool_calls = result["tool_calls"]

            if not tool_calls:
                # 无工具调用 → is_task_done 自我判断
                done_result = is_task_done(user_input, "\n".join(tool_results_history))
                done_line = done_result.strip().split("\n")[0]
                if done_line.startswith("done|"):
                    print(f"Agent：{_normalize_text(result['content'] or '')}")
                elif done_line.startswith("continue|"):
                    print(f"[is_task_done] 🔄 继续：{done_result}")
                    messages.append({"role": "user", "content": f"[任务判断]: {done_result}"})
                    continue
                else:
                    print(f"Agent：{_normalize_text(result['content'] or '')}")
                break

            if LLM_PROVIDER == "anthropic":
                messages.append({"role": "assistant", "content": result.get("assistant_content") or [{"type": "text", "text": result["content"] or ""}]})
            else:
                messages.append(result["raw"].to_dict())

            result_blocks = []
            for tc in tool_calls:
                if LLM_PROVIDER == "anthropic":
                    tool_name, tool_args, tool_id = tc["name"], tc["arguments"], tc["id"]
                else:
                    tool_name, tool_args, tool_id = tc.function.name, json.loads(tc.function.arguments), tc.id
                tool_result = TOOL_MAP[tool_name](**tool_args)
                tool_results_history.append(f"[{tool_name}]: {tool_result}")
                print(f"Agent：调用工具{tool_name}({tool_args}) -> {tool_result}")
                if LLM_PROVIDER == "anthropic":
                    result_blocks.append({"type": "tool_result", "tool_use_id": tool_id, "content": tool_result})
                else:
                    messages.append({"role": "tool", "tool_call_id": tool_id, "name": tool_name, "content": tool_result})

            if LLM_PROVIDER == "anthropic":
                messages.append({"role": "user", "content": result_blocks})


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="liAgent — Minimal AI Agent with Skills")
    parser.add_argument("--prompt", "-p", type=str, help="单次执行提示词（直接调用 LLM）")
    parser.add_argument("--skill", nargs=2, metavar=("SKILL", "ARGS"),
                        help="直接调用 skill，跳过 LLM。例：--skill calc '2+2*3'")
    parser.add_argument("--list-skills", "-l", action="store_true", help="列出已加载的 skills")
    parser.add_argument("--info", action="store_true", help="显示 Agent 信息和工具列表")
    parser.add_argument("--temperature", "-T", type=float, default=None,
                        help="覆盖 .env 中的 LLM_TEMPERATURE（仅 -p 模式生效）")
    parser.add_argument("--soul", "-s", type=str, default=None,
                        help="指定 SOUL.md 文件路径（替代默认的 ./SOUL.md）")
    args = parser.parse_args()

    # 指定 soul 文件路径（CLI 优先，否则用默认 SOUL.md）
    EFF_SOUL_PATH = args.soul
    if EFF_SOUL_PATH:
        print(f"[info] 使用自定义 SOUL 文件: {EFF_SOUL_PATH}")

    # 启动时加载 skills
    loaded_skills = load_skills()
    register_skill_tools()

    if args.info:
        print(f"=== liAgent 信息 ===")
        print(f"Model: {LLM_MODEL}  (temperature={LLM_TEMPERATURE})")
        print(f"LLM Timeout: {LLM_TIMEOUT}s")
        print(f"Skills: {loaded_skills}")
        print(f"Tools: {len(TOOLS)} 个（{len(TOOLS) - len(loaded_skills)} 个内置 + {len(loaded_skills)} 个 skill）")
        for t in TOOLS:
            print(f"  - {t['function']['name']}")
        exit(0)

    if args.list_skills:
        print(f"已加载 {len(loaded_skills)} 个 skills:")
        for name in loaded_skills:
            meta = None
            for sn, m in skill_meta.items():
                if m["name"] == name:
                    meta = m
                    break
            if meta:
                desc = meta["description"][:60].replace("\n", " ")
                print(f"  • {name}: {desc}...")
        exit(0)

    if args.skill:
        skill_key, skill_args = args.skill
        # 找 skill_key 对应的 skill_meta key
        matched = None
        for sn, m in skill_meta.items():
            if m["name"] == skill_key:
                matched = sn
                break
        if not matched:
            print(f"❌ 未找到 skill: {skill_key}，已加载: {loaded_skills}")
            exit(1)
        print(f">>> 调用 skill_{skill_key}(args=\"{skill_args}\")")
        result = skill_invoke(matched, args=skill_args)
        print(f"Result: {result}")
        exit(0)

    if args.prompt:
        eff_temp = args.temperature if args.temperature is not None else LLM_TEMPERATURE
        print(f"[prompt] {args.prompt}  (temperature={eff_temp})")
        messages = []
        sys_msg = make_system_message()
        if sys_msg:
            messages.append(sys_msg)
        messages.append({"role": "user", "content": args.prompt})
        try:
            original_task = args.prompt
            tool_results_history = []  # 记录所有工具执行结果，供 is_task_done 使用
            while True:
                result = llm_chat(messages, tools=TOOLS, temperature=eff_temp)

                if not result["tool_calls"]:
                    # 无工具调用 → is_task_done 自我判断
                    done_result = is_task_done(original_task, "\n".join(tool_results_history))
                    print(f"[is_task_done] {done_result}")
                    done_line = done_result.strip().split("\n")[0]
                    if done_line.startswith("done|"):
                        print(f"✅ 任务完成")
                        print(f"[reply] {_normalize_text(result['content'] or '')}")
                        break
                    elif done_line.startswith("continue|"):
                        print(f"🔄 继续执行：{done_result}")
                        messages.append({"role": "user", "content": f"[任务判断]: {done_result}"})
                    else:
                        print(f"[reply] {_normalize_text(result['content'] or '')}")
                        break

                # 追加 assistant 消息
                if LLM_PROVIDER == "anthropic":
                    messages.append({"role": "assistant", "content": result.get("assistant_content") or [{"type": "text", "text": result["content"] or ""}]})
                else:
                    messages.append(result["raw"].to_dict())

                # 执行工具
                result_blocks = []
                for tc in result["tool_calls"]:
                    if LLM_PROVIDER == "anthropic":
                        t_name, t_args, t_id = tc["name"], tc["arguments"], tc["id"]
                    else:
                        t_name, t_args, t_id = tc.function.name, json.loads(tc.function.arguments), tc.id
                    print(f"[tool] {t_name}: {t_args}")
                    t_result = TOOL_MAP[t_name](**t_args)
                    print(f"[tool result] {t_result[:200]}")
                    tool_results_history.append(f"[{t_name}]: {t_result}")
                    if LLM_PROVIDER == "anthropic":
                        result_blocks.append({"type": "tool_result", "tool_use_id": t_id, "content": t_result})
                    else:
                        messages.append({"role": "tool", "tool_call_id": t_id, "name": t_name, "content": t_result})

                if LLM_PROVIDER == "anthropic":
                    messages.append({"role": "user", "content": result_blocks})

        except Exception as e:
            print(f"❌ LLM 调用失败: {e}")
        exit(0)

    # 无参数 → 交互模式
    chat_loop()
