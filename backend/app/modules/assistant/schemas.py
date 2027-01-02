# The HTTP shapes of the assistant module (stories 10.1 and 10.2).
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, field_validator
from pydantic_core import PydanticCustomError

MAX_QUESTION = 500

Language = Literal["en", "hi"]


class AskIn(BaseModel):
    question: str

    @field_validator("question")
    @classmethod
    def clean_question(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise PydanticCustomError("question_empty", "Write a question first.")
        if len(value) > MAX_QUESTION:
            raise PydanticCustomError("question_too_long", "A question can be at most 500 characters.")
        return value


class AnswerLine(BaseModel):
    """One line under a number: a status, a Service, or a Technician."""

    label: str  # "AC service"
    text: str  # "2 · ₹2,998"


class AnswerPart(BaseModel):
    """The numbers of one period. A comparison has two parts."""

    period: str  # "Last week (23 Nov 2026 – 29 Nov 2026)"
    text: str
    lines: list[AnswerLine]


class AnswerOut(BaseModel):
    """The whole answer. Code wrote every number, and every word except `words` (FR-36)."""

    answered: bool  # False: we cannot answer this question; the page shows example questions
    language: Language
    text: str  # the main sentence. One period: the same as its part. Two: the difference
    words: str | None = None  # the AI's checked sentences (story 10.2). None: the page shows only `text`
    counted: str | None  # what the code counted: "Finished jobs · AC service · by Technician"
    parts: list[AnswerPart]
    note: str | None  # a warning about the numbers, e.g. that the final amount can differ


class SavedLineOut(BaseModel):
    """One line in the list of Saved Answers. Code wrote both texts."""

    saved_answer_id: uuid.UUID
    asked_at: datetime
    language: Language
    about: str  # "Finished jobs · Last week (23 Nov 2026 – 29 Nov 2026)"
    result: str  # the main sentence: "Finished jobs: 3. Value of finished jobs: ₹4,497."


class SavedAnswersOut(BaseModel):
    answers: list[SavedLineOut]  # the newest first, at most 100
    timezone: str  # how to read the times, e.g. "Asia/Kolkata" (AR-5)


class SavedAnswerOut(BaseModel):
    """One Saved Answer, with the numbers of the moment it was asked."""

    saved_answer_id: uuid.UUID
    asked_at: datetime
    question: str  # phone numbers hidden
    answer: AnswerOut
    timezone: str
