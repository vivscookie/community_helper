from __future__ import annotations

import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from community_helper.config import Settings
from community_helper.database import Database
from community_helper.service import (
    CommunityHelperService,
    is_question_message,
    parse_library_query,
)


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        database = Database(Path(self.temp_dir.name) / "db.sqlite")
        database.initialize()
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env(require_token=False)
        self.database = database
        self.service = CommunityHelperService(database, settings)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_explicit_sources_override_name_fallback(self) -> None:
        self.assertTrue(self.service.is_source_channel(1, 10, "💬-question-desk"))
        self.database.add_source_channel(1, 99, "UTC")
        self.assertFalse(self.service.is_source_channel(1, 10, "💬-question-desk"))
        self.assertTrue(self.service.is_source_channel(1, 99, "anything"))

    def test_week_starts_monday_in_guild_timezone(self) -> None:
        self.database.set_guild_options(
            1, default_timezone="UTC", timezone="America/Argentina/Buenos_Aires"
        )
        start, end = self.service.week_bounds(1, now=datetime(2026, 8, 6, 12, tzinfo=UTC))
        self.assertEqual(start, datetime(2026, 8, 3, 3, tzinfo=UTC))
        self.assertEqual((end - start).days, 7)

    def test_question_detection_preserves_reply_workflow(self) -> None:
        self.assertTrue(is_question_message("How does this work?  "))
        self.assertTrue(is_question_message("Full-width question？"))
        self.assertFalse(is_question_message("This is an announcement."))

    def test_library_query_supports_category_filter(self) -> None:
        self.assertEqual(
            parse_library_query("database backups cat:Technical"),
            ("database backups", "Technical"),
        )
        self.assertEqual(parse_library_query("cat:Rules"), (None, "Rules"))


if __name__ == "__main__":
    unittest.main()
