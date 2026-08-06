from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from community_helper.config import Settings
from community_helper.database import Database
from community_helper.discord_bot import CommunityHelperBot


class DiscordRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_bot_registers_expected_english_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {}, clear=True):
                settings = Settings.from_env(require_token=False)
            bot = CommunityHelperBot(settings, Database(Path(directory) / "library.db"))
            try:
                names = {command.name for command in bot.commands}
                self.assertTrue({"answer", "categories", "helper", "library", "ranking"} <= names)
                helper = bot.get_command("helper")
                self.assertIsNotNone(helper)
                self.assertEqual(
                    {command.name for command in helper.commands},
                    {"role", "source", "status", "timezone", "validation"},
                )
            finally:
                await bot.close()


if __name__ == "__main__":
    unittest.main()
