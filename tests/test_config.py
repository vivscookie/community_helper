from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from community_helper.config import Settings, matches_source_channel


class ConfigTests(unittest.TestCase):
    def test_emoji_and_accent_prefixed_source_names_match(self) -> None:
        self.assertTrue(matches_source_channel("💬-question-desk", ("question-desk",)))
        self.assertTrue(matches_source_channel("❓-balcão-de-perguntas", ("balcao-de-perguntas",)))
        self.assertFalse(matches_source_channel("general", ("question-desk",)))
        self.assertFalse(matches_source_channel("notquestion-desk", ("question-desk",)))

    def test_token_is_optional_for_offline_tools(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            settings = Settings.from_env(require_token=False)
        self.assertIsNone(settings.token)
        self.assertEqual(settings.approval_threshold, 3)
        self.assertEqual(settings.validation_ttl_hours, 24)

    def test_invalid_positive_integer_is_rejected(self) -> None:
        with (
            patch.dict(os.environ, {"MIN_APPROVALS": "0"}, clear=True),
            self.assertRaisesRegex(ValueError, "greater than zero"),
        ):
            Settings.from_env(require_token=False)


if __name__ == "__main__":
    unittest.main()
