from __future__ import annotations

import argparse
import sys


def _parse_args():
    parser = argparse.ArgumentParser(description="Gouzi — 你的情感陪伴 AI")
    parser.add_argument("--server", action="store_true", help="以 API 服务模式启动")
    parser.add_argument("--telegram", action="store_true", help="以 Telegram Bot 模式启动")
    parser.add_argument("--host", default="127.0.0.1", help="服务监听地址 (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=9741, help="服务监听端口 (default: 9741)")
    parser.add_argument("--workdir", default=".", help="数据存储目录")
    return parser.parse_args()


if __name__ == "__main__":
    args = _parse_args()

    if args.server:
        from agent.server.app import start_server
        start_server(workdir=args.workdir, host=args.host, port=args.port)
    elif args.telegram:
        from agent.telegram.__main__ import main as tg_main
        tg_main()
    else:
        from agent.cli import main
        main()
