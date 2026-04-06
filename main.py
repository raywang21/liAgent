import json
from openai import OpenAI
from sentence_transformers import SentenceTransformer, util
import numpy as np

# 长期记忆向量库
LONG_MEMORY_DB = "long_memory_db.json"
# 向量化模型（轻量级，CPU可跑）
# embedding_model = SentenceTransformer('all-MiniLM-L6-v2', device='cuda')
embedding_model = SentenceTransformer('all-MiniLM-L6-v2')

# 加载记忆库
def load_memory_db():
    try:
        with open(LONG_MEMORY_DB, "r", encoding="utf-8") as f:
            return json.load(f)
    except:
        return {"docs": [], "embeddings": []}

# 保存记忆库
def save_memory_db(data):
    with open(LONG_MEMORY_DB, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

# 工具1：保存长期记忆（LLM自主调用）
def save_long_memory(content: str) -> str:
    data = load_memory_db()
    data["docs"].append(content)
    data["embeddings"].append(embedding_model.encode(content).astype(np.float32).tolist())
    save_memory_db(data)
    return f"✅ 记忆已保存：{content[:30]}..."

# 工具2：检索相关记忆（LLM自主调用）
def query_long_memory(query: str, top_k=2) -> str:
    data = load_memory_db()
    docs = data["docs"]
    embs = data["embeddings"]
    if not docs:
        return "暂无长期记忆"
    q_emb = embedding_model.encode(query).astype(np.float32)
    db_embs = np.array(embs, dtype=np.float32)
    scores = np.dot(q_emb, db_embs.T) / (np.linalg.norm(q_emb) * np.linalg.norm(db_embs, axis=1) + 1e-8)
    print(scores)
    top_idx = np.argsort(scores)[::-1][:top_k]
    memories = [docs[i] for i in top_idx if scores[i] > 0.5]
    if not memories:
        return "未找到相关记忆"
    return "📌 相关记忆：\n" + "\n".join(memories)

# 工具定义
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
    """执行shell命令（仅用于安全环境，禁止执行未知命令）"""
    import subprocess
    try:
        result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=10)
        return f"执行结果：\nstdout:{result.stdout}\nstderr:{result.stderr}"
    except Exception as e:
        return f"命令执行失败：{str(e)}"

# 工具注册：LLM需要的函数描述格式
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
    }
]

# 工具执行映射
TOOL_MAP = {
    "read_file": read_file,
    "write_file": write_file,
    "shell_exec": shell_exec,
    "save_long_memory": save_long_memory,
    "query_long_memory": query_long_memory
}
client = OpenAI(base_url='http://localhost:11434/v1/', api_key='ollama-local')  # 大家按需修改为自己的大模型
MODEL ="qwen2.5:3b"
#"qwen3.5:4b"
#client = OpenAI(base_url='https://api.deepseek.com/v1', api_key='sk-f9c64fcbb45f4709ab553c45f8653f67')  # 大家按需修改为自己的大模型
#MODEL ="deepseek-chat" 
#deepseek-reasoner

# 压缩上下文
def compact_context(messages : list):
    message_json = json.dumps(messages, ensure_ascii=False)
    if len(message_json) <= 100:
        return messages
    
    compact_prompt = f"将以下对话历史压缩为精简摘要，保留核心信息和关键事实，去除冗余（比如调用工具过程），压缩后不能超过100个字符：\n{message_json}"
    compact_response = client.chat.completions.create(model=MODEL, messages=[{"role": "user", "content": compact_prompt}])
    return [{"role": "assistant", "content": f"【历史对话摘要】{compact_response.choices[0].message.content}"}]

# 对话主循环
def chat_loop():
    print("=== 极简Agent启动成功，输入/quit退出, 输入/compact压缩上下文, 输入/clear清空上下文 ===")
    # 维护对话上下文，实现短期记忆
    messages = []
    while True:
        user_input = input("\n你：").strip()
        # 退出指令
        if user_input == "/quit":
            print("Agent：再见！")
            break
        if user_input == "/compact":
            messages = compact_context(messages)
            print("Agent：上下文压缩完成！")
            continue
        if user_input == "/clear":
            messages = []
            print("Agent：上下文已清空！")
            continue
        # 调用大模型，判断是否需要压缩上下文
        messages = compact_context(messages)
        # 加入用户输入到上下文
        messages.append({"role": "user", "content": user_input})
        while True:
            # 调用大模型，判断是否需要调用工具
            response = client.chat.completions.create(model=MODEL, messages=messages, tools=TOOLS, tool_choice="auto")
            message = response.choices[0].message
            # 第二步：如果有工具调用，执行工具
            if hasattr(message, 'tool_calls') and message.tool_calls:
                messages.append(message.to_dict())
                # 遍历执行所有工具调用
                for tool_call in message.tool_calls:
                    tool_name = tool_call.function.name
                    tool_args = json.loads(tool_call.function.arguments)
                    # 执行工具
                    tool_result = TOOL_MAP[tool_name](**tool_args)
                    # 把工具结果返回给LLM，开启下一次循环
                    messages.append({"role": "tool", "tool_call_id": tool_call.id, "name": tool_name, "content": tool_result})
                    print(f"Agent：调用工具{tool_name}({tool_args}) -> {tool_result}")
            else:
                # 无工具调用，直接取回复
                reply = message.content
                break
        # 加入模型回复到上下文，完成记忆闭环
        messages.append({"role": "assistant", "content": reply})
        print(f"Agent：{reply}")

if __name__ == "__main__":
    chat_loop()