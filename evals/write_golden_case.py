# The draft-and-review tool for the Golden Dataset (Story 7.1, FR-30). Run from the repo root:
#   uv run --project backend python -m evals.write_golden_case draft <card id>
#   (read evals/datasets/golden/<card id>.json, fix it by hand)
#   uv run --project backend python -m evals.write_golden_case review <case id>
# Exit codes: 0 = done, 2 = bad input (missing or broken file, a broken rule, AI failure, file exists).
#
# The AI goes through our AI port (AIModel.reply), so the provider is an env var. It does NOT go
# through agent/metered.py: this is a builder tool, not a Customer chat, so it must not spend a
# Business's daily cap or the production wallet, and eval traffic stays out of Langfuse.
import argparse
import json
from pathlib import Path
from string import Template

from pydantic import TypeAdapter, ValidationError

from app.modules.agent.ai import AIConfigError, AIFailed, AIModel, Turn, get_ai
from evals.engine.businesses import EVAL_BUSINESSES
from evals.engine.golden_cases import (
    EVALS_DIR,
    GOLDEN_DIR,
    BadCase,
    CaseId,
    GoldenCase,
    ScenarioCard,
    load_case,
    save_case,
)

DRAFT_PROMPT = EVALS_DIR / "prompts" / "draft.v1.md"
CARDS_FILE = EVALS_DIR / "datasets" / "scenario_cards.json"
DRAFT_TIMEOUT_SECONDS = 60.0  # one long answer (a whole chat), not a quick chat reply
LANGUAGES = {
    "en": "English",
    "hi": "Hindi",
    "hinglish": "Hinglish",
    "other": "a language the business does not support (for example Tamil)",
}


def load_cards(path: Path) -> dict[str, ScenarioCard]:
    """Card id -> card. File shape: {"cards": [...]}."""
    try:
        cards = [ScenarioCard.model_validate(card) for card in json.loads(path.read_text(encoding="utf-8"))["cards"]]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValidationError) as error:
        raise BadCase(f"{path.name}: {error}") from error
    by_id = {card.id: card for card in cards}
    if len(by_id) != len(cards):
        raise BadCase(f"{path.name}: two cards have the same id")
    return by_id


def draft_prompt(card: ScenarioCard) -> str:
    """The system prompt for one card: the draft.v1 template, filled with the seed facts.

    string.Template fills $name slots and leaves { } alone (the prompt shows a JSON shape)."""
    business = EVAL_BUSINESSES[card.business]
    services = "\n".join(
        f"- {s.name}: ₹{s.price_paise // 100}, {s.duration_minutes} minutes" for s in business.services
    )
    days = ", ".join(day.capitalize() for day in business.open_days)
    return Template(DRAFT_PROMPT.read_text(encoding="utf-8")).substitute(
        business_name=business.name,
        services=services,
        hours=f"{days}, {business.opens} to {business.closes}",
        scenario=card.scenario,
        behavior=card.behavior,
        language=LANGUAGES[card.language],
        service=card.service or "none",
        expected_result=card.expected_result,
    )


def _without_fences(text: str) -> str:
    """Models often wrap JSON in ```json ... ``` fences. Remove them."""
    lines = text.strip().splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines)


def draft_case(card: ScenarioCard, ai: AIModel) -> GoldenCase:
    """Ask the AI for a conversation, and build a draft case from it.

    The AI writes ONLY the conversation and the details. Code fills the rest from the card and
    the seed data, so the Price in a case always comes from the seed, never from the AI."""
    reply = ai.reply(
        draft_prompt(card),
        [Turn("customer", "Write the conversation now.")],
        DRAFT_TIMEOUT_SECONDS,
        may_call_tools=False,
    )
    try:
        answer = json.loads(_without_fences(reply.text))
    except json.JSONDecodeError:
        raise BadCase("draft: the AI did not answer with JSON") from None
    if not isinstance(answer, dict):
        raise BadCase("draft: the AI did not answer with a JSON object")
    seed = EVAL_BUSINESSES[card.business].service(card.service) if card.service else None
    try:
        return GoldenCase.model_validate(
            {
                "id": card.id,
                "status": "draft",
                "business": card.business,
                "scenario": card.scenario,
                "language": card.language,
                "conversation": answer.get("conversation"),
                "expected_details": answer.get("expected_details") or {},
                "expected_service": card.service,
                "expected_price_paise": seed.price_paise if seed else None,
                "expected_result": card.expected_result,
            }
        )
    except ValidationError as error:
        raise BadCase(f"draft: the AI's answer breaks a rule: {error}") from error


def review(case_id: str, folder: Path) -> GoldenCase:
    """Check every rule on the hand-fixed case, then mark it reviewed. A broken rule raises
    BadCase BEFORE anything is written, so the file stays as the builder left it."""
    # Check the id FIRST: it becomes a path, so "../x" must never reach the file system.
    try:
        TypeAdapter(CaseId).validate_python(case_id)
    except ValidationError:
        raise BadCase(f"{case_id!r} is not a case id (use only a-z, 0-9 and -)") from None
    case = load_case(folder / f"{case_id}.json")
    # model_validate, not model_copy: model_copy skips the rules, and some rules apply only to
    # reviewed cases (the chip taps, Story 7.2).
    try:
        reviewed = GoldenCase.model_validate({**case.model_dump(), "status": "reviewed"})
    except ValidationError as error:
        raise BadCase(f"{case_id}.json: {error}") from error
    save_case(reviewed, folder, overwrite=True)
    return reviewed


def _draft(args: argparse.Namespace, ai: AIModel | None) -> None:
    card = load_cards(args.cards).get(args.card_id)
    if card is None:
        raise BadCase(f"no card with id {args.card_id!r} in {args.cards.name}")
    # Check BEFORE the AI call: a second draft must not spend money, nor erase hand fixes.
    target = args.out_dir / f"{card.id}.json"
    if target.exists():
        raise FileExistsError(target)
    if ai is None:
        try:
            ai = get_ai()
        except ValidationError:
            # Settings need DATABASE_URL and REDIS_URL too. Never print the env values.
            raise AIConfigError(
                "AI settings are missing: set AI_PROVIDER, AI_MODEL, the provider key, DATABASE_URL and REDIS_URL"
            ) from None
    path = save_case(draft_case(card, ai), args.out_dir, overwrite=False)
    print(f"drafted {path} (status draft). Read it, fix it, then run: review {card.id}")


def main(argv: list[str] | None = None, ai: AIModel | None = None) -> int:
    """ai: the AI to draft with; None = the one the env vars choose (tests pass a stub)."""
    parser = argparse.ArgumentParser(description="Draft and review Golden Dataset cases.")
    commands = parser.add_subparsers(dest="command", required=True)
    draft = commands.add_parser("draft", help="turn a Scenario Card into a draft case with the AI")
    draft.add_argument("card_id")
    draft.add_argument("--cards", default=CARDS_FILE, type=Path)
    draft.add_argument("--out-dir", default=GOLDEN_DIR, type=Path)
    check = commands.add_parser("review", help="check a hand-fixed case and mark it reviewed")
    check.add_argument("case_id")
    check.add_argument("--dir", default=GOLDEN_DIR, type=Path)
    args = parser.parse_args(argv)

    try:
        if args.command == "draft":
            _draft(args, ai)
        else:
            review(args.case_id, args.dir)
            print(f"reviewed {args.case_id}")
    except BadCase as error:
        print(f"ERROR: {error}")
        return 2
    except FileExistsError as error:
        print(f"ERROR: {error} exists: delete it first to draft again")
        return 2
    except AIFailed as error:
        print(f"ERROR: the AI failed: {error}")
        return 2
    except AIConfigError as error:
        print(f"ERROR: {error}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
