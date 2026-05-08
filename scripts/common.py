"""公共模块：URL 解析、数据路径推导、通用参数。"""

import argparse
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)
MAX_WORKERS = 5
MAX_RETRIES = 3

# Windchill 帮助中心 URL 格式:
# https://support.ptc.com/help/windchill/<version>/<lang>/
_URL_PATTERN = re.compile(
    r"https?://support\.ptc\.com/help/windchill/([^/]+)/([^/]+)/?$"
)


def parse_base_url(url: str) -> tuple[str, str, str]:
    """从 base_url 解析出 (normalized_url, version, lang)。

    >>> parse_base_url("https://support.ptc.com/help/windchill/r12.1.2.0/zh_CN")
    ('https://support.ptc.com/help/windchill/r12.1.2.0/zh_CN/', 'r12.1.2.0', 'zh_CN')
    """
    url = url.rstrip("/") + "/"
    m = _URL_PATTERN.match(url)
    if not m:
        raise ValueError(
            f"无法解析 URL: {url}\n"
            f"期望格式: https://support.ptc.com/help/windchill/<version>/<lang>/"
        )
    return url, m.group(1), m.group(2)


def data_dir(version: str, lang: str) -> Path:
    """返回 data/<version>/<lang>/ 绝对路径。"""
    return PROJECT_ROOT / "data" / version / lang


def add_base_url_arg(parser: argparse.ArgumentParser) -> None:
    """给 parser 添加 --base-url 参数。"""
    parser.add_argument(
        "--base-url",
        required=True,
        help="Windchill 帮助中心根 URL，例如 https://support.ptc.com/help/windchill/r12.1.2.0/zh_CN/",
    )
