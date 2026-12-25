"""A6.4, level 2 - the episodic tier: dated, role-tagged chunks of what was actually said.

Level 1 is the extractor: a model reads the session and writes durable notes. It is compact,
dated and ranked well, and it is lossy by construction - a detail the extractor judged secondary
is gone, and `K76 yield` on the A6 report measures exactly that (0.0-0.2 for writer-gated
pipelines). Level 2 is the coverage the extractor cannot lose: every speaker turn, chunked and
dated at write time, with no model call at all.

The one thing this module is strict about is ROLE. The failure the A6 report names - abstention
questions answered with the assistant's own hypothetical advice, read back as a user fact - is a
tagging failure, not a retrieval one. So an assistant turn is NEVER emitted under a speaker tag:
it carries `[Assistant context]`, the caller can filter it out of the fact index entirely (the
engine does), and no chunk mixes the two roles, which is what makes "was this the user's own
words" answerable from the chunk text alone.

Format of one chunk::

    [Date: 2023-05-20 | Speaker: user] I moved from Lisbon to Berlin in March.
    [Date: 2023-05-20 | Assistant context] Berlin has a strong startup scene...

Consecutive turns of the same role are packed into one chunk up to `MAX_CHUNK_CHARS` so a session
of twenty short statements does not become twenty index entries; a long turn is split at sentence
then word boundaries, and the role tag is repeated on every piece so a piece is never orphaned
from who said it. A6.7 restores the A6.5 single-buffer rule: the current buffer is flushed whenever
the role KIND changes, so chunks are emitted in transcript order and a speaker run is not packed
across an assistant reply. Assistant chunks stay in the list - the read side (`memory_search`) is
what decides whether to serve them for a given query.

A6.5 adds question-context carryover: when a turn CONTAINS a question and the next turn is a
speaker's answer, the answer's body is prefixed with `(re: <last question>)` before it is chunked,
so an answer split into the next chunk still says what it was answering:

    [Date: 2023-05-25 | Speaker: Caroline] (re: Any fun plans for the summer?) Researching ...

The prefix is bounded (`_REPLY_CONTEXT_MAX`) and only travels one turn, so a question cannot
attach itself to an unrelated later statement. A6.7 also stops a purely generic follow-up
("What made you pick it?", "How was it?") from travelling at all: a question with no topical
word (`_GENERIC_Q_WORDS`) carries no subject, and prefixing it only spends the answer's budget.

Standard library only (`json`, `re`): imported through `_sibling("episodic")`, and the chunker runs
inline on the session's write path, where an import of the store or the embedder would be a cost
paid on every capture.
"""
from __future__ import annotations

import json
import re

__all__ = ["MAX_CHUNK_CHARS", "extract_episodic_chunks", "extract_episodic_chunks_with_meta"]

#: The size ceiling of one indexed chunk. Retrieval reads a chunk as one unit and the embedding
#: model truncates at its own limit, so a chunk has to be small enough to be one coherent
#: episode: 600 characters is roughly a long paragraph or a few short turns.
MAX_CHUNK_CHARS = 600

#: Transcript headers that are not speech. Skipped before the turn parser looks at the line,
#: because `Working directory:` matches the named-speaker shape (a capitalised word, a colon).
_HEADER_RE = re.compile(
    r"^(?:conversation transcript\b"
    r"|conversation from\s+\d{4}-\d{2}-\d{2}\s*:?"
    r"|working directory:"
    r"|trigger:)",
    re.I)

#: `<role>: <body>`. `user`/`assistant`/`system` are the agent-hook roles; the capitalised arm
#: is a NAMED speaker - a dialogue transcript ("Caroline: I went to the museum") uses a name in
#: the role slot, and the name is what the note has to preserve.
_TURN_RE = re.compile(r"^(user|assistant|system|[^\W\d_][\w-]{1,24}):\s*(.*)$")

#: Where a session date can be recovered when the caller did not supply one.
_DATE_IN_TRANSCRIPT_RE = re.compile(r"Conversation from (\d{4}-\d{2}-\d{2})")

#: Roles whose words are the assistant's own reasoning or advice, not a fact about the speaker.
#: `system` belongs here rather than in the speaker arm: a system prompt is context, and
#: presenting it as the user's own words is the exact confusion this module exists to prevent.
_USER_ROLES = frozenset(("user",))
_ASSISTANT_ROLES = frozenset(("assistant",))
_SKIP_ROLES = frozenset(("system",))
_TOOL_OBSERVATION_ROLE = "__tool_observation__"
_CONTEXT_ROLES = _ASSISTANT_ROLES | _SKIP_ROLES | {_TOOL_OBSERVATION_ROLE}


def _is_tool_observation(body: str) -> bool:
    """Recognize only the reader's wire format, not a legacy named speaker."""
    def unique_members(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("Duplicate tool observation member")
        return value

    try:
        value = json.loads(body, object_pairs_hook=unique_members)
    except (ValueError, TypeError):
        return False
    return (isinstance(value, dict)
            and set(value) == {"tool_use_id", "is_error", "content", "truncated"}
            and isinstance(value["tool_use_id"], str)
            and (value["is_error"] is None or type(value["is_error"]) is bool)
            and isinstance(value["content"], str)
            and type(value["truncated"]) is bool)

#: Markdown labels that sit inside an assistant turn (`Cons: ...`, `Cost: ...`) and match the
#: capitalised named-speaker arm of `_TURN_RE`. They are not speakers: in a `user:`/`assistant:`
#: dialogue the turn parser must keep them in the current turn's body, or the label's line
#: becomes a separate "speaker" whose words are the model's own list item.
_NON_SPEAKER_LABELS = frozenset({
    "pros", "cons", "note", "notes", "cost", "price", "summary", "example", "tip", "tips",
    "warning", "step", "option", "options", "result", "conclusion", "source", "status",
    "time", "date", "location", "http", "https", "pros and cons",
})

#: A6.5 - how much of a question travels with the answer that follows it. A chunk can end
#: between a question and its answer (600 characters is a paragraph, and a dialogue crosses it),
#: and "Researching adoption agencies" read alone is a fragment whose subject was lost. The last
#: question of the immediately preceding turn is prepended as `(re: <question>)`, bounded so a
#: long question cannot crowd out the answer it is attached to.
_REPLY_CONTEXT_MAX = 90

#: Sentence terminators the question extractor walks back from the final `?`. A newline ends a
#: sentence too: a turn body is multi-line, and the last question of one line must not swallow
#: the line before it.
_SENTENCE_BREAKS = ".!?\n"

#: A6.7 - words that carry no topic of their own. A question made ENTIRELY of these ("What made
#: you pick it?", "How was it?", "What do you think?", "Anything new?") is a conversational
#: follow-up: prefixing the answer with it adds no subject, only tokens, and it made an answer
#: read as if the question were about something. A question with even one word outside this set
#: ("Any fun plans for the summer?" -> `plans`, `summer`) is kept.
_GENERIC_Q_WORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "does", "did", "done", "have", "had", "has", "been", "being", "were", "was", "are",
    "you", "your", "yours", "yourself", "that", "this", "these", "those", "them", "they",
    "their", "there", "here", "from", "with", "about", "into", "onto", "make", "made",
    "pick", "picked", "think", "thought", "feel", "felt", "mean", "meant", "know", "knew",
    "tell", "told", "show", "give", "gave", "take", "took", "want", "need", "like", "love",
    "good", "great", "nice", "cool", "awesome", "special", "more", "most", "some", "any",
    "anything", "something", "nothing", "everything", "other", "another", "else", "ever",
    "just", "really", "very", "much", "many", "long", "lately", "recently", "since",
    "last", "time", "times", "thing", "things", "idea", "ideas", "part", "kind", "type",
    "look", "looks", "looked", "sound", "sounds", "going", "doing", "excited", "process",
})


def _last_question(body: str) -> str:
    """The last TOPICAL question sentence in `body`, trimmed to `_REPLY_CONTEXT_MAX`, or "".

    Walks back from the final `?` to the previous sentence terminator, so a body that both
    explains and asks contributes only the question. Deterministic: string search only.
    A6.7: a question whose words are all generic conversational filler carries no subject, so
    it returns "" and the answer is not tagged with it (`_GENERIC_Q_WORDS`).
    """
    idx = (body or "").rfind("?")
    if idx < 0:
        return ""
    start = 0
    for i in range(idx - 1, -1, -1):
        if body[i] in _SENTENCE_BREAKS:
            start = i + 1
            break
    q = body[start:idx + 1].strip()[:_REPLY_CONTEXT_MAX].strip()
    if q.lower().startswith(("wanna ", "want to ", "we could ", "or wanna ")):
        return ""
    words = re.findall(r"[a-zA-Z]{4,}", q.lower())
    if not any(w not in _GENERIC_Q_WORDS for w in words):
        return ""
    return q


def _turns(transcript: str) -> list[tuple[str, str]]:
    """`[(role, body)]` in transcript order.

    A line that starts a new `<role>:` opens a turn; anything else is a continuation of the
    current one (a multi-line turn is one statement). A6.6: inside a `user:`/`assistant:` dialogue
    a capitalised `Cons: ...` is a label, not a speaker, and stays in the current turn's body.
    Prose with no role prefix at all - a raw dialogue blob, or an ingested document - is read as
    the USER's own words: the alternative is silently dropping it, and this tier exists so nothing
    is dropped.
    """
    turns: list[tuple[str, str]] = []
    role, buf = "", []
    lines = (transcript or "").splitlines()
    #: A6.6: a `user:`/`assistant:` transcript is a dialogue with a KNOWN role vocabulary.
    #: In that shape a capitalised line (`Cons: ...`) is a markdown label or prose inside
    #: the current turn, not a named speaker; in a named-speaker transcript (`Caroline: ...`)
    #: it still is one. `has_ua` decides which reading applies.
    _ua_roles = _USER_ROLES | _ASSISTANT_ROLES
    has_ua = any((m := _TURN_RE.match(ln.strip())) is not None
                 and m.group(1).strip().lower() in _ua_roles for ln in lines)

    def flush() -> None:
        body = "\n".join(buf).strip()
        if role and body:
            turns.append((role, body))

    for raw in lines:
        line = raw.strip()
        if _HEADER_RE.match(line):
            continue
        mo = _TURN_RE.match(line)
        if mo:
            cand_role = mo.group(1).strip()
            cand_low = cand_role.lower()
            # Keep named speakers across alphabets, including uncased scripts.
            # Lowercase prose labels remain continuations. Agent-role transcripts
            # still accept only their known roles, not names inside an example.
            named = not cand_role[0].islower()
            tool_observation = line.startswith("tool: ") and _is_tool_observation(mo.group(2))
            known_role = cand_low in (_USER_ROLES | _ASSISTANT_ROLES | _SKIP_ROLES) or tool_observation
            if (known_role or named) and cand_low not in _NON_SPEAKER_LABELS and (
                    not has_ua
                    or known_role):
                flush()
                role = _TOOL_OBSERVATION_ROLE if tool_observation else cand_role
                buf = [mo.group(2)]
                continue
            # Not a header after all: a label (`Cons:`) or a named speaker inside a
            # `user:`/`assistant:` dialogue. Fall through so the line stays in this turn.
        if not line:
            continue
        if not role:
            role = "user"
        buf.append(line)
    flush()
    return turns


def _split_body(body: str, limit: int) -> list[str]:
    """`body` cut into pieces of at most `limit` characters, at a sentence then a word boundary.

    A cut inside a word is the last resort: a piece that ends mid-token reads as a broken fact,
    so the sentence terminator wins, then the space, and only then the hard character cut (a URL
    or a hashed identifier with no spaces at all).
    """
    body = (body or "").strip()
    if len(body) <= limit:
        return [body] if body else []
    pieces: list[str] = []
    rest = body
    while len(rest) > limit:
        window = rest[:limit]
        cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
        if cut > 0:
            pieces.append(rest[:cut + 1].strip())
            rest = rest[cut + 1:].lstrip()
            continue
        cut = window.rfind(" ")
        if cut > 0:
            pieces.append(rest[:cut].strip())
            rest = rest[cut + 1:].lstrip()
            continue
        pieces.append(rest[:limit])
        rest = rest[limit:].lstrip()
    if rest:
        pieces.append(rest)
    return [p for p in pieces if p]


def extract_episodic_chunks_with_meta(
    transcript: str,
    session_date: str = "",
    session_id: str = "",
    max_chars: int | None = None,
) -> list[dict]:
    """Extract dated, role-separated chunks with retrieval-only ``prev_q`` metadata.

    Fixes two boundary defects:
    - Assistant/system/tool questions never populate ``prev_q`` or enter user ``(re: ...)`` prefixes.
    - ``assistant``, ``system``, and ``tool_observation`` roles never merge into one chunk.
    - ``prev_q`` on an assistant reply comes strictly from the immediately preceding topical
      user/speaker question and is never copied into the assertion text or chained forward.
    """
    limit = MAX_CHUNK_CHARS if max_chars is None else int(max_chars)
    if limit <= 0:
        return []
    text = transcript or ""
    day = str(session_date or "").strip()[:10]
    if not day:
        mo = _DATE_IN_TRANSCRIPT_RE.search(text)
        day = mo.group(1) if mo else "unknown"

    chunks: list[dict] = []
    buf, buf_kind, buf_role, buf_prev_q = "", "", "", ""
    prev_user_q = ""
    for role, body in _turns(text):
        role_low = role.strip().lower()
        tool_observation = role == _TOOL_OBSERVATION_ROLE
        is_system = role_low in _SKIP_ROLES
        is_assistant = role_low in _ASSISTANT_ROLES
        kind = "context" if (tool_observation or is_system or is_assistant) else "speaker"
        role_key = (
            "tool_observation" if tool_observation
            else "system" if is_system
            else "assistant" if is_assistant
            else "speaker"
        )
        # Only genuine user/speaker turns may supply carryover questions.
        asked = _last_question(body) if kind == "speaker" else ""
        alias_prev_q = ""
        if kind == "speaker" and prev_user_q and prev_user_q.lower() not in body.lower():
            body = f"(re: {prev_user_q}) {body}"
        elif role_key == "assistant" and prev_user_q:
            alias_prev_q = prev_user_q
        # Reset immediately so assistant/system/tool turns never chain prev_q forward.
        prev_user_q = asked

        if role_key == "speaker":
            prefix = f"[Date: {day} | Speaker: {role}] "
        elif tool_observation:
            prefix = f"[Date: {day}] [Assistant context] [Tool observation; not a user assertion] "
        elif is_system:
            prefix = f"[Date: {day}] [Assistant context] [System context] "
        else:
            prefix = f"[Date: {day}] [Assistant context] "

        room = limit - len(prefix)
        if room < 1:
            continue
        for piece in _split_body(body, room):
            item = prefix + piece
            if (buf and kind == buf_kind and role_key == buf_role
                    and alias_prev_q == buf_prev_q
                    and len(buf) + 1 + len(item) <= limit):
                buf = f"{buf}\n{item}"
                continue
            if buf:
                chunks.append({"text": buf, "role": buf_role, "prev_q": buf_prev_q})
            buf, buf_kind, buf_role, buf_prev_q = item, kind, role_key, alias_prev_q
    if buf:
        chunks.append({"text": buf, "role": buf_role, "prev_q": buf_prev_q})
    return [c for c in chunks if c["text"].strip()]


def extract_episodic_chunks(transcript: str, session_date: str = "", session_id: str = "",
                            max_chars: int | None = None) -> list[str]:
    """The transcript as dated, role-tagged chunks, each at most `max_chars` characters.

    `session_date` is the session's own day and drives every `[Date: ...]` tag; when it is empty
    the date is recovered from a `Conversation from YYYY-MM-DD:` header, and `unknown` is used
    when the transcript carries none. `session_id` is accepted for provenance but does not enter
    the chunk text: the caller names the index entry with it, and keeping it out of the text
    keeps two re-mines of one session byte-identical.

    `max_chars` defaults to `MAX_CHUNK_CHARS`, resolved HERE rather than in the signature - a
    default freezes the constant at def time and the package forbids that (a rebound limit would
    keep answering the old number).

    Deterministic for the same input: no sets, no dict iteration, no clock. Empty string or no
    parseable turns gives `[]`, never a chunk of pure boilerplate.
    """
    return [c["text"] for c in extract_episodic_chunks_with_meta(
        transcript, session_date=session_date, session_id=session_id, max_chars=max_chars)]


_ORIG_EXTRACT_EPISODIC_CHUNKS = extract_episodic_chunks
