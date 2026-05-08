"""单页 HTML 解析：抽取标题、面包屑、正文，转换自定义标题类为标准 h1-h6。

输入：PTC Windchill 原始页面 HTML
输出：结构化 dict，供 build_index 和 build_markdown 共同使用。
"""

import re
from dataclasses import dataclass
from pathlib import Path

from bs4 import BeautifulSoup, Tag


# WebWorks div class → heading 级别映射
HEADING_CLASSES = {
    "Title": 1,
    "Heading_1": 1,
    "Heading_2": 2,
    "Heading_3": 3,
    "Heading_4": 4,
    "Heading_5": 5,
    "Heading_6": 6,
    "Section_Title": -1,
    "Section_Title__0028ltr_0029": -1,
    "Table_Title": -2,
}

# 无用装饰性图片文件名模式（匹配 basename）
ICON_PATTERNS = [re.compile(p) for p in [
    r"^Icon",           # Icon*.gif / Icon*.png
    r"^Exp_Icon",       # Exp_Icon*.gif
    r"^Glyph",          # Glyph*.gif / Glyph*.png
    r"_16x16\.",        # note_16x16.png 等
    r"_32x32\.",
    r"_48x48\.",
    r"^space\.",        # space.png
    r"^footline\.",     # footline.png
]]


@dataclass
class ExtractedPage:
    """extract_page 返回的结构化数据。"""
    title: str
    breadcrumbs: str
    content_html: str       # 处理后 HTML（含 h1-h6，已过滤装饰图片）
    content_text: str       # 纯文本（get_text + 空白规范化）
    word_count: int
    images: list[str]       # 引用的本地图片相对路径（标准化后）


def is_icon_image(src: str) -> bool:
    """判断图片路径是否为装饰性图标。"""
    if not src:
        return True
    basename = src.rsplit("/", 1)[-1] if "/" in src else src
    return any(pat.search(basename) for pat in ICON_PATTERNS)


def normalize_relative_path(base_dir: str, rel_src: str) -> str:
    """解析相对路径中的 .. 得到标准路径。

    >>> normalize_relative_path("Windchill_Help_Center/foo", "../images/bar.png")
    'Windchill_Help_Center/images/bar.png'
    """
    parts = rel_src.split("/")
    current = base_dir.split("/") if base_dir else []
    for part in parts:
        if part == "..":
            if current:
                current.pop()
        elif part and part != ".":
            current.append(part)
    return "/".join(current)


def _convert_headings(content_div: Tag) -> None:
    """将 WebWorks 自定义 div class 标题转换为标准 <h1>-<h6>。

    - 第一个标题类 div → h1（无论其原始 Heading_N 级别）
    - 后续 Heading_N 按相对偏移计算
    - Section_Title 始终 h2，Table_Title 始终 h3
    """
    base_level = None
    for div in content_div.find_all("div"):
        div_classes = div.get("class", [])
        if not isinstance(div_classes, list):
            div_classes = [div_classes]

        matched_raw_level = None
        for cls in div_classes:
            if cls in HEADING_CLASSES:
                matched_raw_level = HEADING_CLASSES[cls]
                break

        if matched_raw_level is None:
            continue

        if matched_raw_level == -1:
            div.name = "h2"
            continue
        if matched_raw_level == -2:
            div.name = "h3"
            continue

        if base_level is None:
            base_level = matched_raw_level
            div.name = "h1"
        else:
            relative = matched_raw_level - base_level + 1
            div.name = f"h{max(2, min(6, relative))}"


def extract_page(html_bytes: bytes, rel_html: str) -> ExtractedPage:
    """解析单个 HTML，返回结构化数据。

    Args:
        html_bytes: HTML 文件原始字节
        rel_html: 相对路径（如 "Windchill_Help_Center/xxx/foo.html"），用于解析图片相对路径
    """
    soup = BeautifulSoup(html_bytes, "lxml")

    # 标题：优先 Title/Heading_* class，其次 <title>
    title = None
    for cls in ["Title", "Heading_1", "Heading_2", "Heading_3", "Heading_4", "Heading_5", "Heading_6"]:
        found = soup.find("div", class_=cls)
        if found:
            title = found.get_text(strip=True)
            break
    if not title:
        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else Path(rel_html).stem

    # 面包屑
    breadcrumb_div = soup.find("div", class_="ww_skin_breadcrumbs")
    breadcrumbs = breadcrumb_div.get_text(strip=True) if breadcrumb_div else ""

    # 正文容器
    content_div = soup.find("div", id="page_content")
    if not content_div:
        content_div = soup.find("div", id="page_content_container")
    if not content_div:
        content_div = soup.find("body")

    if content_div is None:
        return ExtractedPage(
            title=title,
            breadcrumbs=breadcrumbs,
            content_html="",
            content_text="",
            word_count=0,
            images=[],
        )

    # 预处理：h1-h6 标题转换
    _convert_headings(content_div)

    # 内联样式类 → 标准标签
    for span in content_div.find_all("span", class_="Bold"):
        span.name = "strong"
    for span in content_div.find_all("span", class_="Citation"):
        span.name = "em"
    for span in content_div.find_all("span", class_="uicontrol"):
        span.name = "code"

    # 过滤无用图片 + 收集有用图片路径
    html_dir = str(Path(rel_html).parent)
    images: list[str] = []
    for img in list(content_div.find_all("img")):
        src_attr = img.get("src", "")
        src = src_attr if isinstance(src_attr, str) else ""
        if not src or src.startswith("http") or src.startswith("data:"):
            continue
        basename = src.rsplit("/", 1)[-1] if "/" in src else src
        if any(pat.search(basename) for pat in ICON_PATTERNS):
            img.decompose()
            continue
        normalized = normalize_relative_path(html_dir, src)
        img["src"] = normalized  # 写回标准化路径（相对站点根）
        if normalized not in images:
            images.append(normalized)

    # 移除交互元素
    for el in content_div.find_all("div", class_="ww_skin_was_this_helpful_container"):
        el.decompose()
    for el in content_div.find_all("header", id="wwconnect_header"):
        el.decompose()
    for el in content_div.find_all(["script", "style", "noscript"]):
        el.decompose()

    # 输出 HTML
    content_html = str(content_div)

    # 输出纯文本（去标签 + 空白规范化）
    content_text = content_div.get_text(separator="\n", strip=True)
    content_text = re.sub(r"\n{3,}", "\n\n", content_text)

    # 字数（按中文字符 + 英文单词）
    word_count = len(re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+", content_text))

    return ExtractedPage(
        title=title,
        breadcrumbs=breadcrumbs,
        content_html=content_html,
        content_text=content_text,
        word_count=word_count,
        images=images,
    )
