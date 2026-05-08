#!/usr/bin/env python3
"""阶段 2：解析 raw_html + toc.html → SQLite FTS5 数据库。

用法:
  python -m scripts.build_index --base-url <URL>
"""

import argparse
import sqlite3
import sys
import time
from datetime import datetime, timezone

from scripts.common import add_base_url_arg, data_dir, parse_base_url
from scripts.fts_utils import cjk_space
from scripts.html_extractor import extract_page
from scripts.toc_parser import flatten_toc, parse_toc

# Schema 设计说明：
# - pages 表存储原始数据（MCP 返回时直接用）
# - pages_fts 表独立存储 CJK 预处理后的文本（每个 CJK 字符加空格）
# - 分词器用 unicode61 + 扩展 tokenchars（保留英文技术术语如 wt.fc.xxx）
# - 查询时同样对 query 做 cjk_space 预处理
SCHEMA_SQL = """
DROP TABLE IF EXISTS pages_fts;
DROP TABLE IF EXISTS pages;
DROP TABLE IF EXISTS meta;

CREATE TABLE pages (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    rel_html      TEXT NOT NULL UNIQUE,
    source_url    TEXT NOT NULL,
    title         TEXT NOT NULL,
    breadcrumbs   TEXT,
    l1            TEXT,
    l2            TEXT,
    l3            TEXT,
    depth         INTEGER,
    toc_order     INTEGER,
    word_count    INTEGER,
    content_html  TEXT NOT NULL,
    content_text  TEXT NOT NULL,
    parent_id     INTEGER REFERENCES pages(id),
    prev_id       INTEGER REFERENCES pages(id),
    next_id       INTEGER REFERENCES pages(id)
);
CREATE INDEX idx_pages_l1    ON pages(l1);
CREATE INDEX idx_pages_l2    ON pages(l2);
CREATE INDEX idx_pages_l1_l2 ON pages(l1, l2);
CREATE INDEX idx_pages_order ON pages(toc_order);

-- FTS5 独立存储模式（不使用 content='pages'），因为需要存预处理版本
-- tokenize=unicode61 tokenchars='._-' 保留英文技术术语（wt.fc.xxx / http-only 等）
CREATE VIRTUAL TABLE pages_fts USING fts5(
    title,
    breadcrumbs,
    l1, l2, l3,
    content,
    tokenize="unicode61 tokenchars '._-'"
);

CREATE TABLE meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def main():
    parser = argparse.ArgumentParser(description="构建 SQLite FTS5 索引")
    add_base_url_arg(parser)
    args = parser.parse_args()

    base_url, version, lang = parse_base_url(args.base_url)
    root = data_dir(version, lang)
    toc_path = root / "toc.html"
    raw_html_dir = root / "raw_html"
    db_path = root / "windchill.db"

    if not toc_path.exists():
        print(f"ERROR: toc.html 不存在: {toc_path}", file=sys.stderr)
        print("请先运行: python -m scripts.crawler --base-url ...", file=sys.stderr)
        return 1
    if not raw_html_dir.exists():
        print(f"ERROR: raw_html/ 不存在: {raw_html_dir}", file=sys.stderr)
        return 1

    print(f"[{version}/{lang}] 构建 SQLite FTS5 索引")
    print(f"  数据库: {db_path}")

    # 1. 解析 TOC
    print()
    print("=== 1. 解析 TOC ===")
    toc_roots = parse_toc(toc_path)
    flat = flatten_toc(toc_roots)
    print(f"  L1 节点: {len(toc_roots)}")
    print(f"  扁平页面总数: {len(flat)}")

    # 2. 创建数据库
    print()
    print("=== 2. 创建数据库 ===")
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA_SQL)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    print(f"  Schema 创建完成")

    # 3. 按 TOC 顺序插入页面
    print()
    print("=== 3. 解析并插入页面 ===")
    # 按 order 排序，保证 prev/next 计算正确
    ordered = sorted(flat.items(), key=lambda x: x[1]["order"])

    inserted = 0
    skipped = 0
    start = time.time()

    conn.execute("BEGIN")
    for rel_html, toc_info in ordered:
        html_path = raw_html_dir / rel_html
        if not html_path.exists():
            skipped += 1
            continue

        try:
            page = extract_page(html_path.read_bytes(), rel_html)
        except Exception as e:
            print(f"  [WARN] 解析失败 {rel_html}: {e}", file=sys.stderr)
            skipped += 1
            continue

        cursor = conn.execute(
            """
            INSERT INTO pages (
                rel_html, source_url, title, breadcrumbs,
                l1, l2, l3, depth, toc_order, word_count,
                content_html, content_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rel_html,
                base_url + rel_html,
                page.title,
                page.breadcrumbs,
                toc_info["l1"],
                toc_info["l2"],
                toc_info["l3"],
                toc_info["depth"],
                toc_info["order"],
                page.word_count,
                page.content_html,
                page.content_text,
            ),
        )
        page_id = cursor.lastrowid

        # 同步插入 FTS 索引（CJK 预处理后）
        conn.execute(
            """
            INSERT INTO pages_fts (rowid, title, breadcrumbs, l1, l2, l3, content)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page_id,
                cjk_space(page.title),
                cjk_space(page.breadcrumbs or ""),
                cjk_space(toc_info["l1"] or ""),
                cjk_space(toc_info["l2"] or ""),
                cjk_space(toc_info["l3"] or ""),
                cjk_space(page.content_text),
            ),
        )
        inserted += 1
        if inserted % 500 == 0:
            elapsed = time.time() - start
            rate = inserted / elapsed if elapsed > 0 else 0
            print(f"  进度: {inserted}/{len(ordered)}  ({rate:.0f} 页/秒)")

    conn.commit()
    print(f"  插入完成: {inserted} 页，跳过 {skipped} 页")

    # 4. 计算导航关系 (prev/next/parent)
    print()
    print("=== 4. 计算导航关系 ===")

    # 取出所有页面 (按 toc_order)
    rows = conn.execute(
        "SELECT id, rel_html, l1, l2, l3, depth, toc_order FROM pages ORDER BY toc_order"
    ).fetchall()
    id_list = [r[0] for r in rows]

    # prev/next: 相邻 toc_order
    conn.execute("BEGIN")
    for i, row in enumerate(rows):
        page_id = row[0]
        prev_id = id_list[i - 1] if i > 0 else None
        next_id = id_list[i + 1] if i < len(rows) - 1 else None
        conn.execute(
            "UPDATE pages SET prev_id = ?, next_id = ? WHERE id = ?",
            (prev_id, next_id, page_id),
        )
    conn.commit()
    print(f"  prev/next 更新完成")

    # parent: 按 l1/l2/l3 的祖先关系推断
    # 策略：对每页 p，找到深度更浅且 l1/l2/l3 前缀匹配的页，取 order 最接近但小于 p.order 的
    conn.execute("BEGIN")
    parents_set = 0
    for row in rows:
        page_id, rel_html, l1, l2, l3, depth, order = row
        if depth <= 1:
            continue
        # 在深度更浅的页中找匹配祖先
        parent_row = conn.execute(
            """
            SELECT id FROM pages
            WHERE toc_order < ?
              AND depth < ?
              AND l1 = ?
              AND (l2 IS ? OR l2 IS NULL)
              AND (l3 IS ? OR l3 IS NULL)
            ORDER BY toc_order DESC LIMIT 1
            """,
            (
                order,
                depth,
                l1,
                l2 if depth >= 3 else None,
                l3 if depth >= 4 else None,
            ),
        ).fetchone()
        if parent_row:
            conn.execute(
                "UPDATE pages SET parent_id = ? WHERE id = ?",
                (parent_row[0], page_id),
            )
            parents_set += 1
    conn.commit()
    print(f"  parent 更新完成（{parents_set} 个页面有父节点）")

    # 5. 写 meta 表
    print()
    print("=== 5. 写入元信息 ===")
    build_time = datetime.now(timezone.utc).isoformat()
    meta_rows = [
        ("version", version),
        ("lang", lang),
        ("base_url", base_url),
        ("build_time", build_time),
        ("page_count", str(inserted)),
        ("schema_version", "1"),
    ]
    conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta_rows)
    conn.commit()

    # 6. 优化
    print()
    print("=== 6. VACUUM + ANALYZE ===")
    conn.execute("INSERT INTO pages_fts(pages_fts) VALUES('optimize')")
    conn.commit()
    conn.execute("ANALYZE")
    conn.commit()
    conn.close()

    # VACUUM 需要在没有事务时独立运行
    conn = sqlite3.connect(db_path)
    conn.execute("VACUUM")
    conn.close()

    size_mb = db_path.stat().st_size / 1024 / 1024
    print(f"  数据库大小: {size_mb:.1f} MB")
    print()
    print(f"[{version}/{lang}] 索引构建完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
