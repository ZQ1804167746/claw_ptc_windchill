"""MCP 工具的 Pydantic 数据模型。"""

from pydantic import BaseModel, Field


class L1Summary(BaseModel):
    """L1 一级分类摘要。"""
    l1: str = Field(description="一级分类标题")
    l2_count: int = Field(description="该一级下的二级分类数量")
    page_count: int = Field(description="该一级下的总页数")


class L2Summary(BaseModel):
    """L2 二级分类摘要。"""
    l2: str = Field(description="二级分类标题")
    page_count: int = Field(description="该二级下的总页数")


class HierarchyResult(BaseModel):
    """list_hierarchy 工具的返回。"""
    l1: str | None = Field(default=None, description="请求的一级分类（若指定）")
    items: list[L1Summary] | list[L2Summary] = Field(description="分类列表")


class SearchHit(BaseModel):
    """search_docs 的单条命中结果。"""
    id: int = Field(description="页面唯一 ID（用于 read_doc）")
    title: str = Field(description="页面标题")
    l1: str | None = Field(default=None)
    l2: str | None = Field(default=None)
    l3: str | None = Field(default=None)
    breadcrumbs: str | None = Field(default=None, description="面包屑路径")
    snippet: str = Field(description="匹配片段（含高亮标记 ...）")
    source_url: str = Field(description="原文 URL")


class NavRef(BaseModel):
    """导航引用：指向相关页面的 ID + 标题。"""
    id: int
    title: str


class DocContent(BaseModel):
    """read_doc 的返回。"""
    id: int
    title: str
    source_url: str
    l1: str | None = None
    l2: str | None = None
    l3: str | None = None
    breadcrumbs: str | None = None
    word_count: int
    content: str = Field(description="页面正文（纯文本，保留段落结构）")
    parent: NavRef | None = None
    prev: NavRef | None = None
    next: NavRef | None = None
    children: list[NavRef] = Field(default_factory=list)


class PageSummary(BaseModel):
    """页面摘要，用于 browse_topic 返回。"""
    id: int
    title: str
    l1: str | None = None
    l2: str | None = None
    l3: str | None = None
    breadcrumbs: str | None = None
    source_url: str


class PageContext(BaseModel):
    """get_page_context 的返回。"""
    id: int
    title: str
    parent: NavRef | None = None
    prev: NavRef | None = None
    next: NavRef | None = None
    children: list[NavRef] = Field(default_factory=list)


class L3Topic(BaseModel):
    """L3 主题（topic outline 中的叶子条目）。"""
    l3: str | None = None
    page_count: int
    sample_ids: list[int] = Field(default_factory=list, description="该主题下的前几个页面 ID")


class L2Section(BaseModel):
    """L2 章节（outline 中的一级项）。"""
    l2: str
    page_count: int
    l3_topics: list[L3Topic] = Field(default_factory=list)
    sample_pages: list[NavRef] = Field(default_factory=list, description="该 L2 的前几个代表页")


class TopicOutline(BaseModel):
    """get_topic_outline 的返回。给 agent 的结构化摘要。"""
    l1: str
    l2: str | None = None
    total_pages: int
    sections: list[L2Section] = Field(default_factory=list)
