# Windchill MCP Server

PTC Windchill 帮助中心的 **Model Context Protocol (MCP) 服务器**，为任何支持 MCP 的 AI chat 助手（Claude Desktop、Cursor、Cherry Studio、5ire、LibreChat 等）提供 Windchill 文档的全文检索与按需读取能力。

项目由**完全解耦**的两部分构成：

1. **离线数据管线**（`scripts/`）—— 人工运行，产出 SQLite FTS5 数据库 + 4 种 Markdown 视图
2. **MCP Server**（`server/`）—— 只读 SQLite 数据库，通过 HTTP Streamable 传输暴露查询工具

> **质量验证**：基于 100 题大规模评估（qwen-plus agent + qwen-max judge），总均分 **4.70/5**、**85% 优秀率**、**0 失败**。见[评估结果](#评估结果)。

---

## 目录

- [功能特性](#功能特性)
- [架构](#架构)
- [快速开始](#快速开始)
- [MCP 工具](#mcp-工具)
- [MCP Prompts](#mcp-prompts)
- [数据管线](#数据管线)
- [4 种 Markdown 视图](#4-种-markdown-视图)
- [接入 chat 助手](#接入-chat-助手)
- [评估结果](#评估结果)
- [技术实现要点](#技术实现要点)
- [项目结构](#项目结构)
- [常见问题](#常见问题)
- [许可](#许可)

---

## 功能特性

- **MCP 原生集成**：实现 MCP 协议，可被任何兼容 client 直接使用
- **中英文全文搜索**：SQLite FTS5 + CJK 预处理，精确支持中文短词（"配置"、"用户"）和英文技术术语（`wt.fc.PersistenceHelper`）
- **BM25 智能排序**：标题权重 10x、面包屑 5x、L1/L2/L3 2x、正文 1x，相关性大幅提升
- **多级 fallback**：strict AND → 无 l2 → 无 l1 → relaxed OR，尽量返回结果避免 agent 循环
- **结构化摘要**：`get_topic_outline` 返回 L2→L3 层级树，避免对大分类遍历全部页面
- **导航关系**：每页带 parent/prev/next/children，支持连续阅读和相关推荐
- **多版本支持**：通过 `--base-url` 参数支持任意 Windchill 版本和语言
- **Markdown 产物**：4 种视图（单文件/目录树 × 带图/无图），供知识库、离线浏览、印刷等其他用途

---

## 架构

```
┌──────────────────────────────────────────────────────────────┐
│                    外部 AI Chat 助手                          │
│        Claude Desktop / Cursor / Cherry Studio / ...         │
└──────────────────────────┬───────────────────────────────────┘
                           │ MCP (Streamable HTTP)
                           │ http://127.0.0.1:8000/mcp
                           ▼
┌──────────────────────────────────────────────────────────────┐
│  Windchill MCP Server  (server/)                             │
│                                                              │
│  FastMCP + Pydantic models                                   │
│    ├── 8 个 Tools (list_hierarchy / search_docs / ...)       │
│    └── 5 个 Prompts (config / concept / api / ...)           │
│                                                              │
│  只读 SQLite 连接 (WAL + query_only)                         │
└──────────────────────────┬───────────────────────────────────┘
                           │ 只读
                           ▼
┌──────────────────────────────────────────────────────────────┐
│  data/<version>/<lang>/windchill.db (SQLite FTS5)            │
│                                                              │
│  - pages: 原始内容和元数据                                    │
│  - pages_fts: CJK 预处理后的 unicode61 全文索引              │
└──────────────────────────────────────────────────────────────┘
                           ▲
                           │ 由以下脚本一次性构建
┌──────────────────────────┴───────────────────────────────────┐
│  数据管线 (scripts/)                                          │
│                                                              │
│  crawler.py       → 下载 TOC + HTML + 图片                   │
│  build_index.py   → 解析并写入 SQLite FTS5                   │
│  build_markdown.py → 生成 4 种 Markdown 视图                 │
└──────────────────────────────────────────────────────────────┘
```

**关键设计**：MCP Server 运行时**完全不做数据生成**，只读 `windchill.db`。数据库必须由数据管线事先准备好，启动时若不存在直接退出。

---

## 快速开始

### 环境要求

- **Python** 3.10+
- **磁盘空间** 约 500 MB（全量中文版）
- **支持 MCP 的 chat 助手**

### 安装

```bash
git clone <this-repo>
cd claw_ptc_windchill
pip install -e .
```

### 一次性数据准备

```bash
# 一键全部（约 1-2 小时）
make all

# 或分步执行
make crawl      # 阶段 1：下载 TOC + HTML + 图片
make index      # 阶段 2：构建 SQLite FTS5 数据库
make markdown   # 阶段 3：生成 Markdown 视图

# 换版本/语言
make all BASE_URL=https://support.ptc.com/help/windchill/r12.1.2.0/en/
make all BASE_URL=https://support.ptc.com/help/windchill/r13.1.2.0/zh_CN/
```

### 启动 MCP Server

```bash
make serve
# 默认监听 http://127.0.0.1:8000/mcp

# 自定义 host / port
make serve HOST=0.0.0.0 PORT=9000

# 或直接命令行
python -m server --db data/r12.1.2.0/zh_CN/windchill.db --port 8000
```

---

## MCP 工具

服务器暴露 **8 个工具**，覆盖浏览、搜索、读取、导航的完整能力。

| 工具 | 用途 | 典型场景 |
|---|---|---|
| **`list_hierarchy`** `(l1?)` | 浏览 TOC 一级/二级分类 | 不知道问题属于哪个大类时先看菜单 |
| **`get_topic_outline`** `(l1, l2?)` | 某分类的结构化摘要（L2→L3 树 + 代表页） | "有哪些 X"、"X 概述" 等宽泛问题 |
| **`search_docs`** `(query, l1?, l2?, limit=10)` | 全文搜索（BM25 + fallback + CJK） | 具体关键词检索 |
| **`search_titles_only`** `(query, l1?, l2?, limit=10)` | 只在标题上搜索 | "X 是什么"、概念定义类 |
| **`read_doc`** `(id)` | 读取完整页面内容 | 找到相关页后读正文 |
| **`browse_topic`** `(l1, l2?, limit=50, offset=0)` | 分页列出分类下所有页面 | 需要完整列表时（已加 limit 防爆炸） |
| **`find_related`** `(id, n=5)` | 基于标题相似度找相关页 | 延伸阅读、横向对比 |
| **`get_page_context`** `(id)` | 获取页面的父/前/后/子导航 | 按 TOC 顺序连续阅读 |

### 内置查询优化

所有搜索工具都具备：

1. **CJK 字符预处理**：索引和查询两端都对中文字符加空格，支持 ≤2 字中文词（如"配置"、"用户"）
2. **BM25 权重**：`title:10, breadcrumbs:5, l1/l2/l3:2, content:1`，标题命中大幅优先
3. **多级 fallback**：
   - Level 1：strict AND + l1 + l2
   - Level 2：strict AND + l1（去掉 l2）
   - Level 3：strict AND（去掉所有过滤）
   - Level 4：relaxed OR（所有 token OR 连接）
4. **snippet 高亮**：返回匹配上下文，`<<关键词>>` 标记最终渲染为 markdown `**粗体**`

---

## MCP Prompts

服务器还注册了 **5 个预制查询模板**，兼容 MCP 的 client 可在 UI 中作为快捷指令提供给用户。

| Prompt | 适用场景 |
|---|---|
| `windchill_config_howto(topic)` | 配置/操作类问题（"如何配置 X"） |
| `windchill_concept_explain(concept)` | 概念解释类问题（"X 是什么"） |
| `windchill_api_example(topic)` | REST API / OData / 代码示例 |
| `windchill_troubleshoot(problem)` | 故障排除类问题（"X 失败怎么办"） |
| `windchill_changelog(version_or_topic)` | 版本变更、新功能类问题 |

每个 prompt 都给出标准的工具使用流程，降低 LLM 的决策成本。

---

## 数据管线

数据管线由 3 个独立阶段组成，每个阶段可独立运行。

### 阶段 1：`scripts/crawler.py` — 下载

```bash
python -m scripts.crawler --base-url <URL> [--overwrite] [--no-images]
```

- 下载 `Windchill_Help_Center.html`（包含完整 TOC）到 `toc.html`
- 解析 TOC 提取所有页面链接（约 9400 个）
- 并发下载所有 HTML 到 `raw_html/`（5 线程 + 200-400ms 抖动 + 重试）
- 扫描 HTML 中的图片引用
- **自动过滤装饰性图标**（Icon*、Glyph*、*_16x16、space、footline 等约 1000 张）
- 并发下载有意义的图片到 `images/`
- 默认跳过已存在的文件，`--overwrite` 覆盖

### 阶段 2：`scripts/build_index.py` — 构建 SQLite FTS5

```bash
python -m scripts.build_index --base-url <URL>
```

- 解析 `toc.html` 得到完整 TOC 层级树（含 L1/L2/L3/L4...）
- 遍历 `raw_html/` 每一页：
  - 提取标题、面包屑、正文
  - WebWorks 自定义 `<div class="Heading_N">` → 标准 `<h1>`-`<h6>`
  - 过滤装饰性图片
  - 剥离 script/style/交互元素
- 写入 SQLite 两张表：
  - `pages`：原始数据（供 MCP 返回）
  - `pages_fts`：**CJK 预处理后的 unicode61 全文索引**
- 计算导航关系（`parent_id`/`prev_id`/`next_id`）
- 写入 `meta` 表（version、lang、build_time、page_count）
- `VACUUM + ANALYZE` 优化

产物：`data/<version>/<lang>/windchill.db`（约 **144 MB**）

### 阶段 3：`scripts/build_markdown.py` — 生成 Markdown 视图

```bash
python -m scripts.build_markdown --base-url <URL>
```

生成 **4 种 Markdown 视图**，完全独立于 MCP Server。

---

## 4 种 Markdown 视图

| 视图 | 路径 | 大小 | 用途 |
|---|---|---|---|
| **单文件（带图片）** | `markdown/all/with-images.md` | ~26 MB | 全文搜索、印刷导出 |
| **单文件（无图片）** | `markdown/all/no-images.md` | ~26 MB | 纯文本导入其他系统 |
| **目录树（带图片）** | `markdown/tree/with-images/` | 9541 个 md | 离线浏览 + 原图 |
| **目录树（无图片）** | `markdown/tree/no-images/` | 9541 个 md | RAG 切片、知识库 |

### 目录树结构（按 TOC 完整层级）

```
markdown/tree/with-images/
├── 01_欢迎使用 Windchill 12.1.2.0 帮助中心.md
├── 02_新增功能/
│   ├── _index.md
│   ├── 01_Windchill/
│   │   └── ...
│   └── ...
├── 03_安装和升级/
├── 04_基本知识/
│   ├── _index.md
│   ├── 01_设置环境/
│   │   ├── _index.md
│   │   ├── 01_设置浏览器/
│   │   └── ...
│   └── ...
└── ...
```

每个叶子 md 带 YAML frontmatter：

```yaml
---
title: "Internet Explorer 9.0 配置"
source: "https://support.ptc.com/help/windchill/r12.1.2.0/zh_CN/..."
path: "基本知识 / 设置环境 / 设置浏览器 / IE9 配置"
l1: "基本知识"
l2: "设置环境"
l3: "设置浏览器"
depth: 4
---
```

---

## 接入 chat 助手

### Claude Desktop / Cherry Studio / LibreChat（HTTP 配置）

在 chat 助手的 MCP 配置文件中添加：

```json
{
  "mcpServers": {
    "windchill-docs": {
      "transport": "streamable-http",
      "url": "http://127.0.0.1:8000/mcp"
    }
  }
}
```

### 使用示例

直接在 chat 中提问：

- "Windchill 怎么配置 LDAP 认证？"
- "wt.fc.PersistenceHelper 怎么用？"
- "Windchill 中的变型规范和变型基线有什么区别？"
- "Windchill REST API 怎么做批处理请求？"
- "Windchill 12.1.2.0 有哪些新功能？"

LLM 会自动调用 MCP 工具检索文档、读取相关页面，并给出附带原文 URL 的答案。

---

## 评估结果

基于 **100 题大规模评估**（DashScope qwen-plus 作 agent，qwen-max 作 LLM judge）。

### 总体数据

| 指标 | 值 |
|---|---|
| 总题数 | **100** |
| 失败数 | **0** |
| 总均分 | **4.70 / 5** |
| 平均耗时 | 20.3 秒/题 |
| 平均工具调用 | 5.3 次/题 |

### 分数分布

| 等级 | 区间 | 数量 |
|---|---|---|
| **A 优秀** | 4.5-5.0 | **85** |
| B 良好 | 4.0-4.5 | 11 |
| C 合格 | 3.5-4.0 | 3 |
| D 一般 | 3.0-3.5 | 1 |
| **E 较差** | <3.0 | **0** |

### 各维度得分

| 维度 | 分数 |
|---|---|
| **relevance** 相关性 | **4.91/5** |
| **accuracy** 准确性 | **4.93/5** |
| **citation** 原文引用 | **4.97/5** |
| **completeness** 完整性 | **4.66/5** |
| **tool_usage** 工具使用合理性 | **4.03/5** |

### 按难度

| 难度 | 题数 | 均分 |
|---|---|---|
| 简单 (1) | 21 | 4.84 |
| 中等 (2) | 58 | 4.69 |
| 困难 (3) | 21 | 4.58 |

### 工具使用分布（总 528 次调用）

```
read_doc            31.4%  ████████████████
list_hierarchy      28.0%  ██████████████
search_docs         20.6%  ██████████
get_topic_outline   12.1%  ██████
search_titles_only   6.8%  ███
browse_topic         1.1%
```

完整评估数据：[eval_100_results.json](eval_100_results.json)、评估题库：[eval_questions_100.py](eval_questions_100.py)

---

## 技术实现要点

### 1. CJK 中文搜索（关键技术）

SQLite FTS5 默认 `unicode61` tokenizer 把整段连续中文当成一个 token，**无法搜 ≤2 字中文词**（"配置"返回 0 结果）。

**解决方案**：索引和查询两端都做 CJK 预处理——**每个 CJK 字符后加空格**，让每个中文字成为独立 token。

```python
# scripts/fts_utils.py
def cjk_space(text: str) -> str:
    """配置文件 → 配 置 文 件"""
    return _CJK_CHAR.sub(r"\1 ", text)
```

效果：查询 "配置" 预处理为 `"配" AND "置"`，命中所有同时包含这两个字的页面。

### 2. Snippet 还原

FTS5 返回的 snippet 带 CJK 预处理副作用，需要还原：

```python
# 输入: "<<LDAP>>\n此选项卡 <<配>> <<置>> 的  <<LDAP>>"
# 输出: "**LDAP**\n此选项卡**配置**的**LDAP**"
```

通过多轮正则合并相邻 `<<X>> <<Y>>` 和 CJK 字符间空格，最后替换为 markdown 粗体。

### 3. BM25 权重调优

```sql
ORDER BY bm25(pages_fts, 10.0, 5.0, 2.0, 2.0, 2.0, 1.0)
--                     title  breadcrumbs  l1  l2  l3  content
```

标题命中权重 10x，使得"变型规范"的搜索结果优先返回标题为"变型规范"的页面，而不是正文中提到这个词的页面。

### 4. 多级 fallback 策略

```python
def search(query, l1, l2, limit):
    # Level 1: strict + l1 + l2
    rows = _fts_search(normalize(query), l1, l2, limit)
    if rows: return rows
    # Level 2: strict + l1 (去掉 l2)
    if l2:
        rows = _fts_search(normalize(query), l1, None, limit)
        if rows: return rows
    # Level 3: strict (无过滤)
    if l1 or l2:
        rows = _fts_search(normalize(query), None, None, limit)
        if rows: return rows
    # Level 4: relaxed OR
    return _fts_search(relaxed(query), None, None, limit)
```

这避免了 LLM 传错 l1 时的死循环（正是之前评估揭示的问题）。

### 5. 装饰图片过滤

```python
ICON_PATTERNS = [
    r"^Icon",         # Icon*.gif
    r"^Exp_Icon",     # Exp_Icon*.gif
    r"^Glyph",        # Glyph*.gif
    r"_16x16\.",      # note_16x16.png
    r"_32x32\.",
    r"_48x48\.",
    r"^space\.",
    r"^footline\.",
]
```

在 crawler 下载阶段和 html_extractor 解析阶段都会过滤，避免无用图标进入数据和输出。

---

## 项目结构

```
claw_ptc_windchill/
├── README.md
├── pyproject.toml                  # 依赖 + 项目元信息
├── Makefile                        # make crawl/index/markdown/serve
├── .gitignore
│
├── scripts/                        # 离线数据管线
│   ├── __init__.py
│   ├── common.py                   # URL/路径/常量
│   ├── toc_parser.py               # TOC HTML → 完整层级树
│   ├── html_extractor.py           # 单页 HTML → 结构化数据
│   ├── fts_utils.py                # CJK 预处理 + 查询规范化
│   ├── crawler.py                  # 阶段 1：下载
│   ├── build_index.py              # 阶段 2：→ SQLite FTS5
│   └── build_markdown.py           # 阶段 3：→ 4 种 Markdown 视图
│
├── server/                         # MCP Server（纯只读）
│   ├── __init__.py
│   ├── __main__.py                 # python -m server 入口
│   ├── app.py                      # FastMCP + 8 工具 + 5 prompts
│   ├── db.py                       # SQLite 只读连接 + 查询封装
│   ├── query.py                    # 查询处理 + snippet 还原
│   └── models.py                   # Pydantic 数据模型
│
└── data/                           # 运行时数据
    └── <version>/<lang>/
        ├── toc.html                # TOC 原文（crawler 产物）
        ├── raw_html/               # 原始 HTML（crawler 产物）
        ├── images/                 # 图片（crawler 产物）
        ├── windchill.db            # SQLite FTS5 索引（build_index 产物，MCP 唯一依赖）
        └── markdown/               # build_markdown 产物
            ├── all/
            │   ├── with-images.md
            │   └── no-images.md
            └── tree/
                ├── with-images/
                └── no-images/
```

---

## r12.1.2.0 / zh_CN 全量数据规模

| 项 | 值 |
|---|---|
| TOC 解析页面数 | 9,395 |
| 一级分类 (L1) | 17 |
| 二级分类 (L2) | 106 |
| raw_html 总大小 | ~133 MB |
| images（过滤后）| ~157 MB (4,414 张) |
| **windchill.db** | **~144 MB** |
| markdown/all/with-images.md | ~26 MB |
| markdown/tree/\*/ | 9,541 个 md × 2 视图 |

---

## 常见问题

**Q: 为什么不用向量 RAG？**
A: Windchill 文档的特点是**术语密集、结构清晰、每页自包含**。实测 SQLite FTS5 + BM25 比向量检索更准，无需维护 embedding 模型和向量库。让 LLM 走 Agentic 模式（`list_hierarchy → search_docs → read_doc`）返回的答案质量远超简单向量 RAG。100 题评估中 92% 的题目 relevance 得 5/5 证明了这一点。

**Q: 为什么用 Streamable HTTP 而不是 stdio？**
A: Streamable HTTP 是 2024 新 MCP transport，无状态、JSON 响应、云友好、适合生产部署。stdio 只适合本地单用户场景。

**Q: 如何支持多版本/多语言并存？**
A: 每个版本/语言的数据在 `data/<version>/<lang>/` 下独立存放。可同时构建多个版本，同时启动多个 MCP Server（不同端口）或注册为多个 MCP 服务给 chat 助手。

**Q: 能部署到云服务器吗？**
A: 可以。数据管线在本地跑完，把 `windchill.db` 上传到服务器，启动 `python -m server --db ... --host 0.0.0.0 --port 8000` 即可。无状态设计适合负载均衡。

**Q: 数据会自动更新吗？**
A: 不会。数据管线是手动触发的，避免运行时意外变更。想更新时重跑 `make crawl && make index` 即可，默认跳过已下载的文件（`--overwrite` 强制覆盖）。

**Q: 可以对 Markdown 视图再做 RAG 吗？**
A: 可以。`markdown/tree/no-images/` 是为知识库场景准备的：无图片、每个叶子是完整知识单元、带丰富 frontmatter 元数据，适合导入 Dify/FastGPT/自建 RAG。

---

## 许可

本工具仅用于个人学习和内部知识管理。PTC Windchill 文档内容版权归 PTC Inc. 所有。
