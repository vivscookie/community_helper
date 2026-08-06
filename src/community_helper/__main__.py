from __future__ import annotations

import logging

from dotenv import load_dotenv

from .config import Settings
from .discord_bot import build_bot


def main() -> None:
    load_dotenv()
    settings = Settings.from_env()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    bot = build_bot(settings)
    assert settings.token is not None
    bot.run(settings.token, log_handler=None)


if __name__ == "__main__":
    main()
