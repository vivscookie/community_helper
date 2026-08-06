from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class ValidationStatus(StrEnum):
    PENDING = "pending"
    AWAITING_CATEGORY = "awaiting_category"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class VoteChoice(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


@dataclass(frozen=True, slots=True)
class Question:
    message_id: int
    guild_id: int
    channel_id: int
    author_id: int
    content: str
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class ValidationSnapshot:
    id: int
    validation_message_id: int
    guild_id: int
    original_question_id: int
    original_channel_id: int
    original_question: str
    answer_message_id: int
    answer_author_id: int
    answer_author_tag: str
    answer: str
    status: ValidationStatus
    approval_count: int
    rejection_count: int
    pending_rejection_count: int
    approver_ids: tuple[int, ...]
    rejector_ids: tuple[int, ...]
    category_prompt_message_id: int | None
    created_at: datetime
    updated_at: datetime
    category_expires_at: datetime | None
    finalized_at: datetime | None


@dataclass(frozen=True, slots=True)
class TransitionResult:
    accepted: bool
    reason: str
    validation: ValidationSnapshot | None
    status_changed: bool = False


@dataclass(frozen=True, slots=True)
class Answer:
    id: int
    guild_id: int
    question: str
    answer: str
    category: str
    tags: str
    author_id: int
    author_tag: str
    approvals: int
    created_at: datetime


@dataclass(frozen=True, slots=True)
class LibraryStats:
    answers: int
    categories: int
    authors: int


@dataclass(frozen=True, slots=True)
class RankingEntry:
    user_id: int
    approved_count: int
    rejected_count: int
    total_answers: int
    score: int


@dataclass(frozen=True, slots=True)
class GuildConfig:
    guild_id: int
    validation_channel_id: int | None
    manager_role_id: int | None
    source_channel_ids: tuple[int, ...]
    timezone: str
