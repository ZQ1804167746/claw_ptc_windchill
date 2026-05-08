"""FastMCP 实例 + 工具和 prompt 注册。

Tools:
  list_hierarchy     - 浏览 TOC 一级/二级分类
  get_topic_outline  - 某分类的结构化摘要（L2→L3 树，避免遍历大量页面）
  search_docs        - 全文搜索（BM25 + 标题 boost + AND→OR fallback）
  search_titles_only - 只在标题上搜索，用于快速主题定位
  read_doc           - 读取完整页面内容
  browse_topic       - 分页列出某分类下的页面
  find_related       - 找与某页相关的其他页面
  get_page_context   - 获取页面的父/前/后/子导航

Prompts:
  windchill_config_howto     - 配置操作类问题
  windchill_concept_explain  - 概念解释类问题
  windchill_api_example      - REST API / 代码示例类问题
  windchill_troubleshoot     - 故障排除类问题
  windchill_changelog        - 版本变更/新功能类问题
"""

from pathlib import Path

from mcp.server.fastmcp import FastMCP

from server.db import WindchillDB
from server.models import (
    DocContent,
    HierarchyResult,
    PageContext,
    PageSummary,
    SearchHit,
    TopicOutline,
)

_db: WindchillDB | None = None


def set_db(db: WindchillDB) -> None:
    global _db
    _db = db


def get_db() -> WindchillDB:
    if _db is None:
        raise RuntimeError("DB 未初始化，请先调用 set_db()")
    return _db


INSTRUCTIONS_TEMPLATE = """Windchill 帮助中心 MCP（{version}/{lang}，{page_count} 页）。

【核心原则】
1. 回答必须附 source_url
2. 总工具调用 ≤ 5 次，答不出就诚实说明
3. 不要猜 l1 参数值，不确定就不传 l1/l2 过滤
4. 宽泛问题（有哪些 / 概述 / 新增了什么）用 get_topic_outline，不要用 browse_topic
5. 具体问题（怎么配 / 是什么 / 报错 Y）用 search_docs
6. 概念/定义类优先 search_titles_only 快速定位

【工具使用要点】
• search_docs 已内置 fallback：过滤无结果会自动去掉过滤重搜，传 l1 不会让你少看结果
• 搜到 3-5 条相关结果后直接 read_doc 最相关的 1-2 个，不要反复换关键词
• read_doc 返回 prev/next/children，可按 TOC 顺序连续阅读
• 回答语言与用户问题一致
"""


def create_app(db_path: Path) -> FastMCP:
    db = WindchillDB(db_path)
    set_db(db)

    meta = db.get_meta()
    version = meta.get("version", "?")
    lang = meta.get("lang", "?")
    page_count = meta.get("page_count", "?")

    instructions = INSTRUCTIONS_TEMPLATE.format(
        version=version, lang=lang, page_count=page_count
    )

    mcp = FastMCP(
        name=f"windchill-{version}-{lang}",
        instructions=instructions,
        stateless_http=True,
        json_response=True,
    )

    # ============ Tools ============

    @mcp.tool()
    def list_hierarchy(l1: str | None = None) -> HierarchyResult:
        """浏览 Windchill 文档的 TOC 层级结构。

        适用场景：
        - 不确定问题属于哪个大类时，先调用本工具看所有 L1
        - 确定大类后传入 l1 查看其下的二级分类

        参数:
          l1: 可选。不传则返回所有 17 个一级分类（如"基本知识"、"安装和升级"）；
              传入则返回该 L1 下的二级分类列表（如"基本知识" → "设置环境"、"用户界面导航"等）

        返回: 包含每个分类的名称和页数统计。
        """
        db = get_db()
        return db.list_l1() if l1 is None else db.list_l2(l1)

    @mcp.tool()
    def get_topic_outline(l1: str, l2: str | None = None) -> TopicOutline:
        """获取某分类的结构化摘要（L2→L3 树 + 代表页）。

        **用于回答"有哪些 X"、"X 概述"、"新增功能列表"等宽泛信息类问题。**

        避免调用 browse_topic 遍历大量页面，本工具返回层级结构摘要，
        让你快速了解某大类包含哪些子主题和代表页，再选择性深入。

        参数:
          l1: 一级分类名（必填）
          l2: 可选二级分类，传入则只返回该 L2 的详细 L3 结构

        返回: 包含 L2 章节列表，每个 L2 下有 L3 子主题 + 3 个代表页（可直接用 read_doc 读取）
        """
        db = get_db()
        outline = db.get_topic_outline(l1, l2)
        if outline is None:
            raise ValueError(f"分类不存在: l1={l1!r}, l2={l2!r}")
        return outline

    @mcp.tool()
    def search_docs(
        query: str,
        l1: str | None = None,
        l2: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """全文搜索 Windchill 文档（BM25 + 标题 boost，支持中英混合）。

        内部已处理：
        - 自动 AND→OR fallback：严格查询 0 结果时自动放宽
        - 标题命中权重最高（BM25 10x），精度优先
        - 支持技术术语（wt.fc.PersistenceHelper）和中文查询

        **何时用：** 用户问题包含具体关键词时（配置 LDAP、SSO 设置等）。
        **何时不用：** 宽泛信息类问题（"有哪些"、"列出所有"）用 get_topic_outline 更好。

        参数:
          query: 自然语言查询，可中英混合。示例: "配置 LDAP 认证"、"wt.fc.PersistenceHelper"
          l1:    可选 L1 过滤（用 list_hierarchy 获取分类名）
          l2:    可选 L2 过滤
          limit: 返回结果数，默认 10

        返回: 命中页面列表，每条包含 id / title / l1 / l2 / snippet（含 **高亮** 标记） / source_url
        """
        db = get_db()
        return db.search(query, l1=l1, l2=l2, limit=limit)

    @mcp.tool()
    def search_titles_only(
        query: str,
        l1: str | None = None,
        l2: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """只在页面标题上搜索（快速精准定位主题）。

        **适合"X 是什么"、"关于 Y"类概念/定义问题。**

        相比 search_docs，这个工具只匹配标题，精度高、噪声少，
        对于查找"变型规范是什么"、"什么是 ACL"这类问题非常有效。

        参数/返回格式同 search_docs。
        """
        db = get_db()
        return db.search_titles(query, l1=l1, l2=l2, limit=limit)

    @mcp.tool()
    def read_doc(id: int) -> DocContent:
        """读取指定页面的完整正文和导航信息。

        搜索到相关页面后调用本工具获取完整内容。返回的 content 字段是纯文本，
        保留段落和小节结构。

        参数:
          id: 页面 ID（从 search_docs/search_titles_only/browse_topic/list_hierarchy 的返回中获取）

        返回: 完整页面（title / l1 / l2 / l3 / breadcrumbs / word_count / content / source_url）
              + 导航（parent / prev / next / children）
        """
        db = get_db()
        doc = db.read_doc(id)
        if doc is None:
            raise ValueError(f"页面不存在: id={id}")
        return doc

    @mcp.tool()
    def browse_topic(
        l1: str,
        l2: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PageSummary]:
        """分页列出某分类下的所有页面。

        **注意：** 某些分类下有几百页。默认 limit=50。对于宽泛摘要类需求，
        先用 get_topic_outline 而不是 browse_topic。

        参数:
          l1:     一级分类（必填）
          l2:     二级分类（可选）
          limit:  返回数量上限（默认 50，最大建议 100）
          offset: 分页偏移（配合 limit 翻页）

        返回: 按 TOC 顺序的页面摘要列表。
        """
        db = get_db()
        return db.browse(l1, l2, limit=limit, offset=offset)

    @mcp.tool()
    def find_related(id: int, n: int = 5) -> list[SearchHit]:
        """找与指定页面相关的其他页面（基于标题相似度）。

        适用于"延伸阅读"场景：读完一页后想了解相关主题。
        如用户问"变型规范是什么"，读完定义页后用本工具可发现
        "变型规范表格"、"更新变型规范窗口"、"加载变型规范"等相关页。

        参数:
          id: 起始页 ID
          n:  返回相关页数（默认 5）
        """
        db = get_db()
        return db.find_related(id, n=n)

    @mcp.tool()
    def get_page_context(id: int) -> PageContext:
        """获取页面的导航上下文（父/前/后/子页面）。

        用于在读完一页后按 TOC 顺序连续阅读，或查看某页的子页面列表。
        """
        db = get_db()
        ctx = db.get_context(id)
        if ctx is None:
            raise ValueError(f"页面不存在: id={id}")
        return ctx

    # ============ Prompts（预制查询策略模板） ============

    @mcp.prompt(
        title="Windchill 配置操作问题",
        description="用于'如何配置 X'、'怎么设置 Y' 类问题，引导按标准流程查询",
    )
    def windchill_config_howto(topic: str) -> str:
        return f"""请帮我查询 Windchill 中关于「{topic}」的配置步骤。

建议的查询流程：
1. search_docs(query="{topic} 配置", l1="安装和升级") 或 l1="企业管理"
2. 选最相关的 1-2 个结果调 read_doc
3. 综合给出分步说明，每步附上来源页面的 source_url
4. 如涉及权限或前置条件，一并说明"""

    @mcp.prompt(
        title="Windchill 概念解释",
        description="用于'X 是什么'、'X 和 Y 的区别'类概念问题",
    )
    def windchill_concept_explain(concept: str) -> str:
        return f"""请解释 Windchill 中的「{concept}」概念。

建议的查询流程：
1. search_titles_only(query="{concept}") 先用标题精准匹配
2. read_doc 读取定义页
3. 如需对比，find_related(id) 查找相关概念
4. 用 2-3 段清晰说明定义、用途和典型场景，附原文 URL"""

    @mcp.prompt(
        title="Windchill REST API 示例",
        description="用于 REST API、OData 查询、代码示例类技术问题",
    )
    def windchill_api_example(topic: str) -> str:
        return f"""请查询 Windchill REST API 中关于「{topic}」的示例。

建议的查询流程：
1. search_docs(query="{topic}", l1="Windchill REST Services Framework Capabilities")
2. 如果中文无结果，试英文关键词
3. read_doc 读取完整代码示例
4. 给出请求 URL、请求体、响应示例和注意事项"""

    @mcp.prompt(
        title="Windchill 故障排除",
        description="用于'X 失败'、'报错 Y'、'怎么排查'类问题",
    )
    def windchill_troubleshoot(problem: str) -> str:
        return f"""请帮我排查 Windchill 中「{problem}」的问题。

建议的查询流程：
1. search_docs(query="{problem} 故障排除") 或 search_docs(query="{problem} 错误")
2. read_doc 读取排查步骤
3. 列出常见原因 + 对应的排查步骤
4. 附原文 URL 供参考"""

    @mcp.prompt(
        title="Windchill 新增功能/版本变更",
        description="用于查询某版本新增了哪些功能",
    )
    def windchill_changelog(version_or_topic: str = "") -> str:
        target = version_or_topic or "最新版本"
        return f"""请查询 Windchill 中「{target}」相关的新增功能。

建议的查询流程（避免遍历）：
1. get_topic_outline(l1="新增功能")  ← 先看结构摘要，不要用 browse_topic！
2. 根据摘要挑 3-5 个代表性版本或子主题
3. read_doc 读取这几个样本页
4. 给出主要新功能清单（按模块或版本分组）"""

    return mcp
