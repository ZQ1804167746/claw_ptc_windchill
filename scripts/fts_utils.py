"""FTS5 辅助工具：CJK 预处理 + 查询规范化。

策略：SQLite FTS5 默认的 unicode61 tokenizer 会把连续 CJK 当成一个 token，
无法搜 2-3 字中文词。解决办法是在每个 CJK 字符之间插入空格，让每个 CJK 字
成为独立 token。索引和查询使用同一套预处理。
"""

import re

_CJK_RANGE = r"\u4e00-\u9fff\u3400-\u4dbf\u3040-\u309f\u30a0-\u30ff\uac00-\ud7af"
_CJK_CHAR = re.compile(f"([{_CJK_RANGE}])")
_TOKEN_PATTERN = re.compile(f"([a-zA-Z0-9_\\.\\-]+|[{_CJK_RANGE}]+)")


def cjk_space(text: str) -> str:
    """在每个 CJK 字符后插入空格，供 unicode61 分词器切分。

    >>> cjk_space("配置 LDAP 认证")
    '配 置   LDAP   认 证'
    >>> cjk_space("wt.fc.PersistenceHelper")
    'wt.fc.PersistenceHelper'
    """
    if not text:
        return ""
    return _CJK_CHAR.sub(r"\1 ", text)


def tokenize_query(q: str) -> list[str]:
    """把自然语言查询拆分为 FTS5 token。

    - 英文 token（含 . _ -）作为一个单元
    - CJK 字符逐字拆分，每个字独立 token
    """
    if not q:
        return []
    blocks = _TOKEN_PATTERN.findall(q)
    if not blocks:
        return []
    tokens: list[str] = []
    for block in blocks:
        if _CJK_CHAR.search(block):
            for ch in block:
                if ch.strip():
                    tokens.append(ch)
        else:
            tokens.append(block)
    return [t for t in tokens if t]


def normalize_query(q: str) -> str:
    """自然语言查询 → FTS5 strict AND 语法。"""
    tokens = tokenize_query(q)
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"' for t in tokens)


def relaxed_query(q: str) -> str:
    """宽松查询：所有 token OR 连接，用于 AND 无结果时的 fallback。"""
    tokens = tokenize_query(q)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens)


def column_query(q: str, column: str) -> str:
    """把查询限定到特定 FTS 列（如 title）。

    >>> column_query("LDAP 配置", "title")
    'title:"LDAP" AND title:"配" AND title:"置"'
    """
    tokens = tokenize_query(q)
    if not tokens:
        return ""
    return " AND ".join(f'{column}:"{t}"' for t in tokens)
