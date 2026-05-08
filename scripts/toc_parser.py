"""TOC HTML 解析：构建完整层级树。

TOC 结构（WebWorks Reverb 格式）：
  <div id="toc:...">
    <ul>
      <li>                              ← L1（一级目录）
        <div class="ww_skin_toc_folder">
          <a class="WebWorks_TOC_Link" href="...">基本知识</a>
        </div>
        <ul>
          <li>                          ← L2
            <a class="WebWorks_TOC_Link" href="...">设置环境</a>
            <ul>
              <li>...</li>              ← L3+
            </ul>
          </li>
        </ul>
      </li>
    </ul>
  </div>
"""

from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup


@dataclass
class TocNode:
    """TOC 树节点。"""
    title: str
    depth: int                          # 1=L1, 2=L2, 3=L3, ...
    rel_html: str | None = None         # 指向的页面（None 表示纯虚拟节点）
    children: list["TocNode"] = field(default_factory=list)

    def iter_all(self):
        """深度优先遍历所有节点（含自身）。"""
        yield self
        for child in self.children:
            yield from child.iter_all()

    def iter_leaves_with_pages(self):
        """遍历所有有 rel_html 的节点（按 DFS 顺序）。"""
        for node in self.iter_all():
            if node.rel_html:
                yield node


def _extract_anchor(li_element):
    """从 <li> 中提取第一个 WebWorks TOC 链接。"""
    a = li_element.find("a", class_="WebWorks_TOC_Link", recursive=False)
    if not a:
        div = li_element.find("div", recursive=False)
        if div:
            a = div.find("a", class_="WebWorks_TOC_Link")
    return a


def _normalize_href(a_tag) -> str | None:
    """从 <a> 标签提取标准化的相对路径。"""
    if not a_tag:
        return None
    href = a_tag.get("href", "")
    if isinstance(href, list):
        href = href[0]
    if not href:
        return None
    href = href.split("#")[0]
    if href.startswith("Windchill_Help_Center/") and href.endswith(".html"):
        return href
    return None


def _parse_li(li, depth: int) -> TocNode | None:
    """递归解析单个 <li> 节点。"""
    a_tag = _extract_anchor(li)
    if not a_tag:
        return None

    title = a_tag.get_text(strip=True)
    if not title:
        return None

    rel_html = _normalize_href(a_tag)
    node = TocNode(title=title, depth=depth, rel_html=rel_html)

    sub_ul = li.find("ul", recursive=False)
    if sub_ul:
        for sub_li in sub_ul.find_all("li", recursive=False):
            child = _parse_li(sub_li, depth + 1)
            if child:
                node.children.append(child)

    return node


def parse_toc(toc_html_path: Path) -> list[TocNode]:
    """解析 TOC HTML，返回 L1 节点列表（每个 L1 含完整子树）。"""
    soup = BeautifulSoup(toc_html_path.read_bytes(), "lxml")

    toc_div = None
    for div in soup.find_all("div"):
        div_id = div.get("id", "")
        if isinstance(div_id, str) and div_id.startswith("toc:"):
            toc_div = div
            break
    if not toc_div:
        toc_div = soup.find("div", id="parcels")
    if not toc_div:
        return []

    top_ul = toc_div.find("ul", recursive=False)
    if not top_ul:
        return []

    roots: list[TocNode] = []
    for li in top_ul.find_all("li", recursive=False):
        node = _parse_li(li, depth=1)
        if node:
            roots.append(node)

    return roots


def flatten_toc(roots: list[TocNode]) -> dict[str, dict]:
    """扁平化 TOC 为 {rel_html: {l1, l2, l3, depth, order}} 字典。

    用于 build_index 快速为每个页面查层级信息。
    order 按 DFS 顺序从 0 递增，可用于计算 prev/next 关系。
    """
    flat: dict[str, dict] = {}
    order = 0

    def _walk(node: TocNode, ancestors: list[str]):
        nonlocal order
        current_path = ancestors + [node.title]
        if node.rel_html and node.rel_html not in flat:
            l1 = current_path[0] if len(current_path) >= 1 else None
            l2 = current_path[1] if len(current_path) >= 2 else None
            l3 = current_path[2] if len(current_path) >= 3 else None
            flat[node.rel_html] = {
                "l1": l1,
                "l2": l2,
                "l3": l3,
                "depth": node.depth,
                "order": order,
                "title": node.title,
                "ancestors": list(current_path[:-1]),
            }
            order += 1
        for child in node.children:
            _walk(child, current_path)

    for root in roots:
        _walk(root, [])

    return flat


def collect_rel_htmls(roots: list[TocNode]) -> list[str]:
    """收集所有 rel_html，按 DFS 顺序去重。"""
    seen = set()
    result: list[str] = []
    for root in roots:
        for node in root.iter_leaves_with_pages():
            if node.rel_html and node.rel_html not in seen:
                seen.add(node.rel_html)
                result.append(node.rel_html)
    return result
