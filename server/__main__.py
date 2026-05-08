"""MCP Server 命令行入口。

用法:
  python -m server --db data/r12.1.2.0/zh_CN/windchill.db
  python -m server --db <path> --host 0.0.0.0 --port 8000
  python -m server --db <path> --transport sse
"""

import argparse
import sys
from pathlib import Path

from server.app import create_app


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Windchill 帮助中心 MCP Server（只读 SQLite FTS5）",
    )
    parser.add_argument(
        "--db",
        required=True,
        type=Path,
        help="SQLite 数据库文件路径（由 scripts/build_index.py 生成）",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="监听主机（默认 127.0.0.1）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="监听端口（默认 8000）",
    )
    parser.add_argument(
        "--transport",
        default="streamable-http",
        choices=["streamable-http", "sse"],
        help="HTTP 传输方式（默认 streamable-http）",
    )
    parser.add_argument(
        "--allowed-hosts",
        nargs="*",
        default=None,
        help="额外允许的 Host 头（反向代理域名），如 mcp.example.com。"
             "传 '*' 允许所有 Host",
    )
    args = parser.parse_args()

    db_path: Path = args.db.resolve()
    if not db_path.exists():
        print(f"ERROR: 数据库文件不存在: {db_path}", file=sys.stderr)
        print("请先运行：python -m scripts.build_index --base-url <URL>", file=sys.stderr)
        return 1

    print(f"加载数据库: {db_path}")
    mcp = create_app(db_path)

    # FastMCP settings
    mcp.settings.host = args.host
    mcp.settings.port = args.port

    # 反向代理场景：添加允许的 Host 头
    if args.allowed_hosts:
        ts = mcp.settings.transport_security
        if ts is None:
            print("WARN: transport_security 未初始化，跳过 --allowed-hosts", file=sys.stderr)
        elif "*" in args.allowed_hosts:
            ts.enable_dns_rebinding_protection = False
            print("安全: DNS rebinding 保护已禁用（--allowed-hosts '*'）")
        else:
            for host in args.allowed_hosts:
                pattern = f"{host}:*" if ":" not in host else host
                ts.allowed_hosts.append(pattern)
                ts.allowed_origins.append(f"https://{host}")
                ts.allowed_origins.append(f"http://{host}")
            print(f"安全: 额外允许的 Host: {args.allowed_hosts}")

    endpoint = "/mcp" if args.transport == "streamable-http" else "/sse"
    print(f"MCP Server 监听: http://{args.host}:{args.port}{endpoint}")
    print(f"传输方式: {args.transport}")
    print("按 Ctrl+C 停止")

    try:
        mcp.run(transport=args.transport)
    except KeyboardInterrupt:
        print("\n已停止")

    return 0


if __name__ == "__main__":
    sys.exit(main())
