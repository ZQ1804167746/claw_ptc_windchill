"""SQLite 只读连接 + 查询封装。

MCP Server 启动时建立全局只读连接，所有工具共用。
"""

import sqlite3
from pathlib import Path

from scripts.fts_utils import (
    column_query as _column_query,
    normalize_query as _normalize_query,
    relaxed_query as _relaxed_query,
)

from server.models import (
    DocContent,
    HierarchyResult,
    L1Summary,
    L2Section,
    L2Summary,
    L3Topic,
    NavRef,
    PageContext,
    PageSummary,
    SearchHit,
    TopicOutline,
)
from server.query import unspace_cjk


class WindchillDB:
    """SQLite 查询封装（只读）。"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.conn = sqlite3.connect(
            f"file:{db_path}?mode=ro",
            uri=True,
            check_same_thread=False,  # FastMCP 是多线程的
        )
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA query_only = ON")

    def close(self):
        self.conn.close()

    # ----- list_hierarchy -----

    def list_l1(self) -> HierarchyResult:
        rows = self.conn.execute(
            """
            SELECT l1, COUNT(DISTINCT l2) AS l2_count, COUNT(*) AS page_count
            FROM pages
            WHERE l1 IS NOT NULL
            GROUP BY l1
            ORDER BY MIN(toc_order)
            """
        ).fetchall()
        items = [
            L1Summary(l1=r["l1"], l2_count=r["l2_count"], page_count=r["page_count"])
            for r in rows
        ]
        return HierarchyResult(l1=None, items=items)

    def list_l2(self, l1: str) -> HierarchyResult:
        rows = self.conn.execute(
            """
            SELECT l2, COUNT(*) AS page_count
            FROM pages
            WHERE l1 = ? AND l2 IS NOT NULL
            GROUP BY l2
            ORDER BY MIN(toc_order)
            """,
            (l1,),
        ).fetchall()
        items = [L2Summary(l2=r["l2"], page_count=r["page_count"]) for r in rows]
        return HierarchyResult(l1=l1, items=items)

    # ----- search_docs -----

    # BM25 权重（FTS5 表列顺序: title, breadcrumbs, l1, l2, l3, content）
    # 标题权重最高，其次面包屑，然后 L1/L2/L3，最后正文
    _BM25_WEIGHTS = (10.0, 5.0, 2.0, 2.0, 2.0, 1.0)

    def _fts_search_raw(
        self,
        fts_query: str,
        l1: str | None,
        l2: str | None,
        limit: int,
    ) -> list:
        """底层 FTS5 查询，返回 Row 列表。"""
        where_extra = []
        params: list = [fts_query]
        if l1:
            where_extra.append("p.l1 = ?")
            params.append(l1)
        if l2:
            where_extra.append("p.l2 = ?")
            params.append(l2)
        where_clause = ""
        if where_extra:
            where_clause = " AND " + " AND ".join(where_extra)

        bm25 = ", ".join(str(w) for w in self._BM25_WEIGHTS)
        params.append(limit)

        sql = f"""
            SELECT
                p.id, p.title, p.l1, p.l2, p.l3, p.breadcrumbs, p.source_url,
                snippet(pages_fts, -1, '<<', '>>', ' … ', 48) AS snip
            FROM pages_fts
            JOIN pages p ON pages_fts.rowid = p.id
            WHERE pages_fts MATCH ? {where_clause}
            ORDER BY bm25(pages_fts, {bm25})
            LIMIT ?
        """
        return self.conn.execute(sql, params).fetchall()

    def _rows_to_hits(self, rows) -> list[SearchHit]:
        return [
            SearchHit(
                id=r["id"],
                title=r["title"],
                l1=r["l1"],
                l2=r["l2"],
                l3=r["l3"],
                breadcrumbs=r["breadcrumbs"],
                snippet=unspace_cjk(r["snip"] or ""),
                source_url=r["source_url"],
            )
            for r in rows
        ]

    def search(
        self,
        user_query: str,
        l1: str | None = None,
        l2: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """全文搜索。内部处理 query 规范化和多级 fallback。

        Fallback 策略（尽量返回结果，避免 agent 循环）：
          1. strict AND + l1 + l2
          2. strict AND + l1   （去掉 l2）
          3. strict AND        （去掉 l1/l2 过滤）
          4. relaxed OR        （所有 token OR 连接）
          所有级别中任一返回非空即停止。
        """
        if not user_query:
            return []

        strict = _normalize_query(user_query)
        if not strict:
            return []

        # 级别 1: strict + 完整过滤
        rows = self._fts_search_raw(strict, l1, l2, limit)
        if rows:
            return self._rows_to_hits(rows)

        # 级别 2: strict + 仅 l1
        if l2:
            rows = self._fts_search_raw(strict, l1, None, limit)
            if rows:
                return self._rows_to_hits(rows)

        # 级别 3: strict + 无过滤
        if l1 or l2:
            rows = self._fts_search_raw(strict, None, None, limit)
            if rows:
                return self._rows_to_hits(rows)

        # 级别 4: relaxed OR（无过滤，最大召回）
        relaxed = _relaxed_query(user_query)
        if relaxed and relaxed != strict:
            rows = self._fts_search_raw(relaxed, None, None, limit)
            if rows:
                return self._rows_to_hits(rows)

        return []

    def search_titles(
        self,
        user_query: str,
        l1: str | None = None,
        l2: str | None = None,
        limit: int = 10,
    ) -> list[SearchHit]:
        """只在标题列上搜索。用于快速精确定位主题。

        Fallback：
          1. title 列 + 过滤
          2. title 列 + 无过滤
          3. 若仍无结果，退化到普通 search（正文也搜）
        """
        if not user_query:
            return []
        title_q = _column_query(user_query, "title")
        if not title_q:
            return []
        # 级别 1
        rows = self._fts_search_raw(title_q, l1, l2, limit)
        if rows:
            return self._rows_to_hits(rows)
        # 级别 2: 去掉过滤
        if l1 or l2:
            rows = self._fts_search_raw(title_q, None, None, limit)
            if rows:
                return self._rows_to_hits(rows)
        # 级别 3: 退化到正文搜索
        return self.search(user_query, None, None, limit)

    def find_related(self, page_id: int, n: int = 5) -> list[SearchHit]:
        """基于 title + breadcrumbs 找相关页面。"""
        row = self.conn.execute(
            "SELECT title, breadcrumbs, l1 FROM pages WHERE id = ?",
            (page_id,),
        ).fetchone()
        if not row:
            return []
        # 用 title 作为查询源
        query = row["title"]
        fts_q = _relaxed_query(query)
        if not fts_q:
            return []
        # 搜索 + 排除自身
        rows = self.conn.execute(
            f"""
            SELECT
                p.id, p.title, p.l1, p.l2, p.l3, p.breadcrumbs, p.source_url,
                snippet(pages_fts, 0, '<<', '>>', ' … ', 32) AS snip
            FROM pages_fts
            JOIN pages p ON pages_fts.rowid = p.id
            WHERE pages_fts MATCH ? AND p.id != ?
            ORDER BY bm25(pages_fts, {", ".join(str(w) for w in self._BM25_WEIGHTS)})
            LIMIT ?
            """,
            (fts_q, page_id, n),
        ).fetchall()
        return self._rows_to_hits(rows)

    def get_topic_outline(self, l1: str, l2: str | None = None) -> TopicOutline | None:
        """返回某分类的结构化摘要（L2→L3 树 + 代表页）。

        避免 browse_topic 一次返回几百页导致 agent 循环。
        """
        if l2 is None:
            # 检查 l1 是否存在
            total = self.conn.execute(
                "SELECT COUNT(*) AS n FROM pages WHERE l1 = ?", (l1,)
            ).fetchone()
            if not total or total["n"] == 0:
                return None

            l2_rows = self.conn.execute(
                """
                SELECT l2, COUNT(*) AS page_count, MIN(toc_order) AS first_order
                FROM pages
                WHERE l1 = ? AND l2 IS NOT NULL
                GROUP BY l2
                ORDER BY first_order
                """,
                (l1,),
            ).fetchall()

            sections: list[L2Section] = []
            for row in l2_rows:
                l2_name = row["l2"]
                # L3 主题分组
                l3_rows = self.conn.execute(
                    """
                    SELECT l3, COUNT(*) AS n, MIN(id) AS first_id
                    FROM pages
                    WHERE l1 = ? AND l2 = ? AND l3 IS NOT NULL
                    GROUP BY l3
                    ORDER BY MIN(toc_order)
                    LIMIT 15
                    """,
                    (l1, l2_name),
                ).fetchall()
                l3_topics = [
                    L3Topic(l3=r["l3"], page_count=r["n"], sample_ids=[r["first_id"]])
                    for r in l3_rows
                ]
                # 代表页（L2 下前 3 个页面）
                sample_rows = self.conn.execute(
                    """
                    SELECT id, title FROM pages
                    WHERE l1 = ? AND l2 = ?
                    ORDER BY toc_order
                    LIMIT 3
                    """,
                    (l1, l2_name),
                ).fetchall()
                sample_pages = [NavRef(id=r["id"], title=r["title"]) for r in sample_rows]
                sections.append(
                    L2Section(
                        l2=l2_name,
                        page_count=row["page_count"],
                        l3_topics=l3_topics,
                        sample_pages=sample_pages,
                    )
                )

            return TopicOutline(
                l1=l1,
                l2=None,
                total_pages=total["n"],
                sections=sections,
            )
        else:
            # 指定 L2：返回该 L2 下的 L3 分组和代表页
            total = self.conn.execute(
                "SELECT COUNT(*) AS n FROM pages WHERE l1 = ? AND l2 = ?",
                (l1, l2),
            ).fetchone()
            if not total or total["n"] == 0:
                return None

            l3_rows = self.conn.execute(
                """
                SELECT l3, COUNT(*) AS n, MIN(id) AS first_id
                FROM pages
                WHERE l1 = ? AND l2 = ?
                GROUP BY l3
                ORDER BY MIN(toc_order)
                """,
                (l1, l2),
            ).fetchall()
            l3_topics = [
                L3Topic(
                    l3=r["l3"],
                    page_count=r["n"],
                    sample_ids=[r["first_id"]],
                )
                for r in l3_rows
            ]
            sample_rows = self.conn.execute(
                """
                SELECT id, title FROM pages
                WHERE l1 = ? AND l2 = ?
                ORDER BY toc_order
                LIMIT 5
                """,
                (l1, l2),
            ).fetchall()
            sample_pages = [NavRef(id=r["id"], title=r["title"]) for r in sample_rows]

            return TopicOutline(
                l1=l1,
                l2=l2,
                total_pages=total["n"],
                sections=[
                    L2Section(
                        l2=l2,
                        page_count=total["n"],
                        l3_topics=l3_topics,
                        sample_pages=sample_pages,
                    )
                ],
            )

    # ----- read_doc -----

    def read_doc(self, page_id: int) -> DocContent | None:
        row = self.conn.execute(
            """
            SELECT id, title, source_url, breadcrumbs, l1, l2, l3,
                   word_count, content_text,
                   parent_id, prev_id, next_id
            FROM pages WHERE id = ?
            """,
            (page_id,),
        ).fetchone()
        if not row:
            return None

        parent = self._get_nav(row["parent_id"])
        prev_ = self._get_nav(row["prev_id"])
        next_ = self._get_nav(row["next_id"])
        children = self._get_children_nav(row["id"])

        return DocContent(
            id=row["id"],
            title=row["title"],
            source_url=row["source_url"],
            l1=row["l1"],
            l2=row["l2"],
            l3=row["l3"],
            breadcrumbs=row["breadcrumbs"],
            word_count=row["word_count"] or 0,
            content=row["content_text"],
            parent=parent,
            prev=prev_,
            next=next_,
            children=children,
        )

    def _get_nav(self, page_id: int | None) -> NavRef | None:
        if page_id is None:
            return None
        row = self.conn.execute(
            "SELECT id, title FROM pages WHERE id = ?", (page_id,)
        ).fetchone()
        if not row:
            return None
        return NavRef(id=row["id"], title=row["title"])

    def _get_children_nav(self, page_id: int) -> list[NavRef]:
        rows = self.conn.execute(
            """
            SELECT id, title FROM pages
            WHERE parent_id = ?
            ORDER BY toc_order
            """,
            (page_id,),
        ).fetchall()
        return [NavRef(id=r["id"], title=r["title"]) for r in rows]

    # ----- browse_topic -----

    def browse(
        self,
        l1: str,
        l2: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[PageSummary]:
        """列出某分类下的页面（支持分页，避免一次返回过多）。"""
        if l2 is None:
            rows = self.conn.execute(
                """
                SELECT id, title, l1, l2, l3, breadcrumbs, source_url
                FROM pages
                WHERE l1 = ?
                ORDER BY toc_order
                LIMIT ? OFFSET ?
                """,
                (l1, limit, offset),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT id, title, l1, l2, l3, breadcrumbs, source_url
                FROM pages
                WHERE l1 = ? AND l2 = ?
                ORDER BY toc_order
                LIMIT ? OFFSET ?
                """,
                (l1, l2, limit, offset),
            ).fetchall()
        return [
            PageSummary(
                id=r["id"],
                title=r["title"],
                l1=r["l1"],
                l2=r["l2"],
                l3=r["l3"],
                breadcrumbs=r["breadcrumbs"],
                source_url=r["source_url"],
            )
            for r in rows
        ]

    # ----- get_page_context -----

    def get_context(self, page_id: int) -> PageContext | None:
        row = self.conn.execute(
            "SELECT id, title, parent_id, prev_id, next_id FROM pages WHERE id = ?",
            (page_id,),
        ).fetchone()
        if not row:
            return None
        return PageContext(
            id=row["id"],
            title=row["title"],
            parent=self._get_nav(row["parent_id"]),
            prev=self._get_nav(row["prev_id"]),
            next=self._get_nav(row["next_id"]),
            children=self._get_children_nav(row["id"]),
        )

    # ----- meta -----

    def get_meta(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM meta").fetchall()
        return {r["key"]: r["value"] for r in rows}
