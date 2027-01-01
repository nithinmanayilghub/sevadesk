# The AI's second job in the Owner Assistant (story 10.2, FR-36, FR-37): put the calculated result
# into 1 to 3 nice sentences.
#
#   Report -> facts (code writes them) -> AI -> check_words.py -> the sentences, or None
#
# The numbers are ready before this call. So no problem here is an error for the Owner: with None,
# the page shows the plain result.
#
# The AI gets the question with phone numbers hidden, and the facts. A Technician's email is personal
# data, so the AI gets a token in its place: [TECH_A]. Code puts the email back after the check.
import uuid
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Literal

from app.modules.agent.ai import AIModel, Turn
from app.modules.agent.metered import NoAIReply, metered_reply
from app.modules.agent.prompts import Prompt
from app.modules.assistant.check_words import allowed_in, problem_in
from app.modules.assistant.report import Report
from app.modules.assistant.schemas import AnswerOut, Language
from app.modules.assistant.wording import write_answer

# A changed prompt is a new file (AR-17), so each trace names the prompt that made it.
_VERSION = "words.v1"
WORDS_PROMPT = Prompt(
    version=_VERSION,
    template=(Path(__file__).parent / "prompts" / f"{_VERSION}.md").read_text(encoding="utf-8"),
)
_LANGUAGES: dict[Language, str] = {"en": "English", "hi": "Hindi, in Devanagari letters"}

# A long split costs money, and three sentences cannot name more. Lines are sorted, the biggest first.
MAX_LINES = 20

# ok: checked text. refused: the AI wrote something we may not show. no_ai: no answer from the AI.
WordsOutcome = Literal["ok", "refused", "no_ai"]


def in_words(
    ai: AIModel,
    business_id: uuid.UUID,
    safe_question: str,
    report: Report,
    language: Language,
    deadline: float,
) -> tuple[str | None, WordsOutcome]:
    """The result in the AI's sentences, checked. None = show the plain result. Never raises NoAIReply.

    safe_question: the question AFTER hide_phones. deadline: a time.monotonic() value."""
    safe_report, emails = _for_the_ai(report)
    answer = write_answer(safe_report, language)
    # Facts last: a Service name with "{language}" in it is then not filled in.
    system = WORDS_PROMPT.render(language=_LANGUAGES[language], facts=_facts(answer, report))
    turns = [Turn("customer", safe_question)]  # "customer" is the port's name for the person who asks
    try:
        reply = metered_reply(ai, business_id, WORDS_PROMPT.version, system, turns, deadline)
    except NoAIReply:
        return None, "no_ai"
    text = reply.text.strip()
    # The labels as the AI saw them: Service names, tokens, and "No Technician" (its "No" is not a 0).
    names = [line.label for part in answer.parts for line in part.lines]
    if report.service_name is not None:
        names.append(report.service_name)
    if reply.tool_call is not None or _has_broken_token(text, names):
        return None, "refused"
    if problem_in(text, allowed_in(safe_report, names), language) is not None:
        return None, "refused"
    for token, email in emails.items():
        text = text.replace(token, email)
    return text, "ok"


def _for_the_ai(report: Report) -> tuple[Report, dict[str, str]]:
    """The report the AI may see: at most MAX_LINES lines, and a token for each Technician's email.
    Also token -> email. The same Technician has the same token in both periods."""
    results = [replace(result, lines=result.lines[:MAX_LINES]) for result in report.results]
    if report.request.split_by != "technician":
        return replace(report, results=tuple(results)), {}
    emails = dict.fromkeys(line.label for result in results for line in result.lines if line.label is not None)
    tokens = {email: f"[TECH_{_letters(number)}]" for number, email in enumerate(emails)}
    results = [
        replace(
            result,
            lines=tuple(replace(line, label=tokens[line.label] if line.label else None) for line in result.lines),
        )
        for result in results
    ]
    return replace(report, results=tuple(results)), {token: email for email, token in tokens.items()}


def _letters(number: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA. No digits: a digit in a token would look like a number."""
    letter = chr(ord("A") + number % 26)
    return letter if number < 26 else _letters(number // 26 - 1) + letter


def _facts(answer: AnswerOut, report: Report) -> str:
    """Everything the AI may say, one fact per line. The same words as on the page."""
    facts = [f"Counted: {answer.counted}"]
    for part, full in zip(answer.parts, report.results, strict=True):
        facts += ["", f"Period: {part.period}", part.text]
        facts += [f"- {line.label}: {line.text}" for line in part.lines]
        if len(full.lines) > MAX_LINES:
            facts.append(f"(These are only the {MAX_LINES} biggest. There are more.)")
    if all(answer.text != part.text for part in answer.parts):  # a comparison leads with its difference
        facts += ["", f"First period minus second period. {answer.text}"]
    return "\n".join(facts)


def _has_broken_token(text: str, names: Iterable[str]) -> bool:
    """A token we did not give, or half of one. The Owner must never see "[TECH_Z]"."""
    for name in names:
        text = text.replace(name, "")
    return any(mark in text.upper() for mark in ("[", "]", "TECH_"))
