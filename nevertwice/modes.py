"""A6.1 - which memory domain a session belongs to, and the rubric the extractor gets for it.

`nevertwice` was built for one domain: an agent working on a codebase. Its extraction prompt
asks a single question - is this session about THIS project's code, research or tasks - and an
honest "no" discards the session's content on purpose (audit C1: empty beats wrong). That answer
is correct for a coding session and wrong for the same engine pointed at a life: "I graduated
with a degree in Business Administration", "my sister had a baby in April", "I now work as a
logistics coordinator" are exactly the durable facts a personal memory exists to keep, and the
project gate reads every one of them as offtopic.

Two modes, resolved here and nowhere else:

* **code** - the coding extraction prompt is unchanged and the project relevance gate keeps
  its meaning. An explicit code setting never pays for the personal path.
* **all** - the same pipeline, plus a compact rubric appended to the extraction prompt that
  tells the model personal, biographical, conversational and technical facts are all relevant,
  and that they belong in the existing `decisions` / `patterns` lists with their speaker, exact
  numbers and exact dates. No new note type, no new store layout, no second writer.

`auto` reads the transcript itself: a session that contains code markers (`def `, `import `,
`.py`, `git `, a fenced block, the engine's own `Working directory:` header) is a coding
session; everything else is treated as all-domain dialogue. The engine passes the dialogue
body, excluding its own generated working-directory/prompt frame, for both raw and file
ingestion. `NEVERTWICE_EXTRACT_MODE` overrides
either way, so an operator who knows their store is personal or is working does not depend on a
regex.

Standard library only (`os`, `re`): this module is imported lazily by the engine through
`_sibling("modes")` and must never drag the store, the embedder or a network client in.
"""
from __future__ import annotations

import os
import re

__all__ = ["VALID_MODES", "CODE_MARKERS_RE", "ALL_MODE_RUBRIC",
           "resolve_mode", "mode_prompt_rubric",
           "is_episodic_mode", "is_code_episodic_mode", "is_zero_llm_mode",
           "episodic_index_enabled", "check_mode_config"]

#: The explicit spellings `NEVERTWICE_EXTRACT_MODE` accepts, beside the default `auto`.
VALID_MODES = ("code", "all", "auto", "episodic", "code-episodic")

#: What makes a transcript a CODING session when the mode is `auto`. Each arm is a shape the
#: extractor's own coding prompt is written for: a function or class definition, an import, a
#: source filename, a git command, a fenced block, or a working-directory line present in
#: the dialogue itself. The engine's generated prompt frame is excluded by the caller.
#: The extension list is deliberately the source
#: files a coding session names, not every extension: `.md`, `.txt` and `.log` appear in prose
#: about notes and logs and would classify a conversation as code.
CODE_MARKERS_RE = re.compile(
    r"(?:^|\n)\s*(?:def |import |from \S+ import |class |git |Working directory:)"
    r"|\b\w+\.(?:py|ts|js|rs|go|cpp|c|h|java|toml|yaml|json)\b|```")

#: Appended to the extraction prompt in all-domain mode (`brain_block`'s slot, which is the
#: prompt's last field - a later instruction outranks the earlier `project_relevant` rule).
#:
#: Bounded on purpose: the prompt is paid for on every session, and the rubric has to fit in
#: well under a kilobyte to stay cheap beside the transcript it accompanies. It names the
#: existing output fields (`decisions`, `patterns`, `facts`, `supersedes`) rather than inventing
#: new ones, because a schema change would fork the writer and every reader with it.
ALL_MODE_RUBRIC = (
    "\nMODE: ALL-DOMAIN (personal, conversational, technical):\n"
    "- project_relevant: true for facts/events/dates/quantities/preferences/plans/state updates. "
    "Use decisions; habits/lists -> patterns.\n"
    "- Keep who said what about whom; separate statement date from event date. Preserve negation, "
    "tentative plans, historical scope and uncertainty. Never infer origin, relationship status or unknown dates.\n"
    "- [Confirmed fact] only for explicit speaker assertions; assistant speech/estimates -> "
    "[Hypothetical / Assistant suggestion]. Reports are attributed claims, not independent verification.\n"
    "- supersedes/contradicts: exact prior title only for explicit correction/update of the same "
    "speaker, subject and state/event. Different people/events or unclear links stay separate.\n"
    "- Copy item-supported verbatim facts; keep unique literals. Omit empty optional item fields; "
    "concise descriptions, no repeated prose.\n"
)


def _norm_mode(mode_env: str | None = None) -> str:
    if not mode_env:
        mode_env = os.environ.get("NEVERTWICE_EXTRACT_MODE", "auto")
    m = (mode_env or "auto").strip().lower()
    return "code-episodic" if m == "code_episodic" else m


def is_episodic_mode(mode_env: str | None = None) -> bool:
    """True only when explicit `episodic` mode is selected (never via `auto`)."""
    return _norm_mode(mode_env) == "episodic"


def is_code_episodic_mode(mode_env: str | None = None) -> bool:
    """True only when explicit `code-episodic` (or `code_episodic`) mode is selected."""
    return _norm_mode(mode_env) == "code-episodic"


def is_zero_llm_mode(mode_env: str | None = None) -> bool:
    """True for explicit 0-LLM capture modes (`episodic` or `code-episodic`)."""
    return _norm_mode(mode_env) in ("episodic", "code-episodic")


def episodic_index_enabled() -> bool:
    """True unless `NEVERTWICE_EPISODIC_INDEX` is explicitly disabled with `0`."""
    return os.environ.get("NEVERTWICE_EPISODIC_INDEX", "1").strip() != "0"


def check_mode_config(mode_env: str | None = None) -> None:
    """Reject contradictory extraction-mode configuration before any capture side effect."""
    if is_episodic_mode(mode_env) and not episodic_index_enabled():
        raise ValueError(
            "NEVERTWICE_EXTRACT_MODE=episodic conflicts with NEVERTWICE_EPISODIC_INDEX=0")


def resolve_mode(mode_env: str | None = None, transcript: str = "") -> str:
    """`"code"`, `"all"`, `"episodic"`, or `"code-episodic"`: explicit wins, `auto` reads text.

    `mode_env` is the caller's value when it has one; None or "" falls back to
    `NEVERTWICE_EXTRACT_MODE` and then to `auto`. An unrecognised value is treated as `auto`
    rather than refused: a typo in an environment variable must not stop a session being
    captured, and `auto` is the conservative reading - it only opens the all-domain prompt for
    text that carries none of the coding markers. `auto` never selects `episodic` or
    `code-episodic`.
    """
    m = _norm_mode(mode_env)
    if m == "code-episodic":
        return "code-episodic"
    if m == "episodic":
        return "episodic"
    if m == "code":
        return "code"
    if m == "all":
        return "all"
    return "code" if CODE_MARKERS_RE.search(transcript or "") else "all"


def mode_prompt_rubric(mode: str) -> str:
    """The extra prompt text for `mode`: "" in code/episodic/code-episodic mode, else all-domain.

    "" is the contract for code mode, not "a small nudge": the coding prompt is the one every
    existing store was measured with, and a byte added to it is a change to that measurement.
    """
    return "" if _norm_mode(mode) in ("code", "episodic", "code-episodic") else ALL_MODE_RUBRIC
