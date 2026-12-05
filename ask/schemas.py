from datetime import datetime
from typing import Annotated
from typing import Literal

from ninja import Schema
from pydantic import Field


class AskIn(Schema):
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    conversation_id: int | None = None


class CitationOut(Schema):
    # Both are null once the chunk or document is gone
    chunk_id: int | None
    document_id: int | None
    document_title: str
    page: int | None
    # DOCX heading, empty for PDFs
    section: str
    text: str
    score: float


class AskOut(Schema):
    id: int
    question: str
    answer: str
    model: str
    citations: list[CitationOut]


class ConversationOut(Schema):
    id: int
    created_at: datetime
    answers: list[AskOut]


class ConversationHistoryOut(Schema):
    id: int
    created_at: datetime
    question: str | None

# The sidebar list. The answer comes from GET /api/ask/{id}
class AskHistoryOut(Schema):
    id: int
    question: str
    created_at: datetime


class ProviderOut(Schema):
    id: str
    label: str
    # False when the server has no key for it
    available: bool


class AskSettingsOut(Schema):
    answer_provider: str
    providers: list[ProviderOut]
    max_context_chunks: int | None
    answer_length: Literal["default", "concise", "detailed"]


class AskSettingsIn(Schema):
    answer_provider: str | None = None
    max_context_chunks: Annotated[int, Field(strict=True, ge=1, le=10)] | None = None
    answer_length: Literal["default", "concise", "detailed"] = "default"
