"""
tools.py — 工具注册表和工具函数

从 main.py 提取，所有内置工具和 skill 相关逻辑集中在此。
"""

import json
import os
import subprocess
import yaml
import numpy as np

from llm_adapter import _strip_surrogates, extract_preview

# ============================================================================
# 向量记忆库
# ============================================================================
LONG_MEMORY_DB = "long_memory_db.json"
_embedding_model = None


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
    if not os.path.isfile(file_path):
        return f"❌ 文件不存在：{file_path}"
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
    except PermissionError:
        return f"❌ 无权限读取：{file_path}"
    if old_text not in content:
        preview = old_text[:50] + "..." if len(old_text) > 50 else old_text
        return f"❌ 未找到要替换的文本：'{preview}'"
    count = content.count(old_text)
    if count > 1:
        return f"❌ 文本在文件中出现多次（{count}处），请用 write_file 整文件覆写"
    new_content = content.replace(old_text, new_text, 1)
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(new_content)
    except PermissionError:
        return f"❌ 写入失败（权限不足）：{file_path}"
    except OSError as e:
        return f"❌ 写入失败：{e}"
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
skill_meta: dict = {}
_skills_registered = False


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
# 上下文压缩
# ============================================================================
def compact_context(messages: list, force: bool = False):
    """
    压缩对话历史，保留 system 消息，将非 system 消息压缩为一条摘要。
    """
    import llm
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
# 工具注册表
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
