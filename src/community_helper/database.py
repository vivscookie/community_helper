from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .models import (
    Answer,
    GuildConfig,
    LibraryStats,
    Question,
    RankingEntry,
    TransitionResult,
    ValidationSnapshot,
    ValidationStatus,
    VoteChoice,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_config (
    guild_id TEXT PRIMARY KEY,
    validation_channel_id TEXT,
    manager_role_id TEXT,
    timezone TEXT NOT NULL DEFAULT 'UTC',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_channels (
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (guild_id, channel_id),
    FOREIGN KEY (guild_id) REFERENCES guild_config(guild_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS questions (
    message_id TEXT PRIMARY KEY,
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    author_id TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_questions_expiry ON questions(expires_at);
CREATE INDEX IF NOT EXISTS idx_questions_guild ON questions(guild_id);

CREATE TABLE IF NOT EXISTS validations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    validation_message_id TEXT NOT NULL UNIQUE,
    guild_id TEXT NOT NULL,
    original_question_id TEXT NOT NULL,
    original_channel_id TEXT NOT NULL,
    original_question TEXT NOT NULL,
    answer_message_id TEXT NOT NULL,
    answer_author_id TEXT NOT NULL,
    answer_author_tag TEXT NOT NULL,
    answer TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'awaiting_category', 'approved', 'rejected', 'expired')),
    category_prompt_message_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    validation_expires_at TEXT NOT NULL,
    category_expires_at TEXT,
    finalized_at TEXT,
    UNIQUE(guild_id, answer_message_id)
);

CREATE INDEX IF NOT EXISTS idx_validations_status ON validations(status);
CREATE INDEX IF NOT EXISTS idx_validations_guild ON validations(guild_id);

CREATE TABLE IF NOT EXISTS votes (
    validation_id INTEGER NOT NULL,
    user_id TEXT NOT NULL,
    choice TEXT NOT NULL CHECK(choice IN ('approve', 'reject')),
    confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed IN (0, 1)),
    confirm_expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(validation_id, user_id),
    FOREIGN KEY(validation_id) REFERENCES validations(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_votes_confirmation
    ON votes(choice, confirmed, confirm_expires_at);

CREATE TABLE IF NOT EXISTS categories (
    guild_id TEXT NOT NULL,
    name TEXT NOT NULL COLLATE NOCASE,
    created_at TEXT NOT NULL,
    PRIMARY KEY(guild_id, name)
);

CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    tags TEXT NOT NULL DEFAULT '',
    author_id TEXT NOT NULL,
    author_tag TEXT NOT NULL,
    guild_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    approvals INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(guild_id, message_id)
);

CREATE INDEX IF NOT EXISTS idx_answers_guild_created
    ON answers(guild_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_answers_category
    ON answers(guild_id, category);

CREATE TABLE IF NOT EXISTS ranking_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    answer_message_id TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK(outcome IN ('approved', 'rejected')),
    points INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(guild_id, answer_message_id)
);

CREATE INDEX IF NOT EXISTS idx_ranking_period
    ON ranking_events(guild_id, created_at);
"""

DEFAULT_CATEGORIES = ("General", "Technical", "Rules", "Events", "FAQ")


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_db_time(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="seconds")


def from_db_time(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value).astimezone(UTC)


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(SCHEMA)
            connection.execute("PRAGMA user_version = 1")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(
            self.path,
            timeout=30,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        try:
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
                connection.execute("COMMIT")
            except Exception:
                connection.execute("ROLLBACK")
                raise

    @staticmethod
    def _ensure_guild(
        connection: sqlite3.Connection,
        guild_id: int,
        timezone: str,
        now: datetime,
    ) -> None:
        stamp = to_db_time(now)
        connection.execute(
            """
            INSERT OR IGNORE INTO guild_config(
                guild_id, timezone, created_at, updated_at
            ) VALUES (?, ?, ?, ?)
            """,
            (str(guild_id), timezone, stamp, stamp),
        )
        connection.executemany(
            """
            INSERT OR IGNORE INTO categories(guild_id, name, created_at)
            VALUES (?, ?, ?)
            """,
            ((str(guild_id), category, stamp) for category in DEFAULT_CATEGORIES),
        )

    def get_guild_config(self, guild_id: int, default_timezone: str) -> GuildConfig:
        now = utc_now()
        with self._write() as connection:
            self._ensure_guild(connection, guild_id, default_timezone, now)
            row = connection.execute(
                "SELECT * FROM guild_config WHERE guild_id = ?", (str(guild_id),)
            ).fetchone()
            sources = connection.execute(
                "SELECT channel_id FROM source_channels WHERE guild_id = ? ORDER BY channel_id",
                (str(guild_id),),
            ).fetchall()
        assert row is not None
        return GuildConfig(
            guild_id=guild_id,
            validation_channel_id=(
                int(row["validation_channel_id"]) if row["validation_channel_id"] else None
            ),
            manager_role_id=int(row["manager_role_id"]) if row["manager_role_id"] else None,
            source_channel_ids=tuple(int(item["channel_id"]) for item in sources),
            timezone=row["timezone"],
        )

    def set_guild_options(
        self,
        guild_id: int,
        *,
        default_timezone: str,
        validation_channel_id: int | None = None,
        manager_role_id: int | None = None,
        timezone: str | None = None,
    ) -> GuildConfig:
        now = utc_now()
        with self._write() as connection:
            self._ensure_guild(connection, guild_id, default_timezone, now)
            assignments: list[str] = ["updated_at = ?"]
            values: list[str | None] = [to_db_time(now)]
            if validation_channel_id is not None:
                assignments.append("validation_channel_id = ?")
                values.append(str(validation_channel_id))
            if manager_role_id is not None:
                assignments.append("manager_role_id = ?")
                values.append(str(manager_role_id))
            if timezone is not None:
                assignments.append("timezone = ?")
                values.append(timezone)
            values.append(str(guild_id))
            connection.execute(
                f"UPDATE guild_config SET {', '.join(assignments)} WHERE guild_id = ?",
                values,
            )
        return self.get_guild_config(guild_id, default_timezone)

    def add_source_channel(
        self, guild_id: int, channel_id: int, default_timezone: str
    ) -> GuildConfig:
        now = utc_now()
        with self._write() as connection:
            self._ensure_guild(connection, guild_id, default_timezone, now)
            connection.execute(
                """
                INSERT OR IGNORE INTO source_channels(
                    guild_id, channel_id, created_at
                ) VALUES (?, ?, ?)
                """,
                (str(guild_id), str(channel_id), to_db_time(now)),
            )
        return self.get_guild_config(guild_id, default_timezone)

    def remove_source_channel(
        self, guild_id: int, channel_id: int, default_timezone: str
    ) -> GuildConfig:
        with self._write() as connection:
            connection.execute(
                "DELETE FROM source_channels WHERE guild_id = ? AND channel_id = ?",
                (str(guild_id), str(channel_id)),
            )
        return self.get_guild_config(guild_id, default_timezone)

    def register_question(
        self,
        *,
        message_id: int,
        guild_id: int,
        channel_id: int,
        author_id: int,
        content: str,
        now: datetime,
        ttl_hours: int,
    ) -> Question:
        expires_at = now + timedelta(hours=ttl_hours)
        with self._write() as connection:
            connection.execute(
                """
                INSERT INTO questions(
                    message_id, guild_id, channel_id, author_id, content,
                    created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO UPDATE SET
                    content = excluded.content,
                    expires_at = excluded.expires_at
                """,
                (
                    str(message_id),
                    str(guild_id),
                    str(channel_id),
                    str(author_id),
                    content,
                    to_db_time(now),
                    to_db_time(expires_at),
                ),
            )
        return Question(
            message_id=message_id,
            guild_id=guild_id,
            channel_id=channel_id,
            author_id=author_id,
            content=content,
            created_at=now,
            expires_at=expires_at,
        )

    def get_question(self, message_id: int, guild_id: int, *, now: datetime) -> Question | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM questions
                WHERE message_id = ? AND guild_id = ? AND expires_at > ?
                """,
                (str(message_id), str(guild_id), to_db_time(now)),
            ).fetchone()
        if row is None:
            return None
        return Question(
            message_id=int(row["message_id"]),
            guild_id=int(row["guild_id"]),
            channel_id=int(row["channel_id"]),
            author_id=int(row["author_id"]),
            content=row["content"],
            created_at=from_db_time(row["created_at"]),  # type: ignore[arg-type]
            expires_at=from_db_time(row["expires_at"]),  # type: ignore[arg-type]
        )

    def create_validation(
        self,
        *,
        validation_message_id: int,
        guild_id: int,
        question: Question,
        answer_message_id: int,
        answer_author_id: int,
        answer_author_tag: str,
        answer: str,
        now: datetime,
        ttl_hours: int,
    ) -> ValidationSnapshot:
        with self._write() as connection:
            connection.execute(
                """
                INSERT OR IGNORE INTO validations(
                    validation_message_id, guild_id, original_question_id,
                    original_channel_id, original_question, answer_message_id,
                    answer_author_id, answer_author_tag, answer, status,
                    created_at, updated_at, validation_expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    str(validation_message_id),
                    str(guild_id),
                    str(question.message_id),
                    str(question.channel_id),
                    question.content,
                    str(answer_message_id),
                    str(answer_author_id),
                    answer_author_tag,
                    answer,
                    to_db_time(now),
                    to_db_time(now),
                    to_db_time(now + timedelta(hours=ttl_hours)),
                ),
            )
            row = connection.execute(
                """
                SELECT id FROM validations
                WHERE validation_message_id = ?
                   OR (guild_id = ? AND answer_message_id = ?)
                ORDER BY id LIMIT 1
                """,
                (str(validation_message_id), str(guild_id), str(answer_message_id)),
            ).fetchone()
            assert row is not None
            return self._snapshot(connection, int(row["id"]))

    def get_validation(self, validation_message_id: int) -> ValidationSnapshot | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM validations WHERE validation_message_id = ?",
                (str(validation_message_id),),
            ).fetchone()
            return self._snapshot(connection, int(row["id"])) if row else None

    def get_validation_for_answer(
        self, guild_id: int, answer_message_id: int
    ) -> ValidationSnapshot | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id FROM validations
                WHERE guild_id = ? AND answer_message_id = ?
                """,
                (str(guild_id), str(answer_message_id)),
            ).fetchone()
            return self._snapshot(connection, int(row["id"])) if row else None

    @staticmethod
    def _snapshot(connection: sqlite3.Connection, validation_id: int) -> ValidationSnapshot:
        row = connection.execute(
            "SELECT * FROM validations WHERE id = ?", (validation_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"validation {validation_id} does not exist")
        votes = connection.execute(
            """
            SELECT user_id, choice, confirmed FROM votes
            WHERE validation_id = ? ORDER BY created_at
            """,
            (validation_id,),
        ).fetchall()
        approvers = tuple(
            int(vote["user_id"]) for vote in votes if vote["choice"] == VoteChoice.APPROVE.value
        )
        rejectors = tuple(
            int(vote["user_id"]) for vote in votes if vote["choice"] == VoteChoice.REJECT.value
        )
        pending_rejections = sum(
            1
            for vote in votes
            if vote["choice"] == VoteChoice.REJECT.value and not vote["confirmed"]
        )
        return ValidationSnapshot(
            id=int(row["id"]),
            validation_message_id=int(row["validation_message_id"]),
            guild_id=int(row["guild_id"]),
            original_question_id=int(row["original_question_id"]),
            original_channel_id=int(row["original_channel_id"]),
            original_question=row["original_question"],
            answer_message_id=int(row["answer_message_id"]),
            answer_author_id=int(row["answer_author_id"]),
            answer_author_tag=row["answer_author_tag"],
            answer=row["answer"],
            status=ValidationStatus(row["status"]),
            approval_count=len(approvers),
            rejection_count=len(rejectors),
            pending_rejection_count=pending_rejections,
            approver_ids=approvers,
            rejector_ids=rejectors,
            category_prompt_message_id=(
                int(row["category_prompt_message_id"])
                if row["category_prompt_message_id"]
                else None
            ),
            created_at=from_db_time(row["created_at"]),  # type: ignore[arg-type]
            updated_at=from_db_time(row["updated_at"]),  # type: ignore[arg-type]
            category_expires_at=from_db_time(row["category_expires_at"]),
            finalized_at=from_db_time(row["finalized_at"]),
        )

    def _maybe_advance(
        self,
        connection: sqlite3.Connection,
        validation_id: int,
        *,
        threshold: int,
        now: datetime,
        category_ttl_hours: int,
    ) -> bool:
        snapshot = self._snapshot(connection, validation_id)
        if snapshot.status is not ValidationStatus.PENDING:
            return False
        if snapshot.approval_count >= threshold and snapshot.pending_rejection_count == 0:
            cursor = connection.execute(
                """
                UPDATE validations
                SET status = 'awaiting_category', updated_at = ?, category_expires_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (
                    to_db_time(now),
                    to_db_time(now + timedelta(hours=category_ttl_hours)),
                    validation_id,
                ),
            )
            return cursor.rowcount == 1
        return False

    def cast_vote(
        self,
        *,
        validation_message_id: int,
        user_id: int,
        choice: VoteChoice,
        threshold: int,
        now: datetime,
        confirmation_seconds: int,
        category_ttl_hours: int,
    ) -> TransitionResult:
        with self._write() as connection:
            row = connection.execute(
                "SELECT id, status FROM validations WHERE validation_message_id = ?",
                (str(validation_message_id),),
            ).fetchone()
            if row is None:
                return TransitionResult(False, "validation_not_found", None)
            validation_id = int(row["id"])
            if row["status"] != ValidationStatus.PENDING.value:
                return TransitionResult(
                    False,
                    "validation_closed",
                    self._snapshot(connection, validation_id),
                )

            stamp = to_db_time(now)
            confirmed = 1 if choice is VoteChoice.APPROVE else 0
            confirmation_expiry = (
                None
                if choice is VoteChoice.APPROVE
                else to_db_time(now + timedelta(seconds=confirmation_seconds))
            )
            connection.execute(
                """
                INSERT INTO votes(
                    validation_id, user_id, choice, confirmed,
                    confirm_expires_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(validation_id, user_id) DO UPDATE SET
                    choice = excluded.choice,
                    confirmed = excluded.confirmed,
                    confirm_expires_at = excluded.confirm_expires_at,
                    updated_at = excluded.updated_at
                """,
                (
                    validation_id,
                    str(user_id),
                    choice.value,
                    confirmed,
                    confirmation_expiry,
                    stamp,
                    stamp,
                ),
            )
            connection.execute(
                "UPDATE validations SET updated_at = ? WHERE id = ?",
                (stamp, validation_id),
            )
            changed = self._maybe_advance(
                connection,
                validation_id,
                threshold=threshold,
                now=now,
                category_ttl_hours=category_ttl_hours,
            )
            return TransitionResult(
                True,
                "vote_recorded",
                self._snapshot(connection, validation_id),
                changed,
            )

    def remove_vote(
        self,
        *,
        validation_message_id: int,
        user_id: int,
        choice: VoteChoice,
        threshold: int,
        now: datetime,
        category_ttl_hours: int,
    ) -> TransitionResult:
        with self._write() as connection:
            row = connection.execute(
                "SELECT id, status FROM validations WHERE validation_message_id = ?",
                (str(validation_message_id),),
            ).fetchone()
            if row is None:
                return TransitionResult(False, "validation_not_found", None)
            validation_id = int(row["id"])
            if row["status"] != ValidationStatus.PENDING.value:
                return TransitionResult(
                    False,
                    "validation_closed",
                    self._snapshot(connection, validation_id),
                )
            cursor = connection.execute(
                "DELETE FROM votes WHERE validation_id = ? AND user_id = ? AND choice = ?",
                (validation_id, str(user_id), choice.value),
            )
            if cursor.rowcount == 0:
                return TransitionResult(
                    False, "vote_not_found", self._snapshot(connection, validation_id)
                )
            connection.execute(
                "UPDATE validations SET updated_at = ? WHERE id = ?",
                (to_db_time(now), validation_id),
            )
            changed = self._maybe_advance(
                connection,
                validation_id,
                threshold=threshold,
                now=now,
                category_ttl_hours=category_ttl_hours,
            )
            return TransitionResult(
                True,
                "vote_removed",
                self._snapshot(connection, validation_id),
                changed,
            )

    def confirm_rejection(
        self,
        *,
        validation_message_id: int,
        user_id: int,
        now: datetime,
        threshold: int,
        category_ttl_hours: int,
    ) -> TransitionResult:
        with self._write() as connection:
            row = connection.execute(
                """
                SELECT id, status, guild_id, answer_author_id, answer_message_id
                FROM validations WHERE validation_message_id = ?
                """,
                (str(validation_message_id),),
            ).fetchone()
            if row is None:
                return TransitionResult(False, "validation_not_found", None)
            validation_id = int(row["id"])
            if row["status"] != ValidationStatus.PENDING.value:
                return TransitionResult(
                    False,
                    "validation_closed",
                    self._snapshot(connection, validation_id),
                )
            vote = connection.execute(
                """
                SELECT * FROM votes
                WHERE validation_id = ? AND user_id = ?
                  AND choice = 'reject' AND confirmed = 0
                """,
                (validation_id, str(user_id)),
            ).fetchone()
            if vote is None:
                return TransitionResult(
                    False,
                    "rejection_not_pending",
                    self._snapshot(connection, validation_id),
                )
            if vote["confirm_expires_at"] <= to_db_time(now):
                connection.execute(
                    "DELETE FROM votes WHERE validation_id = ? AND user_id = ?",
                    (validation_id, str(user_id)),
                )
                changed = self._maybe_advance(
                    connection,
                    validation_id,
                    threshold=threshold,
                    now=now,
                    category_ttl_hours=category_ttl_hours,
                )
                return TransitionResult(
                    False,
                    "confirmation_expired",
                    self._snapshot(connection, validation_id),
                    changed,
                )

            stamp = to_db_time(now)
            connection.execute(
                """
                UPDATE votes SET confirmed = 1, updated_at = ?
                WHERE validation_id = ? AND user_id = ?
                """,
                (stamp, validation_id, str(user_id)),
            )
            connection.execute(
                """
                UPDATE validations
                SET status = 'rejected', updated_at = ?, finalized_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (stamp, stamp, validation_id),
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO ranking_events(
                    guild_id, user_id, answer_message_id, outcome, points, created_at
                ) VALUES (?, ?, ?, 'rejected', -1, ?)
                """,
                (
                    row["guild_id"],
                    row["answer_author_id"],
                    row["answer_message_id"],
                    stamp,
                ),
            )
            return TransitionResult(
                True,
                "rejection_confirmed",
                self._snapshot(connection, validation_id),
                True,
            )

    def cancel_rejection(
        self,
        *,
        validation_message_id: int,
        user_id: int,
        threshold: int,
        now: datetime,
        category_ttl_hours: int,
    ) -> TransitionResult:
        with self._write() as connection:
            row = connection.execute(
                "SELECT id, status FROM validations WHERE validation_message_id = ?",
                (str(validation_message_id),),
            ).fetchone()
            if row is None:
                return TransitionResult(False, "validation_not_found", None)
            validation_id = int(row["id"])
            if row["status"] != ValidationStatus.PENDING.value:
                return TransitionResult(
                    False,
                    "validation_closed",
                    self._snapshot(connection, validation_id),
                )
            cursor = connection.execute(
                """
                DELETE FROM votes
                WHERE validation_id = ? AND user_id = ?
                  AND choice = 'reject' AND confirmed = 0
                """,
                (validation_id, str(user_id)),
            )
            if cursor.rowcount == 0:
                return TransitionResult(
                    False,
                    "rejection_not_pending",
                    self._snapshot(connection, validation_id),
                )
            connection.execute(
                "UPDATE validations SET updated_at = ? WHERE id = ?",
                (to_db_time(now), validation_id),
            )
            changed = self._maybe_advance(
                connection,
                validation_id,
                threshold=threshold,
                now=now,
                category_ttl_hours=category_ttl_hours,
            )
            return TransitionResult(
                True,
                "rejection_cancelled",
                self._snapshot(connection, validation_id),
                changed,
            )

    def set_category_prompt_message(
        self, validation_message_id: int, prompt_message_id: int, *, now: datetime
    ) -> None:
        with self._write() as connection:
            connection.execute(
                """
                UPDATE validations
                SET category_prompt_message_id = ?, updated_at = ?
                WHERE validation_message_id = ? AND status = 'awaiting_category'
                """,
                (str(prompt_message_id), to_db_time(now), str(validation_message_id)),
            )

    def finalize_approved(
        self,
        *,
        validation_message_id: int,
        category: str,
        tags: str,
        now: datetime,
    ) -> TransitionResult:
        category = category.strip()[:100] or "General"
        tags = tags.strip()[:500]
        with self._write() as connection:
            row = connection.execute(
                "SELECT id FROM validations WHERE validation_message_id = ?",
                (str(validation_message_id),),
            ).fetchone()
            if row is None:
                return TransitionResult(False, "validation_not_found", None)
            validation_id = int(row["id"])
            snapshot = self._snapshot(connection, validation_id)
            if snapshot.status is ValidationStatus.APPROVED:
                return TransitionResult(True, "already_finalized", snapshot)
            if snapshot.status is not ValidationStatus.AWAITING_CATEGORY:
                return TransitionResult(False, "not_awaiting_category", snapshot)

            stamp = to_db_time(now)
            connection.execute(
                """
                INSERT OR IGNORE INTO categories(guild_id, name, created_at)
                VALUES (?, ?, ?)
                """,
                (str(snapshot.guild_id), category, stamp),
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO answers(
                    question, answer, category, tags, author_id, author_tag,
                    guild_id, channel_id, message_id, approvals, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot.original_question,
                    snapshot.answer,
                    category,
                    tags,
                    str(snapshot.answer_author_id),
                    snapshot.answer_author_tag,
                    str(snapshot.guild_id),
                    str(snapshot.original_channel_id),
                    str(snapshot.answer_message_id),
                    snapshot.approval_count,
                    stamp,
                ),
            )
            connection.execute(
                """
                INSERT OR IGNORE INTO ranking_events(
                    guild_id, user_id, answer_message_id, outcome, points, created_at
                ) VALUES (?, ?, ?, 'approved', 2, ?)
                """,
                (
                    str(snapshot.guild_id),
                    str(snapshot.answer_author_id),
                    str(snapshot.answer_message_id),
                    stamp,
                ),
            )
            connection.execute(
                """
                UPDATE validations
                SET status = 'approved', updated_at = ?, finalized_at = ?
                WHERE id = ? AND status = 'awaiting_category'
                """,
                (stamp, stamp, validation_id),
            )
            return TransitionResult(
                True,
                "answer_saved",
                self._snapshot(connection, validation_id),
                True,
            )

    def list_answers(
        self,
        *,
        guild_id: int,
        query: str | None = None,
        category: str | None = None,
        limit: int = 10,
    ) -> list[Answer]:
        sql = "SELECT * FROM answers WHERE guild_id = ?"
        parameters: list[object] = [str(guild_id)]
        if query:
            sql += " AND (question LIKE ? OR answer LIKE ? OR tags LIKE ?)"
            pattern = f"%{query}%"
            parameters.extend((pattern, pattern, pattern))
        if category:
            sql += " AND category = ? COLLATE NOCASE"
            parameters.append(category)
        sql += " ORDER BY created_at DESC LIMIT ?"
        parameters.append(max(1, min(limit, 25)))
        with self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._answer_from_row(row) for row in rows]

    def get_answer(self, guild_id: int, answer_id: int) -> Answer | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM answers WHERE guild_id = ? AND id = ?",
                (str(guild_id), answer_id),
            ).fetchone()
        return self._answer_from_row(row) if row else None

    @staticmethod
    def _answer_from_row(row: sqlite3.Row) -> Answer:
        return Answer(
            id=int(row["id"]),
            guild_id=int(row["guild_id"]),
            question=row["question"],
            answer=row["answer"],
            category=row["category"],
            tags=row["tags"],
            author_id=int(row["author_id"]),
            author_tag=row["author_tag"],
            approvals=int(row["approvals"]),
            created_at=from_db_time(row["created_at"]),  # type: ignore[arg-type]
        )

    def get_library_stats(self, guild_id: int) -> LibraryStats:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS answers,
                       COUNT(DISTINCT category) AS categories,
                       COUNT(DISTINCT author_id) AS authors
                FROM answers WHERE guild_id = ?
                """,
                (str(guild_id),),
            ).fetchone()
        assert row is not None
        return LibraryStats(
            answers=int(row["answers"]),
            categories=int(row["categories"]),
            authors=int(row["authors"]),
        )

    def list_categories(self, guild_id: int) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT name FROM categories WHERE guild_id = ?
                UNION
                SELECT category AS name FROM answers WHERE guild_id = ?
                ORDER BY name COLLATE NOCASE
                """,
                (str(guild_id), str(guild_id)),
            ).fetchall()
        return [row["name"] for row in rows]

    def get_ranking(
        self, guild_id: int, period_start: datetime, period_end: datetime
    ) -> list[RankingEntry]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT user_id,
                       SUM(CASE WHEN outcome = 'approved' THEN 1 ELSE 0 END) AS approved_count,
                       SUM(CASE WHEN outcome = 'rejected' THEN 1 ELSE 0 END) AS rejected_count,
                       COUNT(*) AS total_answers,
                       SUM(points) AS score
                FROM ranking_events
                WHERE guild_id = ? AND created_at >= ? AND created_at < ?
                GROUP BY user_id
                ORDER BY score DESC, approved_count DESC, user_id
                """,
                (
                    str(guild_id),
                    to_db_time(period_start),
                    to_db_time(period_end),
                ),
            ).fetchall()
        return [
            RankingEntry(
                user_id=int(row["user_id"]),
                approved_count=int(row["approved_count"]),
                rejected_count=int(row["rejected_count"]),
                total_answers=int(row["total_answers"]),
                score=int(row["score"]),
            )
            for row in rows
        ]

    def cleanup(
        self,
        *,
        now: datetime,
        threshold: int,
        category_ttl_hours: int,
    ) -> list[ValidationSnapshot]:
        changed_ids: set[int] = set()
        stamp = to_db_time(now)
        with self._write() as connection:
            connection.execute("DELETE FROM questions WHERE expires_at <= ?", (stamp,))

            expired_votes = connection.execute(
                """
                SELECT DISTINCT validation_id FROM votes
                WHERE choice = 'reject' AND confirmed = 0
                  AND confirm_expires_at <= ?
                """,
                (stamp,),
            ).fetchall()
            connection.execute(
                """
                DELETE FROM votes
                WHERE choice = 'reject' AND confirmed = 0
                  AND confirm_expires_at <= ?
                """,
                (stamp,),
            )
            for item in expired_votes:
                validation_id = int(item["validation_id"])
                changed_ids.add(validation_id)
                self._maybe_advance(
                    connection,
                    validation_id,
                    threshold=threshold,
                    now=now,
                    category_ttl_hours=category_ttl_hours,
                )

            expiring = connection.execute(
                """
                SELECT id FROM validations
                WHERE status = 'pending' AND validation_expires_at <= ?
                """,
                (stamp,),
            ).fetchall()
            for item in expiring:
                validation_id = int(item["id"])
                changed_ids.add(validation_id)
                connection.execute(
                    """
                    UPDATE validations
                    SET status = 'expired', updated_at = ?, finalized_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (stamp, stamp, validation_id),
                )

            category_timeouts = connection.execute(
                """
                SELECT validation_message_id FROM validations
                WHERE status = 'awaiting_category' AND category_expires_at <= ?
                """,
                (stamp,),
            ).fetchall()

        results: list[ValidationSnapshot] = []
        for item in category_timeouts:
            result = self.finalize_approved(
                validation_message_id=int(item["validation_message_id"]),
                category="General",
                tags="",
                now=now,
            )
            if result.validation:
                results.append(result.validation)

        with self._connect() as connection:
            results.extend(self._snapshot(connection, item) for item in changed_ids)
        return results
