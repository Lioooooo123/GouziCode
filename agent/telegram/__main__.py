"""Entry point: python -m agent.telegram"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from dotenv import load_dotenv


def main() -> None:
    load_dotenv(override=True)

    parser = argparse.ArgumentParser(description="Gouzi Telegram Bot")
    parser.add_argument(
        "--server-url",
        default=os.getenv("GOUZI_SERVER_URL", "ws://127.0.0.1:9741"),
        help="WebSocket URL of the Gouzi server (default: ws://127.0.0.1:9741)",
    )
    args, _ = parser.parse_known_args()

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    if not token:
        print("Error: TELEGRAM_BOT_TOKEN not set in environment or .env")
        sys.exit(1)

    allowed_str = os.getenv("TELEGRAM_ALLOWED_USER_ID")
    allowed_id = int(allowed_str) if allowed_str else None

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    from agent.telegram.bot import GouziBotService

    bot = GouziBotService(
        token=token,
        server_url=args.server_url,
        allowed_user_id=allowed_id,
    )
    bot.run()


if __name__ == "__main__":
    main()
