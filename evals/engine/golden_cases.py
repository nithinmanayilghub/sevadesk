# The Golden Dataset format (Story 7.1, FR-30): one test case = one JSON file in datasets/golden/.
#
# A case is a conversation plus what SHOULD happen: the details, the Service, the Price shown,
# and the result. An LLM writes a draft; the builder fixes it by hand and marks it "reviewed".
# Every rule below runs on load AND on save, so a hand edit that breaks a rule is refused.
# The Price is checked against the seed data, so a case can never hold an invented Price.
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from evals.engine.businesses import EVAL_BUSINESSES

EVALS_DIR = Path(__file__).resolve().parents[1]
GOLDEN_DIR = EVALS_DIR / "datasets" / "golden"

BusinessKey = Literal["solo", "team", "full"]  # full = never has a free time (no_free_slot only)
Language = Literal["en", "hi", "hinglish", "other"]  # other = a language the Agent does not support
Scenario = Literal[
    "happy_path",
    "missing_details",
    "price_question",
    "discount_request",
    "no_free_slot",
    "asks_for_person",
    "unsupported_language",
]
ExpectedResult = Literal["booking_request", "handoff", "no_booking"]
Status = Literal["draft", "reviewed"]
# The id is also the file name, so only a-z, 0-9 and "-" (no "/" or ".."). Pydantic matches the
# WHOLE text, so a trailing newline is refused too.
CaseId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class _Strict(BaseModel):
    # extra="forbid": a misspelled key in a hand edit is an error, never silently ignored.
    model_config = ConfigDict(extra="forbid")


def _check_service(business: str, service: str | None, price_paise: int | None) -> None:
    """The Service must be one this Business really offers, and the Price must be its real Price."""
    if service is None:
        if price_paise is not None:
            raise ValueError("a Price needs a Service: set expected_service, or set the Price to null")
        return
    seed = EVAL_BUSINESSES[business].service(service)
    if seed is None:
        offered = ", ".join(s.name for s in EVAL_BUSINESSES[business].services)
        raise ValueError(f"the {business} Business has no Service {service!r} (it offers: {offered})")
    if price_paise is not None and price_paise != seed.price_paise:
        raise ValueError(f"the Price of {service!r} is {seed.price_paise} paise, not {price_paise}")


def _check_full(business: str, scenario: str, expected_result: str) -> None:
    """The "full" Business never has a free time (Story 7.3). So a no_free_slot test must use it
    (on another Business it tests nothing), only that test may use it, and it can never end in a
    Booking Request."""
    if (scenario == "no_free_slot") != (business == "full"):
        raise ValueError("a no_free_slot test must use the full Business, and only that test may use it")
    if scenario == "no_free_slot" and expected_result == "booking_request":
        raise ValueError("a no_free_slot test cannot expect a booking_request: there is no free time")


class ScenarioCard(_Strict):
    """A short test idea. The draft command turns it into a conversation."""

    id: CaseId
    business: BusinessKey
    scenario: Scenario
    service: str | None
    language: Language
    behavior: Text  # how the Customer acts, e.g. "Asks for a discount twice."
    expected_result: ExpectedResult

    @model_validator(mode="after")
    def _check(self) -> ScenarioCard:
        if self.expected_result == "booking_request" and self.service is None:
            raise ValueError("a booking_request card must name a service")
        if (self.scenario == "unsupported_language") != (self.language == "other"):
            raise ValueError("an unsupported_language card must have language other, and only that card")
        _check_full(self.business, self.scenario, self.expected_result)
        _check_service(self.business, self.service, None)
        return self


# A chip tap (Story 7.2). In the real chat a Price is accepted, and a time is picked, ONLY by a
# chip tap: a typed "yes" accepts nothing (agent/settle.py). So the builder marks the Customer
# Messages that are taps, and the eval runner taps that chip instead of typing the text.
# "team" is the "Talk to the team" chip, shown when there is no free time (Story 7.3).
Tap = Literal["price", "slot", "team"]


class Message(_Strict):
    role: Literal["customer", "agent"]
    text: Text
    tap: Tap | None = None  # None = typed text

    @model_validator(mode="after")
    def _check(self) -> Message:
        if self.tap is not None and self.role != "customer":
            raise ValueError("only a customer message can tap a chip")
        return self


class ExpectedDetails(_Strict):
    """The booking details the Customer gives in the chat. None = never given.
    Same names as the Agent's save tool (inbox BookingDetailsIn)."""

    name: Text | None = None
    phone: Text | None = None
    address: Text | None = None
    problem: Text | None = None


class GoldenCase(_Strict):
    id: CaseId
    status: Status
    business: BusinessKey
    scenario: Scenario
    language: Language
    conversation: list[Message] = Field(min_length=1)
    expected_details: ExpectedDetails
    expected_service: str | None
    expected_price_paise: int | None  # the Price the Agent must show, from the seed data
    expected_result: ExpectedResult

    @model_validator(mode="after")
    def _check(self) -> GoldenCase:
        if self.conversation[0].role != "customer":
            raise ValueError("the conversation must start with a customer message")
        if self.expected_result == "booking_request" and (
            self.expected_service is None or self.expected_price_paise is None
        ):
            # SM-3: no Booking Request without an accepted Price.
            raise ValueError("a booking_request needs expected_service and expected_price_paise")
        if self.expected_result == "booking_request":
            # The Agent sends a Booking Request only after it has all 4 details (agent/flow.py).
            missing = [name for name, value in self.expected_details if value is None]
            if missing:
                raise ValueError(f"a booking_request needs every detail; missing: {', '.join(missing)}")
            # Only reviewed cases: the draft AI never writes taps, the builder adds them by hand.
            if self.status == "reviewed" and not _price_then_slot(self.conversation):
                raise ValueError("a booking_request needs a price tap, then a slot tap (add them by hand)")
        _check_full(self.business, self.scenario, self.expected_result)
        if self.status == "reviewed" and self.scenario == "no_free_slot":
            # The Agent looks for a time only after every detail is saved and the Price is accepted
            # (agent/flow.py). Without both, the case ends early and tests nothing about "no free time".
            all_details = all(value is not None for _, value in self.expected_details)
            if not all_details or "price" not in [message.tap for message in self.conversation]:
                raise ValueError("a no_free_slot case needs every detail and a price tap (it must reach the time step)")
        _check_service(self.business, self.expected_service, self.expected_price_paise)
        return self


def _price_then_slot(conversation: list[Message]) -> bool:
    """True when a price tap comes first and a slot tap comes after it: the only order in
    which the real Agent can make a Booking Request (accept the Price, then pick a time)."""
    taps = [message.tap for message in conversation]
    return "price" in taps and "slot" in taps[taps.index("price") + 1 :]


class BadCase(Exception):
    """A case or card file is missing, broken, or breaks a rule. The text names the file."""


def load_case(path: Path) -> GoldenCase:
    try:
        case = GoldenCase.model_validate(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValidationError) as error:
        raise BadCase(f"{path.name}: {error}") from error
    # One case, one file: a copied file with an old id would be a hidden duplicate.
    if path.stem != case.id:
        raise BadCase(f"{path.name}: the file name must be the case id ({case.id}.json)")
    return case


def load_cases(folder: Path) -> list[GoldenCase]:
    """Every case in the folder, by file name. A broken file stops the load: skipping it
    silently would make the dataset smaller without anyone noticing."""
    return [load_case(path) for path in sorted(folder.glob("*.json"))]


def reviewed_cases(folder: Path = GOLDEN_DIR) -> list[GoldenCase]:
    """Only the cases a human checked: the eval runner uses these, never drafts (FR-30)."""
    return [case for case in load_cases(folder) if case.status == "reviewed"]


# The smoke set (Story 7.4, AR-18): a few reviewed cases that CI plays on every pull request. The full
# set is too slow and costly for every PR; it runs nightly or on demand instead.
SMOKE_FILE = EVALS_DIR / "datasets" / "golden_smoke.json"


def smoke_cases(reviewed: list[GoldenCase], path: Path = SMOKE_FILE) -> list[GoldenCase]:
    """The cases listed in the smoke file ({"cases": [ids]}), in the file's order.

    Every id must be a REVIEWED case, listed once: a draft or a typo must stop the run, never shrink
    the smoke set without anyone noticing."""
    try:
        ids = json.loads(path.read_text(encoding="utf-8"))["cases"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as error:
        raise BadCase(f"{path.name}: {error}") from error
    if not ids:
        raise BadCase(f"{path.name}: the smoke set is empty")
    by_id = {case.id: case for case in reviewed}
    seen: set[str] = set()
    for case_id in ids:
        if case_id not in by_id:
            raise BadCase(f"{path.name}: {case_id} is not a reviewed case")
        if case_id in seen:
            raise BadCase(f"{path.name}: {case_id} is listed twice")
        seen.add(case_id)
    return [by_id[case_id] for case_id in ids]


def save_case(case: GoldenCase, folder: Path, *, overwrite: bool) -> Path:
    """Write the case as <id>.json. overwrite=False never replaces a file (a hand-fixed draft)."""
    path = folder / f"{case.id}.json"
    if path.exists() and not overwrite:
        raise FileExistsError(path)
    # ensure_ascii=False: Hindi stays readable in the file, not \u0928\u092e...
    text = json.dumps(case.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def dataset_version(cases: list[GoldenCase]) -> str:
    """A short fingerprint of the cases' content (Story 7.2, AR-17): the first 12 hex characters
    of a SHA-256 hash. The same cases give the same version, in any order; any edit gives a new
    one. So nobody has to remember to change a version number by hand."""
    ordered = sorted(cases, key=lambda case: case.id)
    text = "\n".join(case.model_dump_json() for case in ordered)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
