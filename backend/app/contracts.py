from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

AnswerText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)
]


class QuestionDraft(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class Question(BaseModel):
    questionId: UUID
    text: str


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    questionId: UUID
    answerText: AnswerText


class SessionView(BaseModel):
    sessionId: UUID
    status: Literal["awaitingAnswer", "completed"]
    question: Question


class ErrorResponse(BaseModel):
    code: str
    message: str
    requestId: str
