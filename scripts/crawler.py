#!/usr/bin/env python3
"""阶段 1：下载 TOC + HTML + 图片。

用法:
  python -m scripts.crawler --base-url <URL>
  python -m scripts.crawler --base-url <URL> --overwrite       # 覆盖已下载文件
  python -m scripts.crawler --base-url <URL> --no-images       # 跳过图片下载
"""

import argparse
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from scripts.common import (
    MAX_RETRIES,
    MAX_WORKERS,
    UA,
    add_base_url_arg,
    data_dir,
    parse_base_url,
)
from scripts.html_extractor import ICON_PATTERNS, normalize_relative_path
from scripts.toc_parser import collect_rel_htmls, parse_toc

session = requests.Session()
session.headers.update({"User-Agent": UA})


def _fetch_with_retry(url: str, delay_range=(0.2, 0.4)) -> bytes | None:
    """带重试的 HTTP GET。"""
    for attempt in range(MAX_RETRIES):
        time.sleep(random.uniform(*delay_range))
        try:
            resp = session.get(url, timeout=30)
            if resp.status_code == 200:
                return resp.content
            if resp.status_code == 429:
                time.sleep(2 ** (attempt + 1))
                continue
            return None
        except requests.RequestException:
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 ** (attempt + 1))
    return None


def download_toc(base_url: str, toc_path: Path, overwrite: bool) -> bool:
    """下载 TOC HTML 到 toc_path。"""
    if toc_path.exists() and not overwrite:
        print(f"  [SKIP] TOC 已存在: {toc_path}")
        return True

    url = base_url + "Windchill_Help_Center.html"
    print(f"  下载 TOC: {url}")
    content = _fetch_with_retry(url)
    if not content:
        print(f"  [FAIL] TOC 下载失败", file=sys.stderr)
        return False

    toc_path.parent.mkdir(parents=True, exist_ok=True)
    toc_path.write_bytes(content)
    print(f"  [OK] TOC 保存: {toc_path}")
    return True


def download_html_batch(
    base_url: str,
    rel_paths: list[str],
    raw_html_dir: Path,
    overwrite: bool,
) -> tuple[int, int, int, list[str]]:
    """并发下载 HTML。返回 (ok, skip, fail, failures)。"""
    counts = [0, 0, 0]  # ok, skip, fail
    failures: list[str] = []

    def _fetch_one(rel: str) -> str:
        dest = raw_html_dir / rel
        if dest.exists() and not overwrite and dest.stat().st_size > 0:
            return "SKIP"
        content = _fetch_with_retry(base_url + rel)
        if content is None:
            return f"FAIL:{rel}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return "OK"

    total = len(rel_paths)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(_fetch_one, p): p for p in rel_paths}
        for i, fut in enumerate(as_completed(futures), 1):
            result = fut.result()
            if result == "OK":
                counts[0] += 1
            elif result == "SKIP":
                counts[1] += 1
            else:
                counts[2] += 1
                failures.append(result[5:])
            if i % 100 == 0 or i == total:
                print(f"  HTML: {i}/{total}  OK={counts[0]} SKIP={counts[1]} FAIL={counts[2]}")

    return counts[0], counts[1], counts[2], failures


def collect_image_paths(raw_html_dir: Path) -> set[str]:
    """扫描 raw_html/ 中所有 <img src>，返回标准化后的本地图片相对路径集合。

    自动应用 ICON_PATTERNS 过滤装饰性图标。
    """
    img_paths: set[str] = set()
    html_files = list(raw_html_dir.rglob("*.html"))
    print(f"  扫描 {len(html_files)} 个 HTML...")

    for html_file in html_files:
        rel_html = html_file.relative_to(raw_html_dir)
        html_dir = str(rel_html.parent)
        try:
            soup = BeautifulSoup(html_file.read_bytes(), "lxml")
        except Exception:
            continue
        for img in soup.find_all("img"):
            src_attr = img.get("src", "")
            src = src_attr.strip() if isinstance(src_attr, str) else ""
            if not src or src.startswith("http") or src.startswith("data:"):
                continue
            basename = src.rsplit("/", 1)[-1] if "/" in src else src
            if any(pat.search(basename) for pat in ICON_PATTERNS):
                continue
            normalized = normalize_relative_path(html_dir, src)
            if normalized and "." in normalized.rsplit("/", 1)[-1]:
                img_paths.add(normalized)
    return img_paths


def download_image_batch(
    base_url: str,
    img_paths: list[str],
    images_dir: Path,
    overwrite: bool,
) -> tuple[int, int, int, list[str]]:
    """并发下载图片。"""
    counts = [0, 0, 0]
    failures: list[str] = []

    def _fetch_one(rel: str) -> str:
        dest = images_dir / rel
        if dest.exists() and not overwrite and dest.stat().st_size > 0:
            return "SKIP"
        content = _fetch_with_retry(base_url + rel, delay_range=(0.1, 0.3))
        if content is None:
            return f"FAIL:{rel}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return "OK"

    total = len(img_paths)
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(_fetch_one, p): p for p in img_paths}
        for i, fut in enumerate(as_completed(futures), 1):
            result = fut.result()
            if result == "OK":
                counts[0] += 1
            elif result == "SKIP":
                counts[1] += 1
            else:
                counts[2] += 1
                failures.append(result[5:])
            if i % 50 == 0 or i == total:
                print(f"  图片: {i}/{total}  OK={counts[0]} SKIP={counts[1]} FAIL={counts[2]}")

    return counts[0], counts[1], counts[2], failures


def main():
    parser = argparse.ArgumentParser(description="下载 Windchill 帮助中心数据")
    add_base_url_arg(parser)
    parser.add_argument("--overwrite", action="store_true",
                        help="覆盖已有文件（默认跳过已存在的）")
    parser.add_argument("--no-images", action="store_true",
                        help="跳过图片下载")
    args = parser.parse_args()

    base_url, version, lang = parse_base_url(args.base_url)
    root = data_dir(version, lang)
    toc_path = root / "toc.html"
    raw_html_dir = root / "raw_html"
    images_dir = root / "images"

    print(f"[{version}/{lang}] 爬取 {base_url}")
    print(f"  数据目录: {root}")
    mode = "覆盖" if args.overwrite else "跳过已有"
    print(f"  模式: {mode}")
    print()

    # 1. 下载 TOC
    print("=== 1. 下载 TOC ===")
    if not download_toc(base_url, toc_path, args.overwrite):
        return 1

    # 2. 解析 TOC → manifest
    print()
    print("=== 2. 解析 manifest ===")
    toc_roots = parse_toc(toc_path)
    rel_paths = collect_rel_htmls(toc_roots)
    print(f"  共 {len(rel_paths)} 个页面链接")

    # 3. 下载 HTML
    print()
    print("=== 3. 下载 HTML ===")
    ok, skip, fail, failures = download_html_batch(base_url, rel_paths, raw_html_dir, args.overwrite)
    print(f"  HTML 完成: OK={ok} SKIP={skip} FAIL={fail}")
    if failures:
        print(f"  失败页面（前 10 个）:")
        for f in failures[:10]:
            print(f"    {f}")

    # 4. 下载图片
    if not args.no_images:
        print()
        print("=== 4. 下载图片 ===")
        img_paths = collect_image_paths(raw_html_dir)
        print(f"  发现 {len(img_paths)} 张非装饰性图片")
        if img_paths:
            ok, skip, fail, failures = download_image_batch(
                base_url, sorted(img_paths), images_dir, args.overwrite
            )
            print(f"  图片完成: OK={ok} SKIP={skip} FAIL={fail}")
            if failures:
                print(f"  失败图片（前 10 个）:")
                for f in failures[:10]:
                    print(f"    {f}")

    print()
    print(f"[{version}/{lang}] 爬取完成")
    return 0


if __name__ == "__main__":
    sys.exit(main())
