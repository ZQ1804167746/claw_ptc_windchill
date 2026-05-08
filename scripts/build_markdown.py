#!/usr/bin/env python3
"""阶段 3：生成 4 种 Markdown 视图。

输出:
  markdown/all/with-images.md        单文件合并（带图片）
  markdown/all/no-images.md          单文件合并（无图片）
  markdown/tree/with-images/...      按 TOC 完整层级的目录树（带图片）
  markdown/tree/no-images/...        按 TOC 完整层级的目录树（无图片）

用法:
  python -m scripts.build_markdown --base-url <URL>
"""

import argparse
import os
import re
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from markdownify import markdownify as md_convert

from scripts.common import add_base_url_arg, data_dir, parse_base_url
from scripts.html_extractor import extract_page
from scripts.toc_parser import TocNode, parse_toc

# 文件名非法字符
_FS_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """清洗文件名：去除非法字符、合并空白、截断。"""
    name = name.strip()
    name = _FS_INVALID.sub("_", name)
    name = re.sub(r"\s+", " ", name)
    # 避免纯点/空
    name = name.strip(". ")
    if not name:
        name = "untitled"
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    return name


def html_to_markdown(html: str) -> str:
    """把 HTML 转 Markdown（保留 h1-h6 等格式）。"""
    md = md_convert(
        html,
        heading_style="ATX",
        strip=["script", "style", "noscript"],
    )
    # 清理多余空行
    md = re.sub(r"\n{4,}", "\n\n\n", md)
    return md


def strip_images_from_markdown(md: str) -> str:
    """彻底移除 markdown 中的图片引用。"""
    # ![alt](url) 和 ![alt](url "title")
    md = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", md)
    # 清理因移除产生的连续空行
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md


def rewrite_image_paths(md: str, md_file_path: Path, images_dir: Path) -> str:
    """把 md 中图片的站点相对路径改写为 md_file_path 到 images_dir 的相对路径。

    html_extractor 已经把 img src 标准化为 "Windchill_Help_Center/images/xxx.png" 形式。
    这里需要计算 md_file_path.parent 到 images_dir/xxx 的相对路径。
    """
    def replacer(match):
        alt = match.group(1)
        src = match.group(2).strip()
        # src 形如 Windchill_Help_Center/images/foo.png
        if src.startswith("http") or src.startswith("data:"):
            return match.group(0)
        img_abs = images_dir / src
        try:
            rel = os.path.relpath(img_abs, md_file_path.parent)
        except ValueError:
            rel = str(img_abs)
        return f"![{alt}]({rel})"

    return re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", replacer, md)


@dataclass
class PageData:
    """缓存每个页面的转换结果。"""
    rel_html: str
    title: str
    breadcrumbs: str
    source_url: str
    markdown_raw: str       # 原始 markdown（图片路径为站点相对路径）
    markdown_no_images: str
    ancestors: list[str]    # [L1, L2, L3, ...] 路径
    depth: int              # TOC 深度


def _build_front_matter(meta: dict) -> str:
    """生成简单的 YAML frontmatter。"""
    lines = ["---"]
    for k, v in meta.items():
        if v is None or v == "":
            continue
        if isinstance(v, list):
            if not v:
                continue
            v_str = "[" + ", ".join(f'"{x}"' for x in v) + "]"
            lines.append(f"{k}: {v_str}")
        elif isinstance(v, int):
            lines.append(f"{k}: {v}")
        else:
            s = str(v).replace('"', '\\"')
            lines.append(f'{k}: "{s}"')
    lines.append("---")
    return "\n".join(lines)


def write_all_single_files(
    all_pages: list[PageData],
    out_dir: Path,
    images_dir: Path,
    version: str,
    lang: str,
):
    """写 markdown/all/{with-images,no-images}.md"""
    out_dir.mkdir(parents=True, exist_ok=True)

    build_time = datetime.now().strftime("%Y-%m-%d")
    header = (
        f"# Windchill {version} 帮助中心（{lang}）\n\n"
        f"总计 {len(all_pages)} 页，生成于 {build_time}\n\n"
    )

    # with-images 版
    with_path = out_dir / "with-images.md"
    current_l1 = None
    current_l2 = None
    with with_path.open("w", encoding="utf-8") as f:
        f.write(header)
        for page in all_pages:
            l1 = page.ancestors[0] if len(page.ancestors) >= 1 else None
            l2 = page.ancestors[1] if len(page.ancestors) >= 2 else None
            if l1 and l1 != current_l1:
                f.write(f"\n\n---\n\n# {l1}\n")
                current_l1 = l1
                current_l2 = None
            if l2 and l2 != current_l2:
                f.write(f"\n## {l2}\n")
                current_l2 = l2
            f.write(f"\n### {page.title}\n\n")
            f.write(f"> 来源: {page.source_url}\n\n")
            md = rewrite_image_paths(page.markdown_raw, with_path, images_dir)
            f.write(md)
            f.write("\n")
    print(f"  写入 {with_path.name} ({with_path.stat().st_size / 1024 / 1024:.1f} MB)")

    # no-images 版
    no_path = out_dir / "no-images.md"
    current_l1 = None
    current_l2 = None
    with no_path.open("w", encoding="utf-8") as f:
        f.write(header)
        for page in all_pages:
            l1 = page.ancestors[0] if len(page.ancestors) >= 1 else None
            l2 = page.ancestors[1] if len(page.ancestors) >= 2 else None
            if l1 and l1 != current_l1:
                f.write(f"\n\n---\n\n# {l1}\n")
                current_l1 = l1
                current_l2 = None
            if l2 and l2 != current_l2:
                f.write(f"\n## {l2}\n")
                current_l2 = l2
            f.write(f"\n### {page.title}\n\n")
            f.write(f"> 来源: {page.source_url}\n\n")
            f.write(page.markdown_no_images)
            f.write("\n")
    print(f"  写入 {no_path.name} ({no_path.stat().st_size / 1024 / 1024:.1f} MB)")


def _walk_and_write_tree(
    toc_roots: list[TocNode],
    pages_map: dict[str, PageData],
    tree_root: Path,
    images_dir: Path,
    with_images: bool,
):
    """按 TOC 层级递归写 md 文件。"""

    # 用于全局序号分配（每个目录内的子节点序号从 1 开始）
    def process_node(node: TocNode, parent_dir: Path, index: int):
        """处理一个 TOC 节点。根据有无子节点决定是目录还是单文件。"""
        sanitized = sanitize_filename(node.title)
        prefix = f"{index:02d}_"

        if node.children:
            # 有子节点：建目录
            sub_dir = parent_dir / f"{prefix}{sanitized}"
            sub_dir.mkdir(parents=True, exist_ok=True)

            # 如果节点本身有页面内容，写 _index.md
            if node.rel_html and node.rel_html in pages_map:
                page = pages_map[node.rel_html]
                index_md = sub_dir / "_index.md"
                _write_page_md(page, index_md, images_dir, with_images, is_index=True)

            # 递归处理子节点
            for i, child in enumerate(node.children, 1):
                process_node(child, sub_dir, i)
        else:
            # 叶子节点：建文件
            if node.rel_html and node.rel_html in pages_map:
                page = pages_map[node.rel_html]
                md_path = parent_dir / f"{prefix}{sanitized}.md"
                _write_page_md(page, md_path, images_dir, with_images, is_index=False)

    tree_root.mkdir(parents=True, exist_ok=True)
    for i, root in enumerate(toc_roots, 1):
        process_node(root, tree_root, i)


def _write_page_md(
    page: PageData,
    md_path: Path,
    images_dir: Path,
    with_images: bool,
    is_index: bool,
):
    """写入单个页面 md。"""
    _ = is_index  # 目前未使用但保留语义
    meta = {
        "title": page.title,
        "source": page.source_url,
        "path": " / ".join(page.ancestors + [page.title]) if page.ancestors else page.title,
        "l1": page.ancestors[0] if len(page.ancestors) >= 1 else "",
        "l2": page.ancestors[1] if len(page.ancestors) >= 2 else "",
        "l3": page.ancestors[2] if len(page.ancestors) >= 3 else "",
        "depth": page.depth,
    }
    front = _build_front_matter(meta)

    if with_images:
        body = rewrite_image_paths(page.markdown_raw, md_path, images_dir)
    else:
        body = page.markdown_no_images

    md_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.write_text(f"{front}\n\n{body}\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="生成 4 种 Markdown 视图")
    add_base_url_arg(parser)
    args = parser.parse_args()

    base_url, version, lang = parse_base_url(args.base_url)
    root = data_dir(version, lang)
    toc_path = root / "toc.html"
    raw_html_dir = root / "raw_html"
    images_dir = root / "images"
    markdown_dir = root / "markdown"

    if not toc_path.exists() or not raw_html_dir.exists():
        print(f"ERROR: 缺失 toc.html 或 raw_html/，请先运行 crawler", file=sys.stderr)
        return 1

    print(f"[{version}/{lang}] 生成 Markdown 视图")

    # 1. 解析 TOC
    print()
    print("=== 1. 解析 TOC ===")
    toc_roots = parse_toc(toc_path)
    print(f"  L1 节点数: {len(toc_roots)}")

    # 2. 按 DFS 顺序遍历，缓存每页的转换结果
    print()
    print("=== 2. 转换每页 HTML → Markdown ===")

    pages_map: dict[str, PageData] = {}
    ordered_pages: list[PageData] = []
    skipped = 0

    def walk(node: TocNode, ancestors: list[str]):
        nonlocal skipped
        current_path = ancestors + [node.title]
        if node.rel_html and node.rel_html not in pages_map:
            html_file = raw_html_dir / node.rel_html
            if not html_file.exists():
                skipped += 1
            else:
                try:
                    extracted = extract_page(html_file.read_bytes(), node.rel_html)
                    md_raw = html_to_markdown(extracted.content_html)
                    md_no_img = strip_images_from_markdown(md_raw)
                    page_data = PageData(
                        rel_html=node.rel_html,
                        title=extracted.title or node.title,
                        breadcrumbs=extracted.breadcrumbs,
                        source_url=base_url + node.rel_html,
                        markdown_raw=md_raw,
                        markdown_no_images=md_no_img,
                        ancestors=list(current_path[:-1]),
                        depth=node.depth,
                    )
                    pages_map[node.rel_html] = page_data
                    ordered_pages.append(page_data)
                    if len(ordered_pages) % 500 == 0:
                        print(f"  进度: {len(ordered_pages)} 页")
                except Exception as e:
                    print(f"  [WARN] 解析失败 {node.rel_html}: {e}", file=sys.stderr)
                    skipped += 1

        for child in node.children:
            walk(child, current_path)

    for r in toc_roots:
        walk(r, [])

    print(f"  完成: {len(ordered_pages)} 页，跳过 {skipped} 页")

    # 3. 视图 1: all/with-images.md + all/no-images.md
    print()
    print("=== 3. 生成单文件视图 all/ ===")
    all_dir = markdown_dir / "all"
    write_all_single_files(ordered_pages, all_dir, images_dir, version, lang)

    # 4. 视图 2: tree/with-images/
    print()
    print("=== 4. 生成目录树视图 tree/with-images/ ===")
    tree_with = markdown_dir / "tree" / "with-images"
    # 清空已有目录
    if tree_with.exists():
        import shutil
        shutil.rmtree(tree_with)
    _walk_and_write_tree(toc_roots, pages_map, tree_with, images_dir, with_images=True)
    count_with = sum(1 for _ in tree_with.rglob("*.md"))
    print(f"  生成 {count_with} 个 md 文件")

    # 5. 视图 3: tree/no-images/
    print()
    print("=== 5. 生成目录树视图 tree/no-images/ ===")
    tree_no = markdown_dir / "tree" / "no-images"
    if tree_no.exists():
        import shutil
        shutil.rmtree(tree_no)
    _walk_and_write_tree(toc_roots, pages_map, tree_no, images_dir, with_images=False)
    count_no = sum(1 for _ in tree_no.rglob("*.md"))
    print(f"  生成 {count_no} 个 md 文件")

    print()
    print(f"[{version}/{lang}] Markdown 视图生成完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
