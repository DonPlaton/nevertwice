"""Shared role eligibility for derived retrieval views; no engine or store imports."""
from __future__ import annotations

import re


# Preserve advice/hypothetical queries while also recognizing references to prior
# assistant speech in both supported dialogue languages.
ASSISTANT_QUERY_RE = re.compile(
    r"\b(?:assistant|suggest\w*|recommend\w*|hypothetic\w*|option\w*|advice|advis\w*|"
    r"estimat\w*|explain\w*|propos\w*|what if|could i|should i|"
    r"ассистент\w*|предлож\w*|рекоменд\w*|совет\w*|гипотет\w*|объясн\w*|"
    r"стоит ли|следует ли|что если|могу ли)\b",
    re.I,
)
_PRIOR_SPEECH_RE = re.compile(
    r"\b(?:(?:you|(?:the\s+)?assistant)\s+"
    r"(?:(?:had|have|has|previously|earlier|once|already)\s+){0,2}"
    r"(?:said|told|mentioned|suggested|recommended|proposed|explained|advised)|"
    r"did\s+(?:you|(?:the\s+)?assistant)\s+"
    r"(?:say|tell|mention|suggest|recommend|propose|explain|advise)|"
    r"(?:ты|вы|ассистент\w*)\s+(?:(?:раньше|ранее|тогда|мне|уже)\s+){0,2}"
    r"(?:говорил\w*|сказал\w*|упоминал\w*|советовал\w*|предлагал\w*|предложил\w*|"
    r"рекомендовал\w*|объяснял\w*|объяснил\w*|писал\w*|написал\w*))\b",
    re.I,
)
_FACTUAL_CHOICE_RE = re.compile(
    r"\b(?:(?:did|do|does|has|have|had)\s+(?!(?:the\s+)?assistant\b)(?:[\w'-]+\s+){1,4}"
    r"(?:choose|chose|chosen|select\w*|pick\w*|decid\w*|adopt\w*)|"
    r"(?:i|we|(?:the\s+)?user)\s+(?:chose|selected|picked|decided|adopted)|"
    r"(?:я|мы|пользователь)\s+(?:(?:уже|тогда|в итоге)\s+){0,2}"
    r"(?:выбра\w*|реши\w*|утверди\w*|приня\w*))\b",
    re.I,
)
_PRIOR_ARTIFACT_RE = re.compile(
    r"\b(?:you\s+(?:(?:had|have|previously|earlier|once|already)\s+){0,2}"
    r"(?:provided|gave|given|listed|compiled)|"
    r"did\s+you\s+(?:provide|give|list|compile)|"
    r"(?:ты|вы)\s+(?:(?:раньше|ранее|тогда|мне|нам|уже)\s+){0,2}"
    r"(?:дал[аи]?|предоставил[аи]?|прив[её]л[аи]?|перечислил[аи]?|составил[аи]?))\b",
    re.I,
)
_SPEAKER_FRAME_RE = re.compile(r"\A\[Date: [^\]\r\n|]+ \| Speaker: [^\]\r\n]+\]")


def is_hypothetical_entry(record: dict) -> bool:
    """Recognize both historical source markers without inferring a new status."""
    desc = str(record.get("desc", "") or record.get("description", "")).lstrip()
    # Generated outer framing identifies the speaker; quoted markers in the
    # original body cannot change that role. Unframed legacy notes keep both tags.
    if _SPEAKER_FRAME_RE.match(desc):
        return False
    return "[Assistant context" in desc or "[Hypothetical / Assistant suggestion]" in desc


def allows_assistant_evidence(query: str | None) -> bool:
    """Explicit speech/advice queries may use attributed assistant context.

    A question about the user's actual choice stays factual even when it contains
    a generic cue such as 'option'. An explicit request for what the assistant
    said remains a speech request even if its quoted topic mentions a choice.
    """
    text = query or ""
    if _PRIOR_SPEECH_RE.search(text):
        return True
    if _FACTUAL_CHOICE_RE.search(text):
        return False
    # A prior list is assistant evidence, but a background reference to it must
    # not override a question about the user's actual choice.
    for artifact in _PRIOR_ARTIFACT_RE.finditer(text):
        # A neighboring Russian conditional particle makes this a new request,
        # not a reference to an artifact already provided in a prior turn.
        if (re.search(r"\bбы\s*$", text[:artifact.start()], re.I)
                or re.match(r"\s+бы\b", text[artifact.end():], re.I)):
            continue
        return True
    return bool(ASSISTANT_QUERY_RE.search(text))


def select_candidates(candidates: list, query: str | None,
                      *, allow_assistant_fallback: bool = True) -> list:
    """Apply role policy to an already project-scoped candidate collection.

    Assistant-only collections keep their sole historical evidence. A caller
    using a prefetched slice may close the fallback using its full scoped store.
    """
    if any(stem.startswith("episode-src-") for stem, _ in candidates):
        candidates = [(stem, row) for stem, row in candidates if not stem.startswith("episode-src-")]
    if not candidates or allows_assistant_evidence(query):
        return candidates
    confirmed = [(stem, row) for stem, row in candidates if not is_hypothetical_entry(row)]
    if confirmed or not allow_assistant_fallback:
        return confirmed
    return candidates


def source_body(record: dict) -> str:
    """Exclude generated role/date frames from a lexical evidence comparison."""
    text = str(record.get("desc", "") or record.get("description", "")).lstrip()
    frame = _SPEAKER_FRAME_RE.match(text)
    if frame:
        return text[frame.end():].lstrip()
    return re.sub(r"\A\[Date: [^\]\r\n]+\]\s*\[Assistant context[^\]\r\n]*\]\s*",
                  "", text, count=1)


def complete_context(hits: list[dict], neighbors: dict, query: str | None,
                     k: int, *, records: dict,
                     allow_assistant_fallback: bool = False) -> list[dict]:
    """Offer one verified quote, preserving direct order and raw evidence size.

    Source adjacency is context, not entailment or a semantic score. The caller
    validates canonical heads and edges; this policy performs no IO or inference.
    Existing graph additions beyond k remain outside this bounded selection.
    """
    baseline = hits[:k]
    if k <= 1 or len(baseline) < 2:
        return hits

    def size(hit):
        row = records.get(hit.get("stem"), {})
        return len(hit.get("description", row.get("desc", "")) or "") + len(
            hit.get("prevention", row.get("prevention", "")) or "")

    ceiling = sum(size(hit) for hit in baseline)
    present = {hit.get("stem") for hit in hits}
    for index, anchor in enumerate(baseline[:-1]):
        stem = anchor.get("stem")
        options = [(row["stem"], row) for row in neighbors.get(stem, ())]
        eligible = select_candidates(options, query,
                                     allow_assistant_fallback=allow_assistant_fallback)
        for identity, row in eligible:
            if identity in present:
                continue
            child = {"score": 0.0, "low_confidence": True, "context_of": stem,
                     "via": "source context", "stem": identity,
                     "ntype": row["ntype"], "title": row["title"],
                     "project": row["project"], "episode_project": row["project"],
                     "description": row["desc"], "prevention": row.get("prevention", ""),
                     "recurrence": row.get("recurrence")}
            proposed = (baseline[:index + 1] + [child] + baseline[index + 1:])[:k]
            if sum(size(hit) for hit in proposed) <= ceiling:
                return proposed + hits[k:]
    return hits
