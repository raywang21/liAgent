import json
import os
import subprocess
import traceback
import yaml

import numpy as np
import llm  # LLM 抽象层（唯一需要判断 Provider 的地方）

from openai import OpenAI
from sentence_transformers import SentenceTransformer, util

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
def read_file(file_path: str) -> str:
    """读取本地文件内容"""
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return f"文件不存在：{file_path}"
    except PermissionError:
        return f"无权限读取：{file_path}"


def write_file(file_path: str, content: str) -> str:
    """写入内容到本地文件"""
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
        return f"文件写入成功，路径：{file_path}"
    except PermissionError:
        return f"无权限写入：{file_path}"
    except OSError as e:
        return f"写入失败：{e}"


def edit_file(file_path: str, old_text: str, new_text: str) -> str:
    """精准修改文件中的特定文本（old_text → new_text）"""
    # 1. 检查文件是否存在
    if not os.path.isfile(file_path):
        return f"❌ 文件不存在：{file_path}"

    # 2. 读取文件内容
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
    except PermissionError:
        return f"❌ 无权限读取：{file_path}"

    # 3. 检查 old_text 是否存在
    if old_text not in content:
        preview = old_text[:50] + "..." if len(old_text) > 50 else old_text
        return f"❌ 未找到要替换的文本：'{preview}'"

    # 4. 检查 old_text 是否唯一（防止误替换多处）
    count = content.count(old_text)
    if count > 1:
        return f"❌ 文本在文件中出现多次（{count}处），请用 write_file 整文件覆写"

    # 5. 执行替换（count=1 确保只替换第一处）
    new_content = content.replace(old_text, new_text, 1)

    # 6. 写回文件
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(new_content)
    except PermissionError:
        return f"❌ 写入失败（权限不足）：{file_path}"
    except OSError as e:
        return f"❌ 写入失败：{e}"

    # 7. 返回成功信息
    return f"✅ 文件已修改：{file_path}"


def shell_exec(command: str) -> str:
    """执行 shell 命令（仅用于安全环境，禁止执行未知命令）"""
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=300)
        return f"执行结果：\nstdout:{result.stdout}\nstderr:{result.stderr}"
    except Exception as e:
        return f"命令执行失败：{str(e)}"


# ============================================================================
# Skill 系统
# ============================================================================

# 全局 skill 注册表
skill_meta: dict = {}
_skills_registered = False  # 防止重复注册


def parse_skill_md(path: str):
    """解析 SKILL.md，返回 (frontmatter_dict, body_string)"""
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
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


def register_skill_tools():
    """将所有已加载的 skill 注册为 LLM 工具（幂等：重复调用无副作用）"""
    global _skills_registered
    if _skills_registered:
        return
    existing_names = {t["function"]["name"] for t in TOOLS}
    for skill_name, meta in skill_meta.items():
        tool_name = f"skill_{meta['name']}"
        if tool_name in existing_names:
            continue
        read_file_hint = (
            f"如需完整使用说明（包括命令示例、参数说明等），"
            f"请调用 read_file 工具读取：{{\"file_path\": \"skills/{skill_name}/SKILL.md\"}}"
        )
        full_description = f"{meta['description']}\n\n{read_file_hint}"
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
                    "args": {"type": "string", "description": "Skill arguments as a single string. Include all flags and options."}
                },
                "required": ["args"]
            }
        tool_def = {"type": "function", "function": {"name": tool_name, "description": full_description, "parameters": params}}
        TOOLS.append(tool_def)
        TOOL_MAP[tool_name] = lambda args=None, sn=skill_name, **kwargs: skill_invoke(sn, args, kwargs)
    _skills_registered = True


def skill_invoke(skill_name: str, args: str = None, kwargs: dict = None) -> str:
    meta = skill_meta.get(skill_name)
    if not meta:
        return f"Skill {skill_name} not found"
    scripts_dir = os.path.join(meta["dir"], "scripts")
    if not os.path.isdir(scripts_dir):
        return f"Skill {skill_name} has no scripts/ directory"

    def shell_quote(s):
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

    executables = []
    for f in os.listdir(scripts_dir):
        fp = os.path.join(scripts_dir, f)
        if os.path.isfile(fp) and (f.endswith(".py") or f.endswith(".sh") or os.access(fp, os.X_OK)):
            executables.append((fp, f))
    if not executables:
        return f"Skill {skill_name} has no executable scripts"
    script, script_name = sorted(executables)[0]

    if script_name.endswith(".py"):
        cmd_str = f'python3 "{script}" {args}'
    elif script_name.endswith(".sh"):
        cmd_str = f'bash "{script}" {args}'
    else:
        cmd_str = f'"{script}" {args}'
    try:
        result = subprocess.run(cmd_str, capture_output=True, text=True, timeout=300, shell=True)
        output = result.stdout if result.returncode == 0 else result.stderr
        return output if output else f"(exit code {result.returncode}, no output)"
    except subprocess.TimeoutExpired:
        return f"Skill {skill_name} timed out after 30s"
    except Exception as e:
        return f"Skill {skill_name} error: {e}"


# ============================================================================
# LLM 配置（从 llm.py 透传）
# ============================================================================
LLM_PROVIDER = llm.LLM_PROVIDER()
LLM_MODEL    = llm.LLM_MODEL()
LLM_TIMEOUT  = llm.LLM_TIMEOUT()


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
            "name": "edit_file",
            "description": "精准修改文件中的特定文本（old_text → new_text）。适用于少量文本的精确替换。old_text 必须在文件中唯一匹配，否则返回错误提示。",
            "parameters": {"type": "object", "properties": {"file_path": {"type": "string", "description": "要修改的文件路径（绝对路径或相对执行目录）"}, "old_text": {"type": "string", "description": "文件中存在的原文（必须精确匹配，含空格/换行）"}, "new_text": {"type": "string", "description": "替换后的新内容"}}, "required": ["file_path", "old_text", "new_text"]}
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
            "parameters": {"type": "object", "properties": {"content": {"type": "string", "description": "要记住的内容"}}, "required": ["content"]}
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_long_memory",
            "description": "当用户提到要回忆什么东西时，检索记忆",
            "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "检索关键词"}}, "required": ["query"]}
        }
    }
]

TOOL_MAP = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,
    "shell_exec": shell_exec,
    "save_long_memory": save_long_memory,
    "query_long_memory": query_long_memory
}


# ============================================================================
# 上下文压缩
# ============================================================================
def make_system_message(soul_path: str = None) -> dict | None:
    msg = llm.LLMAdapter.make_system_message(
        soul_path=soul_path,
        default_soul=_SOUL_FILE,
        eff_soul=EFF_SOUL_PATH,
    )
    if msg:
        from datetime import datetime
        today = datetime.now().strftime("%Y-%m-%d")
        msg["content"] = msg["content"].rstrip() + f"\n\n当前日期：{today}"
    return msg


def _strip_surrogates(text: str) -> str:
    """移除 Unicode 非法代理码点（U+D800..U+DFFF），防止 SDK 编码时报 surrogates not allowed"""
    import re
    return re.sub(r'[\ud800-\udfff]', '', text)


def _normalize_text(text: str) -> str:
    if not text:
        return ""
    import re
    text = re.sub(r'\n\s*\n', '\n', text)
    text = re.sub(r'(?<=[^\s])\n(?=[^\s])', '', text)
    text = re.sub(r' +', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    return text.strip()


def compact_context(messages: list, force: bool = False):
    """
    压缩对话历史，保留 system 消息，将非 system 消息压缩为一条摘要。

    force=False（默认）：阈值触发， history JSON 超过 context 70% 才压缩
    force=True：跳过阈值检查，强制压缩（手动 /compact 或 --compact 用）
    """
    adapter = llm.get_llm_adapter()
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


# ============================================================================
# 上下文管理命令
# ============================================================================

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
        preview = llm.LLMAdapter.extract_preview(m.get("content", ""))
        print(f"  [{i}] {role}: \"{preview}\"")


def cmd_savecontext(messages: list, filepath: str = None) -> str:
    """保存 messages 到 JSON，附加 Provider 元数据"""
    import time
    if not filepath:
        filepath = f"context_{time.strftime('%Y%m%d_%H%M%S')}.json"
    filepath = os.path.abspath(filepath)  # 统一按执行目录解析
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


def cmd_loadcontext(filepath: str) -> list | None:
    """从 JSON 加载 messages，校验 Provider 是否匹配"""
    filepath = os.path.abspath(filepath)  # 统一按执行目录解析
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as e:
        print(f"❌ 加载失败：{e}")
        return None
    saved_provider = payload.get("provider", "unknown")
    if saved_provider != llm.LLM_PROVIDER():
        print(f"❌ Provider 不匹配：保存时为 {saved_provider}，当前为 {llm.LLM_PROVIDER()}")
        print(f"   请切换回 {saved_provider} 后再加载，或开启新对话。")
        return None
    messages = payload.get("messages", [])
    print(f"✅ 已加载 {len(messages)} 条消息（Provider={saved_provider}）")
    return messages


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


# ============================================================================
# LLM 工具调用处理（chat_loop 和 args.prompt 共用）
# ============================================================================
def process_result(messages: list, result: llm.NormalizedResult) -> tuple[list, str | None]:
    """处理一次 LLM 调用结果，统一接口
    - 有 tool_calls：执行工具，追加消息，返回 (messages, None)
    - 无 tool_calls：直接追加 assistant 回复，返回 (messages, reply_text)
    """
    if not result.tool_calls:
        reply = result.content
        messages.append({"role": "assistant", "content": _strip_surrogates(reply) if reply else reply})
        return messages, reply

    adapter = llm.get_llm_adapter()
    adapter.append_assistant_message(messages, result)

    results = {}
    for tc in result.tool_calls:
        args = adapter.normalize_tool_args(tc)
        t_result = TOOL_MAP[tc.name](**args)
        print(f"[tool] {tc.name}: {args}")
        print(f"[tool result] {t_result[:200] if t_result else '(empty)'}")
        results[tc.id] = _strip_surrogates(t_result) if t_result else t_result

    adapter.append_tool_results(messages, result.tool_calls, results)
    return messages, None


# ============================================================================
# 对话主循环
# ============================================================================
def chat_loop(init_messages: list = None):
    print("=== 极简Agent启动成功，输入/quit退出, 输入/compact压缩上下文, 输入/clear清空上下文 ===")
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

    def _ctx_usage(messages: list) -> tuple[int, int, float]:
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

    while True:
        _len, _thresh, _pct = _ctx_usage(messages)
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
        messages.append({"role": "user", "content": _strip_surrogates(user_input)})
        turn_start_len = len(messages)  # 记录本轮开始位置，用于错误回滚

        while True:
            try:
                result = llm.llm_chat(messages, tools=TOOLS)
            except UnicodeEncodeError as e:
                err = e
                hint = _api_error_hint(str(err))
                print(f"Agent：❌ {type(err).__name__}：{err}")
                print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
                if hint:
                    print(f"Agent：💡 {hint}")
                print("Agent：回到交互界面，请重试。")
                messages = messages[:turn_start_len]
                break
            if result.error is not None:
                err = result.error
                hint = _api_error_hint(str(err))
                print(f"Agent：❌ {type(err).__name__}：{err}")
                print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
                if hint:
                    print(f"Agent：💡 {hint}")
                print("Agent：回到交互界面，请重试。")
                messages = messages[:turn_start_len]  # 截断到本轮开始，丢弃所有中间状态
                break
            messages, reply = process_result(messages, result)
            if reply is not None:
                break

        if result.error is not None:
            continue

        print(f"Agent：{_normalize_text(reply)}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="liAgent — Minimal AI Agent with Skills")
    parser.add_argument("--prompt", "-p", type=str, help="单次执行提示词（直接调用 LLM）")
    parser.add_argument("--skill", nargs=2, metavar=("SKILL", "ARGS"),
                        help="直接调用 skill，跳过 LLM。例：--skill calc '2+2*3'")
    parser.add_argument("--list-skills", "-l", action="store_true", help="列出已加载的 skills")
    parser.add_argument("--info", action="store_true", help="显示 Agent 信息和工具列表")
    parser.add_argument("--soul", "-s", type=str, default=None,
                        help="指定 SOUL.md 文件路径（替代默认的 ./SOUL.md）")
    parser.add_argument("--env", "-e", type=str, default=None,
                        help="指定 .env 文件路径（替代默认的 ./env）")
    parser.add_argument("--savecontext", type=str, default=None,
                        help="LLM 处理完当前提示词后，将上下文保存到指定 JSON 文件")
    parser.add_argument("--loadcontext", type=str, default=None,
                        help="在 LLM 处理之前，从指定 JSON 文件覆盖式加载上下文")
    parser.add_argument("--compact", action="store_true",
                        help="强制压缩上下文（跳过阈值检查，在 --loadcontext 之后执行）")
    args = parser.parse_args()

    # 重新加载指定的 .env 文件（覆盖默认 .env）
    if args.env:
        import pathlib
        env_path = pathlib.Path(args.env).resolve()
        if env_path.exists():
            llm._load_env(str(env_path), override=True)
            print(f"[info] 使用自定义 env 文件: {env_path}")
        else:
            print(f"[warn] env 文件不存在: {env_path}，继续使用已加载的环境变量")

    EFF_SOUL_PATH = args.soul
    if EFF_SOUL_PATH:
        print(f"[info] 使用自定义 SOUL 文件: {EFF_SOUL_PATH}")

    # --loadcontext：在一切开始前从文件覆盖式加载上下文
    init_messages = None
    if args.loadcontext:
        loaded = cmd_loadcontext(args.loadcontext)
        if loaded is not None:
            init_messages = loaded
        else:
            # Provider 不匹配或加载失败时，保持当前上下文不变
            print("[warn] loadcontext 失败，当前上下文保持不变")

    loaded_skills = load_skills()
    register_skill_tools()

    if args.info:
        print(f"=== liAgent 信息 ===")
        print(f"Provider: {llm.LLM_PROVIDER()}")
        print(f"Model: {LLM_MODEL}  (temperature={llm.LLM_TEMPERATURE()})")
        print(f"LLM Timeout: {llm.LLM_TIMEOUT()}s")
        print(f"Skills: {loaded_skills}")
        print(f"Tools: {len(TOOLS)} 个（{len(TOOLS) - len(loaded_skills)} 个内置 + {len(loaded_skills)} 个 skill）")
        for t in TOOLS:
            print(f"  - {t['function']['name']}")
        exit(0)

    if args.list_skills:
        print(f"已加载 {len(loaded_skills)} 个 skills:")
        for name in loaded_skills:
            for sn, m in skill_meta.items():
                if m["name"] == name:
                    desc = m["description"][:60].replace("\n", " ")
                    print(f"  • {name}: {desc}...")
        exit(0)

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
        print(f">>> 调用 skill_{skill_key}(args=\"{skill_args}\")")
        result = skill_invoke(matched, args=skill_args)
        print(f"Result: {result}")
        exit(0)

    if args.prompt:
        print(f"[prompt] {args.prompt}")
        messages = init_messages if init_messages else []
        sys_msg = make_system_message()
        if sys_msg and not messages:
            messages.append(sys_msg)
        if args.compact:
            messages = compact_context(messages, force=True)
        messages.append({"role": "user", "content": _strip_surrogates(args.prompt)})
        while True:
            try:
                result = llm.llm_chat(messages, tools=TOOLS)
            except UnicodeEncodeError as e:
                err = e
                hint = _api_error_hint(str(err))
                print(f"❌ {type(err).__name__}：{err}")
                print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
                if hint:
                    print(f"💡 {hint}")
                break
            if result.error is not None:
                err = result.error
                hint = _api_error_hint(str(err))
                print(f"❌ {type(err).__name__}：{err}")
                print(f"[traceback]\n{traceback.format_exception(type(err), err, err.__traceback__)}")
                if hint:
                    print(f"💡 {hint}")
                break
            messages, reply = process_result(messages, result)
            if reply is not None:
                print(f"[reply] {_normalize_text(reply)}")
                break
        if args.savecontext:
            cmd_savecontext(messages, args.savecontext)
        exit(0)

    chat_loop(init_messages)
