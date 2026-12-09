# Story 6.7: The Agent never invents facts and hands off by itself — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Code checks every Agent draft for money, times and dates (one rewrite, then a `guardrail` Handoff), the `hand_off` tool carries a reason, and other languages get the short English Handoff copy.

**Architecture:** A new pure module `agent/guardrails.py` holds two checks: `check_reply` (the AD-8 post-check on the draft) and `other_script` (a message in a script that is not Latin or Devanagari). `turn.py` uses both: the script check before any AI call, the post-check on the final text with at most ONE extra AI call (tools off, tool results kept, tools NOT re-run). The `hand_off` tool gets a required `reason` enum; code logs it on the turn line. The prompt grows to `reply.v6` (when to hand off, with which reason; unknown questions), and a new `rewrite.v1` note is added to the system prompt for the rewrite call.

**Tech Stack:** Python 3.14, `re` + `unicodedata` (stdlib), pytest, FakeAI.

**Spec:** `_bmad-output/planning-artifacts/epics.md` Story 6.7 (line ~1303); `docs/agent-architecture-v2.md` (D2, reason table, Layer 5 `agent/guardrails.py`); FR-19, FR-20, FR-21.

## Global Constraints

- At most 3 AI calls per turn: act, speak, one rewrite (D2, AR-12). Tools are never re-run by the rewrite.
- Hand-off reasons, exact words: `asked_for_person`, `out_of_scope`, `not_understood`, `other_language`.
- Post-check failed twice -> fallback reason `guardrail` (already in `inbox.service.HANDOFF_COPY_REASONS`).
- Handoff copy, exact: "Connecting you to the team. Someone will reply here." (exists: `HANDOFF_STARTED_TEXT`).
- `hand_off` is not a failure: the "agent fallback saved" line is INFO for `hand_off`, WARNING for all other reasons (architecture reason table).
- Logs hold names and short words only, never Message or draft text (AD-13).
- A changed prompt is a NEW file (`reply.v6.md`); old files stay (AR-17).
- Backend tests run in WSL: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest ...`.

## Review Focus

1. **False alarms on normal Hindi/Hinglish words** ("do" = give, "ek" = one, "May I"). Expect: polite replies pass. Pinned by `test_normal_replies_pass` (Task 1).
2. **Devanagari word edges.** Python's `\b` does not treat Devanagari vowel signs as word letters, so `\b` gives wrong edges. Expect: "कल" matches alone, not inside "सकल". Pinned by `test_devanagari_words_match_whole_words_only` (Task 1).
3. **Customer text with a phone number echoed by FakeAI.** Staging and tests use FakeAI, which echoes the Customer. Expect: FakeAI never trips the check by digits. Pinned by `test_fake_reply_hides_digits` (Task 2).
4. **A bad or missing `reason` from the AI.** Expect: the hand-off still happens (never block a Customer who wants a person); the log says `unknown`. Pinned by `test_hand_off_with_bad_reason_still_hands_off` (Task 2).
5. **A rewrite that asks for a tool, or the turn runs out of time on the rewrite.** Expect: `ai_failed` / `deadline` fallback, never an unchecked text. Pinned by `test_rewrite_that_asks_for_a_tool_falls_back` (Task 3); `deadline` comes from `metered_reply`, already tested in `test_agent_metered.py`.
6. **"Talk to the team" chip tap.** Expect: logged as `asked_for_person`, like the AI's own hand-off. Pinned by `test_talk_to_the_team_tap_logs_asked_for_person` (Task 2).

---

## Learning tags (Story Map input)

| File | Tag |
|---|---|
| `backend/app/modules/agent/guardrails.py` (new) | CORE |
| `backend/app/modules/agent/turn.py` | CORE |
| `backend/app/modules/agent/tools.py` | CORE |
| `backend/app/modules/agent/prompts/reply.v6.md`, `rewrite.v1.md` (new) | STANDARD |
| `backend/app/modules/agent/prompts.py`, `metered.py`, `reply.py` | STANDARD |
| `backend/app/modules/agent/adapters/fake.py` | STANDARD |
| `backend/app/modules/inbox/service.py` (log level only) | BOILERPLATE |
| `_bmad-output/implementation-artifacts/sprint-status.yaml` | BOILERPLATE |

---

### Task 1: The checks (`agent/guardrails.py`) — CORE, checkpoint after

**Files:**
- Create: `backend/app/modules/agent/guardrails.py`
- Test: `backend/tests/unit/test_agent_guardrails.py`

**Interfaces:**
- Produces:
  - `Failure = Literal["digit", "money", "time", "date"]`
  - `check_reply(text: str) -> Failure | None` — the first rule the text breaks, or None. Checks in order: digit, money, time, date.
  - `other_script(text: str) -> bool` — True when the text has a letter outside Latin and Devanagari.

**Rules (exact values):**
- Normalise first: `unicodedata.normalize("NFC", text).casefold()`.
- `digit`: any character with `char.isdigit()` (every script: ASCII, Devanagari ०-९, full-width, superscripts).
- `money`: `₹` anywhere; whole words `rs`, `inr`, `rupee`, `rupees`, `rupaye`, `rupaiye`, `rupay`, `रुपये`, `रुपए`, `रुपया`, `रुपयों`, `रु`; big-number words `hundred`, `thousand`, `lakh`, `lakhs`, `crore`, `crores`, `sau`, `hazaar`, `hazar`, `hajar`, `सौ`, `हज़ार`, `हजार`, `लाख`, `करोड़`; tens words `twenty thirty forty fifty sixty seventy eighty ninety`, `bees tees chalis chaalis pachas pachaas assi nabbe`, `बीस तीस चालीस पचास साठ सत्तर अस्सी नब्बे` (NOT Hinglish `saath`: it also means "with").
- `time`: whole words `o'clock`, `o’clock` (curly apostrophe), `oclock`, `baje`, `बजे`, `pm`, `a.m.`, `p.m.`; and a number word directly followed by `am` (number words: `one`..`twelve`, `ek do teen char chaar paanch panch chhe che saat aath nau das gyarah barah`, `एक दो तीन चार पांच पाँच छह छः सात आठ नौ दस ग्यारह बारह`).
- `date`: whole words `tomorrow`, `kal`, `parso`, `parson`, `कल`, `परसों`; weekdays `monday`..`sunday`, `somvar mangalvar budhvar guruvar shukravar shanivar ravivar`, `सोमवार मंगलवार बुधवार गुरुवार बृहस्पतिवार शुक्रवार शनिवार रविवार`; months `january february march april june july august september october november december` (NOT `may`: "May I…" is common; "15 May" is caught by the digit rule), `जनवरी फ़रवरी फरवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर सितम्बर अक्टूबर नवंबर नवम्बर दिसंबर दिसम्बर`.
- "Whole word" = not touching a letter, digit, `_`, or a Devanagari character (U+0900–U+097F) on either side: `(?<![\wऀ-ॿ])WORD(?![\wऀ-ॿ])`. Do not use `\b` (Review Focus 2). Write the Devanagari words after NFC normalisation (so `हज़ार` with a nukta matches both spellings).
- `other_script`: a letter = `unicodedata.category(c).startswith("L")`. Allowed: `ord(c) < 0x0250` (Latin), `0x1E00 <= ord(c) <= 0x1EFF` (Latin extended), `0x0900 <= ord(c) <= 0x097F` and `0xA8E0 <= ord(c) <= 0xA8FF` (Devanagari). Emoji, digits and marks are not letters, so they never count.
- Pure functions, no database, no logging. Header comment explains WHY (AD-8: a rule in a prompt can be ignored; a check in code cannot) and the false-alarm trade-off (a false alarm costs one rewrite, then a Handoff; a missed amount is a promise the Business cannot keep).

- [ ] **Step 1: Write the failing tests** (`@pytest.mark.parametrize` lists; say in one line before each what it checks)

```python
@pytest.mark.parametrize("text, failure", [
    ("It costs 499.", "digit"), ("कीमत ४९९ है", "digit"), ("Call ９８７", "digit"),
    ("Only ₹ for the visit", "money"), ("It is five hundred rupees.", "money"),
    ("Rs. paanch sau lagenge", "money"), ("पाँच सौ रुपये लगेंगे", "money"), ("do hazaar", "money"),
    ("It is fifty only", "money"), ("पचास लगेंगे", "money"),
    ("We come at ten o'clock.", "time"), ("ten o’clock", "time"), ("das baje aayenge", "time"), ("दस बजे", "time"),
    ("See you at five am", "time"), ("Evening, around pm", "time"),
    ("We can come tomorrow.", "date"), ("kal aa jayenge", "date"), ("सोमवार को", "date"),
    ("On Monday", "date"), ("In December", "date"), ("दिसंबर में", "date"), ("परसों", "date"),
])
def test_check_reply_rejects(text, failure):
    assert check_reply(text) == failure

@pytest.mark.parametrize("text", [
    "Thank you! Please tap Accept to go on.", "May I have your name?", "One moment, please.",
    "Aapka naam kya hai? Apna address bata do.", "Team aapke saath baat karegi.", "आपका नाम क्या है?", "Someone from the team will confirm it soon.",
    "Please tap the time that suits you.", "Is it a ceiling fan? 🙂", "",
])
def test_normal_replies_pass(text):
    assert check_reply(text) is None

def test_devanagari_words_match_whole_words_only():
    assert check_reply("सकल") is None          # "कल" inside a longer word
    assert check_reply("कल आएंगे") == "date"

def test_check_reply_reports_digit_first():
    assert check_reply("₹499 tomorrow") == "digit"

@pytest.mark.parametrize("text, other", [
    ("Hello", False), ("नमस्ते", False), ("Namaste, kaise ho?", False), ("café 🙂 123", False),
    ("வணக்கம்", True), ("নমস্কার", True), ("مرحبا", True), ("Hi வணக்கம்", True),
])
def test_other_script(text, other):
    assert other_script(text) is other
```

- [ ] **Step 2: Run, expect FAIL** (ImportError: no module `guardrails`)
Run: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/unit/test_agent_guardrails.py -q`

- [ ] **Step 3: Implement `check_reply` and `other_script`** in `guardrails.py` with the rules above. Build each rule as one compiled regex from a word tuple (helper `_words(*words) -> re.Pattern`, using `re.escape` and the whole-word edges).

- [ ] **Step 4: Run, expect PASS.** Then `uv run ruff check app tests && uv run ruff format --check app tests`.

- [ ] **Step 5: Commit** `feat(agent): post-check and other-script check (Story 6.7)`. **CHECKPOINT** for the user.

---

### Task 2: `hand_off` with a reason, and other languages hand off in code — CORE, checkpoint after

**Files:**
- Modify: `backend/app/modules/agent/tools.py` (the `hand_off` ToolSpec; new `HANDOFF_REASONS`, `handoff_reason`)
- Modify: `backend/app/modules/agent/metered.py` (`NoAIReply` gets an optional `why`)
- Modify: `backend/app/modules/agent/turn.py` (`TurnRecord.handoff_reason` and `post_check`; script check; `why` on the tool's hand-off)
- Modify: `backend/app/modules/agent/settle.py` (the "Talk to the team" chip: `why="asked_for_person"`)
- Modify: `backend/app/modules/agent/reply.py` (copies `no_reply.why` into the record; `_turn_finished` logs `handoff_reason`, `post_check`)
- Modify: `backend/app/modules/inbox/service.py` (`save_fallback_reply`: INFO for `hand_off`)
- Modify: `backend/app/modules/agent/adapters/fake.py` (digits hidden in the echo)
- Test: create `backend/tests/integration/test_agent_guardrail_flow.py`; modify `tests/integration/test_agent_reply.py` (lines 319, 381-390, 554); `tests/integration/test_agent_tools.py` if it pins `hand_off`'s parameters.

**Interfaces:**
- Consumes: `other_script` (Task 1).
- Produces:
  - `HANDOFF_REASONS: tuple[str, ...] = ("asked_for_person", "out_of_scope", "not_understood", "other_language")` in `tools.py`.
  - `handoff_reason(call: ToolCall) -> str` — `call.arguments.get("reason")` if it is in `HANDOFF_REASONS`, else `"unknown"`.
  - `NoAIReply(reason: NoReplyReason, why: str | None = None)`; attribute `why`. Only `hand_off` sets it. ONE path for every hand-off reason: the raiser sets `why`; `reply._answer_locked`'s `except NoAIReply` does `record.handoff_reason = no_reply.why`. (A `ChatTaken` hand-off has no `why`: nobody asked, a person simply took the chat.)
  - `TurnRecord.handoff_reason: str | None = None` and `TurnRecord.post_check: str | None = None` (the second one is filled in Task 3; add both now so the log line changes once).
  - The "agent turn finished" line gets two more fields: `handoff_reason`, `post_check`.

**Decisions:**
- `hand_off` parameters: `{"type": "object", "properties": {"reason": {"type": "string", "enum": [...HANDOFF_REASONS], "description": "Why: asked_for_person (they asked for a person), out_of_scope (a complaint, a refund, or not about booking a visit), not_understood (you failed to understand them twice in a row), other_language (not English or Hindi)."}}, "required": ["reason"], "additionalProperties": False}`. Description: "Hand the chat to a person from the team, with the reason."
- `run_turn`, first lines, before `settle_tap`: if the newest turn is the Customer's and `other_script(text)` -> `raise NoAIReply("hand_off", why="other_language")`. No AI call, no cost. (Roman-script other languages, e.g. Tamil in Latin letters, go through the AI's `other_language` reason.) The Handoff copy IS the short English reply (FR-19).
- When the AI calls `hand_off`: `raise NoAIReply("hand_off", why=handoff_reason(acted.tool_call))`.
- `settle.py` "Talk to the team" tap: `raise NoAIReply("hand_off", why="asked_for_person")`.
- `save_fallback_reply`: `logger.log(logging.INFO if reason == "hand_off" else logging.WARNING, "agent fallback saved", ...)`.
- FakeAI: the echo text replaces every digit with `#` (`"".join("#" if c.isdigit() else c for c in text)`), with a comment: FakeAI plays a model that obeys the Facts rule, so staging never hands off just because a Customer typed a phone number.

- [ ] **Step 1: Write the failing tests** in `test_agent_guardrail_flow.py` (reuse `chat`, `RecordingAI`, `turn_lines`, `fallback_reasons`, `messages` helpers by import, like `test_agent_reply.py` imports from `test_inbox_reply.py`):

```python
def test_hand_off_reason_reaches_the_turn_line(chat, caplog):
    chat.send("I want to complain")
    ai = RecordingAI(script=[ToolCall("c1", "hand_off", {"reason": "out_of_scope"})])
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved.body == HANDOFF_STARTED_TEXT and row(chat.conversation_id).state == "handoff"
    [line] = turn_lines(caplog)
    assert (line.outcome, line.handoff_reason) == ("hand_off", "out_of_scope")

def test_hand_off_with_bad_reason_still_hands_off(chat, caplog):
    chat.send("person please")
    ai = RecordingAI(script=[ToolCall("c1", "hand_off", {"reason": "bored"})])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert row(chat.conversation_id).state == "handoff"
    assert turn_lines(caplog)[0].handoff_reason == "unknown"

def test_other_script_hands_off_with_no_ai_call(chat, caplog):
    chat.send("வணக்கம், AC வேலை செய்யவில்லை")
    ai = RecordingAI()
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved.body == HANDOFF_STARTED_TEXT
    assert ai.may_call_tools == []                       # no AI call
    line = turn_lines(caplog)[0]
    assert (line.handoff_reason, line.ai_calls) == ("other_language", 0)

def test_hand_off_fallback_line_is_info_not_warning(chat, caplog):
    chat.send("person please")
    with caplog.at_level(logging.INFO):
        chat.answer(1, RecordingAI(script=[ToolCall("c1", "hand_off", {"reason": "asked_for_person"})]))
    [fallback] = [r for r in caplog.records if r.getMessage() == "agent fallback saved"]
    assert fallback.levelno == logging.INFO

def test_talk_to_the_team_tap_logs_asked_for_person(chat, caplog):
    # Use the existing chip-tap helper from test_chip_tap.py / test_agent_slots.py (slot step, no free time).
    ...
    assert turn_lines(caplog)[0].handoff_reason == "asked_for_person"

def test_fake_reply_hides_digits(chat):
    chat.send("My phone is 98765 43210")
    chat.answer(1, FakeAI())
    assert chat.agent_bodies() == ["Fake reply: My phone is ##### #####"]
```

In `tests/integration/test_agent_tools.py` (the home of tool tests): `test_hand_off_requires_a_known_reason` — the `hand_off` spec's `parameters["required"] == ["reason"]` and its enum equals `list(HANDOFF_REASONS)`.

- [ ] **Step 2: Run, expect FAIL.** `uv run pytest tests/integration/test_agent_guardrail_flow.py -q`

- [ ] **Step 3: Implement** the decisions above.

- [ ] **Step 4: Update old tests:** `test_agent_reply.py:319` and `:554` expect `#` for digits; `test_hand_off_tool_gives_handoff_copy` (`:381`) uses `{"reason": "asked_for_person"}` and `caplog.at_level(logging.INFO)` (check what `fallback_reasons` filters on; keep it reading both levels). Grep `tests/` for other `"hand_off", {}` calls and give each a reason.

- [ ] **Step 5: Run the agent + inbox tests, expect PASS:** `uv run pytest tests/unit/test_agent_*.py tests/integration/test_agent_*.py tests/integration/test_inbox_*.py tests/integration/test_chip_tap.py -q`

- [ ] **Step 6: Commit** `feat(agent): hand_off carries a reason; other scripts hand off in code (Story 6.7)`. **CHECKPOINT.**

---

### Task 3: Post-check with one rewrite, then `guardrail` — CORE, checkpoint after

**Files:**
- Create: `backend/app/modules/agent/prompts/rewrite.v1.md`
- Modify: `backend/app/modules/agent/prompts.py` (`REWRITE_PROMPT = _load("rewrite.v1")`)
- Modify: `backend/app/modules/agent/metered.py` (`NoReplyReason` gets `"guardrail"`)
- Modify: `backend/app/modules/agent/turn.py` (`call(..., rewrite: bool = False)`; `_checked` step on both text exits; header comment: "3 in all" is now true)
- Test: `backend/tests/integration/test_agent_guardrail_flow.py`; `backend/tests/unit/test_agent_prompts.py`

**Interfaces:**
- Consumes: `check_reply` (Task 1), `TurnRecord.post_check` (Task 2).
- Produces: `REWRITE_PROMPT: Prompt`; `NoReplyReason` includes `"guardrail"`.

**Decisions:**
- `rewrite.v1.md`, exact text: "Your last draft broke the Facts rule: it had a number, an amount, a time, or a date. Write your reply again with the same meaning. Use no digits, no amounts, no times, and no dates, in any script or in words. The buttons show them."
- Rewrite call: same `turns`, same `steps` (the tool's REAL result; the tool is NOT run again), `may_call_tools=False`, system = `system_prompt(facts, current) + "\n\n" + REWRITE_PROMPT.template`, prompt_version = `REWRITE_PROMPT.version` (Langfuse shows it was a rewrite). It goes through `metered_reply` like every call (cap, wallet, deadline, trace).
- In `run_turn`, both text exits (call 1 text; call 2 text) go through one inner function:
  `finish(current: BookingFlow, steps: list[ToolStep], text: str) -> TurnResult`:
  1. `failure = check_reply(text)`; None -> `TurnResult(text.strip(), current.chips())`.
  2. else `record.post_check = failure`; `again = call(current, steps, False, rewrite=True)`; a tool call -> `NoAIReply("ai_failed")`.
  3. `check_reply(again.text)` not None -> `NoAIReply("guardrail")`; else `TurnResult(again.text.strip(), current.chips())`.
- The fixed-copy path (`settled.fixed_text`) is NOT checked: code wrote it.
- The draft text is never logged; only the failure word in `post_check`.

- [ ] **Step 1: Write the failing tests.** A test double in `test_agent_guardrail_flow.py`:

```python
class DraftsAI(FakeAI):
    """While tools are on and script is left: the next scripted tool call. Otherwise: the next text
    from drafts. Records per call: may_call_tools, systems (the system prompt), steps_seen (list(steps))."""
    def __init__(self, drafts, script=()):
        super().__init__(script=script)
        self.drafts = list(drafts)
        self.may_call_tools, self.systems, self.steps_seen = [], [], []
    def reply(self, system, turns, timeout_seconds, tools=(), steps=(), may_call_tools=True): ...
```

Tests (say each behaviour in one line first):

```python
def test_clean_draft_is_sent_with_one_call(chat): ...            # ai_calls == 1, post_check None
def test_bad_draft_is_rewritten_once(chat, caplog):
    chat.send("How much?")
    ai = DraftsAI(["It is ₹499.", "The price shows under this message."])
    with caplog.at_level(logging.INFO):
        chat.answer(1, ai)
    assert chat.agent_bodies() == ["The price shows under this message."]
    assert ai.may_call_tools == [True, False]
    assert REWRITE_PROMPT.template in ai.systems[1]
    line = turn_lines(caplog)[0]
    assert (line.post_check, line.ai_calls, line.outcome) == ("money", 2, "replied")
def test_two_bad_drafts_hand_off_with_guardrail(chat, caplog):
    chat.send("When?")
    ai = DraftsAI(["Tomorrow.", "Kal aayenge."])
    with caplog.at_level(logging.INFO):
        saved = chat.answer(1, ai)
    assert saved.body == HANDOFF_STARTED_TEXT and row(chat.conversation_id).state == "handoff"
    assert fallback_reasons(caplog) == ["guardrail"]
def test_rewrite_after_a_save_does_not_run_the_tool_again(chat):
    chat.send("I am Asha")
    ai = DraftsAI(["Saved, Asha. Your visit is tomorrow.", "Thanks, Asha. What is your phone number?"],
                  script=[ToolCall("c1", "save_booking_details", {"name": "Asha"})])
    chat.answer(1, ai)
    assert ai.may_call_tools == [True, False, False]        # act, speak, rewrite: 3 calls
    assert len(ai.steps_seen[2]) == 1                        # the rewrite saw the tool's one result
    assert chat.agent_bodies() == ["Thanks, Asha. What is your phone number?"]
def test_rewrite_that_asks_for_a_tool_falls_back(chat, caplog): ...  # fallback_reasons == ["ai_failed"]
def test_guardrail_is_a_no_reply_reason(): assert "guardrail" in typing.get_args(NoReplyReason)
```

`test_agent_prompts.py`: `test_rewrite_prompt_is_v1` (`REWRITE_PROMPT.version == "rewrite.v1"`, and "no digits" in the template).

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the decisions above. Update the `turn.py` header (the rewrite) and the `metered.py` reason comment.
- [ ] **Step 4: Run the full backend suite, expect PASS:** `uv run pytest -q`. An old test whose FakeAI echo now trips a WORD rule (e.g. the Customer typed "tomorrow" and the test expects the echo) gets a new Customer text without that word. Never weaken a rule to pass an old test.
- [ ] **Step 5: Commit** `feat(agent): post-check each draft, one rewrite, then a guardrail Handoff (Story 6.7)`. **CHECKPOINT.**

---

### Task 4: Prompt `reply.v6` — when and why to hand off — STANDARD

**Files:**
- Create: `backend/app/modules/agent/prompts/reply.v6.md` (copy of v5 with the changes below)
- Modify: `backend/app/modules/agent/prompts.py` (`REPLY_PROMPT = _load("reply.v6")`; comment: v6 = Story 6.7 hand-off reasons and unknown questions)
- Test: `backend/tests/unit/test_agent_prompts.py`

**Changes v5 -> v6 (exact copy):**
- After the three Language bullets add: `- Any other language: call hand_off with reason other_language.`
- Replace the last line ("Call hand_off when …") with:

```
Questions you cannot answer: if the Customer asks something the facts above do not answer (a policy, opening hours, a warranty, or anything else), do not guess. Say that the team will answer it, and offer to connect them to the team. If they agree, call hand_off with reason out_of_scope.

Call hand_off at once, with a reason, when:
- asked_for_person: the Customer asks for a person, a human, the owner, or the team.
- out_of_scope: the Customer has a complaint, wants a refund, or asks for something other than booking a visit.
- not_understood: you cannot understand the Customer's message, and your last reply already asked them to say it again.
- other_language: the Customer writes in a language other than English or Hindi.

Never write a digit, an amount, a time, or a date, in any script or in words.
```

- [ ] **Step 1: Failing tests:** `test_reply_prompt_is_v6`; `test_prompt_names_every_handoff_reason` (each of `HANDOFF_REASONS` in the template); `test_unknown_questions_offer_a_handoff` ("Say that the team will answer it" in the template). Rename `test_reply_prompt_is_v5`.
- [ ] **Step 2: Run, expect FAIL.** **Step 3: Write the file.** **Step 4: Run the full backend suite, expect PASS:** `uv run pytest -q` and `uv run ruff check . && uv run ruff format --check .`
- [ ] **Step 5: Commit** `feat(agent): reply.v6 prompt with hand-off reasons (Story 6.7)`.

---

### Task 5: Close the story

- [ ] Set `6-7-the-agent-never-invents-facts-and-hands-off-by-itself: done` in `_bmad-output/implementation-artifacts/sprint-status.yaml` (on this branch; main is protected).
- [ ] Update `docs/agent-architecture-v2.md` PR-order row 5 with "**Done 2026-12-09:**" and the file names, like row 4.
- [ ] Full suite green (Task 4 command). Commit `docs: Story 6.7 done`.
- [ ] Opus whole-branch review, then mattpocock code-review, then PR (closes #33), then `docs/agents/after-story.md`.

## Not in this story (YAGNI)

- A length limit on replies (architecture mentions it; the AC does not).
- Code detection of "not understood twice" or complaints: these need meaning, so the prompt owns them; Epic 7 evals measure them.
- Storing the hand-off reason in the database: D7 says no new agent tables; the turn log line holds it.
