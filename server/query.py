"""FTS5 查询规范化（server 侧）。

复用 scripts/fts_utils 中的 normalize_query，但作为 server 独立模块方便
未来 server 从 scripts/ 解耦。
"""

import re
import sys
from pathlib import Path

# 让 server 能找到 scripts 模块
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.fts_utils import normalize_query as _normalize_query  # noqa: E402

_CJK_RANGE = r"\u4e00-\u9fff\u3400-\u4dbf\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af"

# 合并相邻的 CJK 高亮标记: <<配>> <<置>> → <<配置>>
_ADJACENT_HIGHLIGHT_RE = re.compile(
    f"<<([^<>]*[{_CJK_RANGE}])>>\\s*<<([{_CJK_RANGE}][^<>]*?)>>"
)
# 合并 CJK 字符间的空格
_CJK_SPACE_RE = re.compile(f"([{_CJK_RANGE}])[ \\t]+([{_CJK_RANGE}])")
# 合并 CJK 字符与高亮标记之间的多余空格
_CJK_HIGHLIGHT_SPACE_RE = re.compile(f"([{_CJK_RANGE}])[ \\t]+(<<)")
_HIGHLIGHT_CJK_SPACE_RE = re.compile(f"(>>)[ \\t]+([{_CJK_RANGE}])")


def normalize_query(q: str) -> str:
    """直接转发 scripts 侧实现。"""
    return _normalize_query(q)


def unspace_cjk(text: str) -> str:
    """还原 CJK 预处理产生的空格和碎片化高亮。

    处理内容：
    1. 合并相邻的 CJK 高亮标记：`<<配>> <<置>>` → `<<配置>>`
    2. 合并 CJK 字符之间的空格：`配 置` → `配置`
    3. 合并 CJK 字符与高亮标记之间的多余空格
    4. 最终把 `<<` `>>` 替换为 markdown 加粗 `**`
    """
    if not text:
        return ""

    current = text
    prev = None
    while prev != current:
        prev = current
        current = _ADJACENT_HIGHLIGHT_RE.sub(lambda m: f"<<{m.group(1)}{m.group(2)}>>", current)

    prev = None
    while prev != current:
        prev = current
        current = _CJK_SPACE_RE.sub(r"\1\2", current)

    current = _CJK_HIGHLIGHT_SPACE_RE.sub(r"\1\2", current)
    current = _HIGHLIGHT_CJK_SPACE_RE.sub(r"\1\2", current)

    # 高亮标记 → markdown bold
    current = current.replace("<<", "**").replace(">>", "**")

    return current
