# liAgent edit_file 工具设计方案

> 生成时间：2026-04-16
> 负责人：不二（OpenClaw AI Assistant）

---

## 一、背景与目标

### 1.1 现状分析

liAgent 现有文件相关工具：

| 工具 | 功能 | 局限性 |
|------|------|--------|
| `read_file` | 读取整个文件内容 | 无法定位修改位置 |
| `write_file` | 整体覆写文件 | 不适合大文件局部修改 |
| `shell_exec` | 执行任意 shell 命令 | 过于底层，操作风险高 |

现有工具无法满足**精准局部修改**的需求——当 LLM 需要修改文件中的某一段内容时，只能用 `read_file` 读全量再用 `write_file` 覆写，效率低且容易遗漏。

### 1.2 目标

在 `read_file` 和 `write_file` 之间，引入一个 **`edit_file`** 工具，实现基于精确文本匹配的局部替换，API 风格与现有工具保持一致。

---

## 二、工具规格

### 2.1 工具签名

```
edit_file(file_path: str, old_text: str, new_text: str) -> str
```

### 2.2 参数说明

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `file_path` | string | ✅ | 要修改的文件路径（支持绝对路径或相对 liAgent 工作目录） |
| `old_text` | string | ✅ | 文件中存在的原文（需精确匹配，含空格/换行） |
| `new_text` | string | ✅ | 替换后的新内容 |

### 2.3 返回值风格

成功/失败均返回描述字符串，与现有工具（`read_file`/`write_file`/`shell_exec`）风格完全一致：

```
成功 → "✅ 文件已修改：/path/to/file"
失败 → "❌ 错误原因：xxx"
```

---

## 三、行为规则与错误处理

### 3.1 匹配规则

```
1. old_text 在文件中必须唯一匹配
2. 如果 old_text 不存在 → 返回错误（提示：未找到匹配文本）
3. 如果 old_text 出现多次 → 返回错误（提示：有多处匹配，请用 write_file）
4. 文件不存在 → 返回错误（不自动创建）
```

### 3.2 错误处理矩阵

| 场景 | 返回信息示例 |
|------|------------|
| 文件不存在 | `"❌ 文件不存在：/path/to/file"` |
| old_text 不存在 | `"❌ 未找到要替换的文本：'xxx...'"` |
| old_text 多次出现 | `"❌ 文本在文件中出现多次（X处），请用 write_file 整文件覆写"` |
| 写入失败（权限） | `"❌ 写入失败：Permission denied"` |
| 成功 | `"✅ 文件已修改：/path/to/file"` |

---

## 四、TOOLS 注册方案

### 4.1 工具定义（TOOLS 列表追加）

参考现有 `read_file` / `write_file` 的注册格式，在 `TOOLS` 列表中追加：

```python
{
    "type": "function",
    "function": {
        "name": "edit_file",
        "description": "精准修改文件中的特定文本（old_text → new_text）。适用于少量文本的精确替换。old_text 必须在文件中唯一匹配，否则返回错误。",
        "parameters": {
            "type": "object",
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "要修改的文件路径（绝对路径或相对执行目录）"
                },
                "old_text": {
                    "type": "string",
                    "description": "文件中存在的原文（必须精确匹配，含空格/换行）"
                },
                "new_text": {
                    "type": "string",
                    "description": "替换后的新内容"
                }
            },
            "required": ["file_path", "old_text", "new_text"]
        }
    }
}
```

### 4.2 TOOL_MAP 注册

```python
TOOL_MAP = {
    "read_file": read_file,
    "write_file": write_file,
    "edit_file": edit_file,          # 新增
    "shell_exec": shell_exec,
    "save_long_memory": save_long_memory,
    "query_long_memory": query_long_memory
}
```

---

## 五、核心实现逻辑（伪代码）

```python
def edit_file(file_path: str, old_text: str, new_text: str) -> str:
    """精准修改文件中的特定文本"""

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
        return f"❌ 未找到要替换的文本：'{old_text[:50]}...'"

    # 4. 检查 old_text 是否唯一（防止误替换多处）
    count = content.count(old_text)
    if count > 1:
        return f"❌ 文本在文件中出现多次（{count}处），请用 write_file 整文件覆写"

    # 5. 执行替换
    new_content = content.replace(old_text, new_text, 1)  # count=1 确保只替换第一处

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
```

---

## 六、与现有工具的边界定义

| 工具 | 适用场景 | 不适用场景 |
|------|---------|-----------|
| `read_file` | 查看文件内容 | 修改文件 |
| `edit_file` | 局部精准替换少量文本 | 大面积修改、多处同时修改 |
| `write_file` | 整文件覆写、新建文件、大面积重写 | 只想改一小处 |
| `shell_exec` | 需系统命令配合的复杂操作 | 普通文本替换（优先用 edit_file） |

**LLM 调用策略：** LLM 会根据修改范围大小自动选择：
- 少量文本 → `edit_file`（安全、精准）
- 大量重写 → `write_file`（一次性完成）
- 精确找错 → `read_file` + 分析

---

## 七、可选增强功能（后期迭代）

### 7.1 高优先级（v1 实现）
- [x] 本方案中的所有行为规则

### 7.2 低优先级（v2 可选）
- [ ] **diff 预览**：修改前返回改动对比
- [ ] **撤销支持**：修改前自动备份原文件
- [ ] **正则匹配**：`old_text` 支持正则表达式（需新增 `use_regex: bool` 参数）
- [ ] **多文本批量替换**：一次执行多组替换（`replacements: list[{"old": "", "new": ""}]`）

---

## 八、测试用例设计

### 8.1 正常路径
- [ ] 替换文件中的单处文本成功
- [ ] 替换后内容正确，写回文件成功

### 8.2 错误路径
- [ ] 文件不存在 → 返回 "❌ 文件不存在"
- [ ] old_text 不存在 → 返回 "❌ 未找到要替换的文本"
- [ ] old_text 多次出现 → 返回 "❌ 文本在文件中出现多次"
- [ ] 无写入权限 → 返回 "❌ 写入失败（权限不足）"

### 8.3 边界条件
- [ ] old_text 与 new_text 完全相同 → 视为无变化，返回成功（文件不变）
- [ ] new_text 为空字符串 → 等效于删除 old_text
- [ ] old_text 含特殊字符（正则元字符）→ 按字面量处理，不触发正则

---

## 九、风险评估

| 风险 | 等级 | 缓解措施 |
|------|------|---------|
| 误替换多处文本 | 低 | count=1 + 多次匹配时返回错误 |
| 意外修改系统文件 | 低 | 仅限普通文本替换，无 shell 能力 |
| 编码问题（UTF-8） | 低 | 统一使用 UTF-8 编码 |

---

## 十、修改文件清单

| 文件 | 修改内容 |
|------|---------|
| `main.py` | 1. 新增 `edit_file()` 函数<br>2. 在 `TOOLS` 列表追加工具定义<br>3. 在 `TOOL_MAP` 映射表追加 `"edit_file": edit_file` |

---

## 十一、总结

`edit_file` 工具填补了 liAgent 在"精准局部修改"上的空白，与现有的 `read_file` / `write_file` 形成互补：

```
read_file  →  查看
edit_file  →  精准改（新增）
write_file  →  整文件覆写
```

API 风格、错误处理、返回值格式均与现有工具保持一致，LLM 可零学习成本直接使用。
