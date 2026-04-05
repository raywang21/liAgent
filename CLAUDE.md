# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

This is a minimal AI Agent (`liAgent`) built with Python. It uses a local LLM (via Ollama) with function-calling capability to interact through a chat loop, with both short-term (in-memory context) and long-term (vector-based memory) memory systems.

## Running the Agent
已经用Miniconda 新建了环境
conda create -n liagent python=3.10 -y
执行时先激活环境
conda activate liagent
然后再执行

```bash
python main.py
```

Requires:
- Ollama running locally with `deepseek-r1:1.5b` or `qwen3.5:4b` model
- Python packages: `openai`, `sentence-transformers`, `numpy`

## Architecture

**Single-file design** (`main.py`):

- **LLM Backend**: Configured for Ollama at `http://localhost:11434/v1/` (line 130). Change `MODEL` variable to switch models.
- **Tool System**: Five registered tools (`TOOLS` + `TOOL_MAP`):
  - `read_file` / `write_file` — local file operations
  - `shell_exec` — run shell commands (10s timeout)
  - `save_long_memory` / `query_long_memory` — vector-based long-term memory using `all-MiniLM-L6-v2`
- **Memory**: Long-term memory stored in `long_memory_db.json` (vector embeddings via sentence-transformers)
- **Context Management**: `compact_context()` compresses conversation history when it exceeds ~100 chars
- **Chat Loop**: Interactive loop with `/quit`, `/compact`, `/clear` commands

## Commands

- `/quit` — exit the agent
- `/compact` — manually trigger context compression
- `/clear` — clear conversation history
