from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

from community_helper.database import Database
from community_helper.models import ValidationStatus, VoteChoice

NOW = datetime(2026, 8, 6, 12, 0, tzinfo=UTC)


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "library.db"
        self.database = Database(self.database_path)
        self.database.initialize()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def create_validation(
        self,
        *,
        guild_id: int = 1,
        question_id: int = 10,
        answer_id: int = 20,
        validation_id: int = 30,
    ) -> None:
        question = self.database.register_question(
            message_id=question_id,
            guild_id=guild_id,
            channel_id=100 + guild_id,
            author_id=200,
            content="How does this work?",
            now=NOW,
            ttl_hours=24,
        )
        self.database.create_validation(
            validation_message_id=validation_id,
            guild_id=guild_id,
            question=question,
            answer_message_id=answer_id,
            answer_author_id=300 + guild_id,
            answer_author_tag="helper",
            answer="Like this.",
            now=NOW,
            ttl_hours=168,
        )

    def vote(
        self,
        user_id: int,
        choice: VoteChoice = VoteChoice.APPROVE,
        *,
        validation_id: int = 30,
        now: datetime = NOW,
    ):
        return self.database.cast_vote(
            validation_message_id=validation_id,
            user_id=user_id,
            choice=choice,
            threshold=3,
            now=now,
            confirmation_seconds=120,
            category_ttl_hours=24,
        )

    def test_three_approvals_save_once_and_survive_restart(self) -> None:
        self.create_validation()
        self.vote(1)
        self.vote(2)
        transition = self.vote(3)
        self.assertTrue(transition.status_changed)
        self.assertEqual(transition.validation.status, ValidationStatus.AWAITING_CATEGORY)

        saved = self.database.finalize_approved(
            validation_message_id=30,
            category="Technical",
            tags="python, discord",
            now=NOW + timedelta(minutes=5),
        )
        repeated = self.database.finalize_approved(
            validation_message_id=30,
            category="Other",
            tags="duplicate",
            now=NOW + timedelta(minutes=6),
        )
        self.assertEqual(saved.reason, "answer_saved")
        self.assertEqual(repeated.reason, "already_finalized")
        self.assertEqual(len(self.database.list_answers(guild_id=1)), 1)

        reopened = Database(self.database_path)
        reopened.initialize()
        snapshot = reopened.get_validation(30)
        self.assertIsNotNone(snapshot)
        self.assertEqual(snapshot.status, ValidationStatus.APPROVED)
        by_answer = reopened.get_validation_for_answer(1, 20)
        self.assertEqual(by_answer.validation_message_id, 30)
        ranking = reopened.get_ranking(1, NOW, NOW + timedelta(days=7))
        self.assertEqual([(entry.approved_count, entry.score) for entry in ranking], [(1, 2)])

    def test_pending_rejection_blocks_threshold_until_cancelled(self) -> None:
        self.create_validation()
        self.vote(1)
        self.vote(2)
        self.vote(9, VoteChoice.REJECT)
        blocked = self.vote(3)
        self.assertEqual(blocked.validation.status, ValidationStatus.PENDING)
        self.assertEqual(blocked.validation.pending_rejection_count, 1)

        cancelled = self.database.cancel_rejection(
            validation_message_id=30,
            user_id=9,
            threshold=3,
            now=NOW + timedelta(seconds=30),
            category_ttl_hours=24,
        )
        self.assertTrue(cancelled.status_changed)
        self.assertEqual(cancelled.validation.status, ValidationStatus.AWAITING_CATEGORY)

    def test_one_confirmed_rejection_vetoes_answer(self) -> None:
        self.create_validation()
        self.vote(9, VoteChoice.REJECT)
        result = self.database.confirm_rejection(
            validation_message_id=30,
            user_id=9,
            now=NOW + timedelta(seconds=10),
            threshold=3,
            category_ttl_hours=24,
        )
        self.assertEqual(result.validation.status, ValidationStatus.REJECTED)
        ranking = self.database.get_ranking(1, NOW, NOW + timedelta(days=7))
        self.assertEqual(ranking[0].score, -1)

    def test_expired_rejection_is_removed_and_approvals_advance(self) -> None:
        self.create_validation()
        self.vote(1)
        self.vote(2)
        self.vote(9, VoteChoice.REJECT)
        self.vote(3)
        result = self.database.confirm_rejection(
            validation_message_id=30,
            user_id=9,
            now=NOW + timedelta(seconds=121),
            threshold=3,
            category_ttl_hours=24,
        )
        self.assertEqual(result.reason, "confirmation_expired")
        self.assertTrue(result.status_changed)
        self.assertEqual(result.validation.status, ValidationStatus.AWAITING_CATEGORY)

    def test_guild_data_is_isolated(self) -> None:
        self.create_validation(guild_id=1, question_id=10, answer_id=20, validation_id=30)
        self.create_validation(guild_id=2, question_id=11, answer_id=21, validation_id=31)
        for user in (1, 2, 3):
            self.vote(user, validation_id=30)
        self.database.finalize_approved(
            validation_message_id=30, category="Guild One Only", tags="", now=NOW
        )
        self.assertEqual(len(self.database.list_answers(guild_id=1)), 1)
        self.assertEqual(len(self.database.list_answers(guild_id=2)), 0)
        self.assertEqual(len(self.database.get_ranking(2, NOW, NOW + timedelta(days=7))), 0)
        self.assertNotIn("Guild One Only", self.database.list_categories(2))

    def test_concurrent_final_votes_produce_one_transition(self) -> None:
        self.create_validation()
        self.vote(1)
        self.vote(2)
        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(self.vote, (3, 4, 5, 6)))
        self.assertEqual(sum(result.status_changed for result in results), 1)
        snapshot = self.database.get_validation(30)
        self.assertEqual(snapshot.status, ValidationStatus.AWAITING_CATEGORY)

    def test_cleanup_expires_pending_and_defaults_category(self) -> None:
        self.create_validation(validation_id=30)
        self.create_validation(question_id=11, answer_id=21, validation_id=31)
        for user in (1, 2, 3):
            self.vote(user, validation_id=31)
        changed = self.database.cleanup(
            now=NOW + timedelta(days=8), threshold=3, category_ttl_hours=24
        )
        statuses = {item.validation_message_id: item.status for item in changed}
        self.assertEqual(statuses[30], ValidationStatus.EXPIRED)
        self.assertEqual(statuses[31], ValidationStatus.APPROVED)
        self.assertEqual(self.database.list_answers(guild_id=1)[0].category, "General")


if __name__ == "__main__":
    unittest.main()
