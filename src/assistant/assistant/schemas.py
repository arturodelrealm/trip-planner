from enum import StrEnum
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TURNS = 20
MAX_TURN_LENGTH = 4000


class ChatRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: ChatRole
    content: str = Field(min_length=1, max_length=MAX_TURN_LENGTH)


class MessageRequest(BaseModel):
    """The conversation so far, kept by the client: the service stores nothing. Prices in
    earlier answers may be stale, so each turn checks them again through tools."""

    model_config = ConfigDict(extra="forbid")

    messages: list[ChatTurn] = Field(min_length=1, max_length=MAX_TURNS)

    @model_validator(mode="after")
    def _ends_with_the_user(self) -> Self:
        if self.messages[-1].role != ChatRole.USER:
            raise ValueError("The last message must be the user's.")
        return self


class EventKind(StrEnum):
    TOOL = "tool"
    ANSWER = "answer"
    ERROR = "error"


class NoticeCode(StrEnum):
    TOOL_FAILED = "TOOL_FAILED"
    SEARCH_INCOMPLETE = "SEARCH_INCOMPLETE"
    TOOL_LIMIT_REACHED = "TOOL_LIMIT_REACHED"
    UNGROUNDED_FACTS = "UNGROUNDED_FACTS"


class ErrorCode(StrEnum):
    VALIDATION_ERROR = "VALIDATION_ERROR"
    NOT_AUTHENTICATED = "NOT_AUTHENTICATED"
    NOT_FOUND = "NOT_FOUND"
    ASSISTANT_NOT_CONFIGURED = "ASSISTANT_NOT_CONFIGURED"
    TOOLS_UNAVAILABLE = "TOOLS_UNAVAILABLE"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    LLM_RATE_LIMITED = "LLM_RATE_LIMITED"
    LLM_INVALID_RESPONSE = "LLM_INVALID_RESPONSE"
    TIMEOUT = "TIMEOUT"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class Notice(BaseModel):
    """Something the answer could not check, reported by the service itself so the user
    learns about it even if the model leaves it out."""

    code: NoticeCode
    message: str


class SourceOffer(BaseModel):
    """An offer the answer cites, as the search returned it this turn: an estimate whose
    `price` is the total for the whole party, valid until `valid_until`."""

    id: str
    title: str
    category: str
    destination: str
    starts_at: str
    ends_at: str
    price: str
    currency: str
    valid_until: str


class ToolEvent(BaseModel):
    tool: str


class AnswerEvent(BaseModel):
    text: str
    sources: list[SourceOffer]
    notices: list[Notice]


class ErrorEvent(BaseModel):
    code: ErrorCode
    message: str


class ErrorResponse(BaseModel):
    code: ErrorCode
    message: str
    request_id: str
    details: dict[str, Any] | None = None
