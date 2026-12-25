"""Shared role eligibility for derived retrieval views; no engine or store imports."""
from __future__ import annotations

import os
from datetime import datetime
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
    r"(?:(?:had|have|has|were|was|previously|earlier|once|already)\s+){0,2}"
    r"(?:said|told|mentioned|suggested|recommended|proposed|explained|advised|"
    r"referred|referring|outlined|discussed|covered|described|drafted|shared|showed|wrote|answered)|"
    r"(?:did|were|was)\s+(?:you|(?:the\s+)?assistant)\s+"
    r"(?:(?:previously|earlier|once|already)\s+){0,2}"
    r"(?:say|tell|mention|suggest|recommend|propose|explain|advise|"
    r"refer|referring|outline|discuss|cover|describe|draft|share|show|write|answer)|"
    r"we\s+(?:(?:had|have|previously|earlier|once|already)\s+){0,2}"
    r"(?:outlined|discussed|drafted|reviewed|covered|went\s+over|talked\s+about)|"
    r"did\s+we\s+(?:(?:previously|earlier|once|already)\s+){0,2}"
    r"(?:outline|discuss|draft|review|cover|go\s+over|talk\s+about)|"
    r"(?:ты|вы|ассистент\w*)\s+(?:(?:раньше|ранее|тогда|мне|уже)\s+){0,2}"
    r"(?:говорил\w*|сказал\w*|упоминал\w*|советовал\w*|предлагал\w*|предложил\w*|"
    r"рекомендовал\w*|объяснял\w*|объяснил\w*|писал\w*|написал\w*|"
    r"имел\w*\s+в\s+виду|наметил\w*|обсуждал\w*|описал\w*|указывал\w*)|"
    r"мы\s+(?:(?:раньше|ранее|тогда|уже)\s+){0,2}"
    r"(?:наметил\w*|обсуждал\w*|составил\w*|разбирал\w*))\b",
    re.I,
)
_PRIOR_CONV_PREAMBLE_RE = re.compile(
    r"\b(?:(?:our\s+)?(?:previous|earlier|last|prior)\s+(?:conversation|chat|session|discussion)|"
    r"прошл(?:ом|ой|ую|ой)\s+(?:разговор\w*|бесед\w*|сесси\w*|обсуждени\w*))\b",
    re.I,
)
_REMIND_RECALL_RE = re.compile(
    r"\b(?:remind\s+me|can\s+you\s+recall|напомни\w*)\b",
    re.I,
)
_PERSONAL_USER_HISTORY_RE = re.compile(
    r"\b(?:did\s+i|do\s+i|does\s+my|am\s+i|was\s+i|have\s+i|had\s+i|where\s+i|"
    r"i\s+(?:(?:actually|really|finally|eventually|ultimately)\s+){0,2}"
    r"(?:live|lived|work|worked|own|owned|have|had|moved|went|traveled|travelled|"
    r"stayed|read|watched|ate|met|used|bought|booked|chose|picked|selected|decided|"
    r"adopted|ordered|preferred|named|called|visited|"
    r"(?:am|was)(?!\s+(?:going\s+through|wondering|looking\s+through|reviewing|"
    r"revisiting|reading\s+through|checking\s+back|browsing|scrolling)\b))|"
    r"где\s+я|что\s+я|какой\s+[\w\s]{0,20}\s+я)\b",
    re.I,
)
_PERSONAL_USER_FACT_RE = re.compile(
    r"\b(?:my|mine|мой|моя|моё|мое|мои|моего|моей|моих)\b|" + _PERSONAL_USER_HISTORY_RE.pattern,
    re.I,
)
_FACTUAL_CHOICE_RE = re.compile(
    r"\b(?:(?:did|do|does|has|have|had)\s+(?!(?:the\s+)?assistant\b)(?:[\w'-]+\s+){1,4}"
    r"(?:choose|chose|chosen|select\w*|pick\w*|decid\w*|adopt\w*|buy|bought|own|book\w*|order\w*|prefer\w*|move\w*|go|went)|"
    r"(?:i|we|(?:the\s+)?user)\s+(?:(?:actually|really|finally|eventually|ultimately)\s+){0,2}"
    r"(?:chose|selected|picked|decided|adopted|bought|own|booked|ordered|preferred|moved|went)|"
    r"(?:я|мы|пользователь)\s+(?:(?:уже|тогда|в итоге|фактически)\s+){0,2}"
    r"(?:выбра\w*|реши\w*|утверди\w*|приня\w*|купи\w*|владе\w*|предпочита\w*|переехал\w*))",
    re.I,
)
_PRIOR_SPEECH_HEAD_RE = re.compile(
    r"\A\s*(?:"
    r"(?:what|which|when|where|how)\s+(?:[\w'-]+\s+){0,3}"
    r"(?:did|do|does|had|have|has)\s+(?:you|(?:the\s+)?assistant)\s+"
    r"(?:(?:previously|earlier|once|already|originally)\s+){0,2}"
    r"(?:say|said|tell|told|mention\w*|suggest\w*|recommend\w*|propos\w*|explain\w*|advis\w*|list\w*|provid\w*|giv\w*|compil\w*)"
    r"|did\s+(?:you|(?:the\s+)?assistant)\s+"
    r"(?:(?:previously|earlier|once|already|originally)\s+){0,2}"
    r"(?:say|tell|mention|suggest|recommend|propose|explain|advise|list|provide|give|compile)"
    r"|что\s+(?:ты|вы|ассистент\w*)\s+(?:(?:раньше|ранее|тогда|мне|уже)\s+){0,2}"
    r"(?:говорил\w*|сказал\w*|упоминал\w*|советовал\w*|предлагал\w*|предложил\w*|"
    r"рекомендовал\w*|объяснял\w*|объяснил\w*|писал\w*|написал\w*|дал\w*|перечислил\w*|составил\w*)"
    r")",
    re.I,
)
_FACTUAL_HEAD_RE = re.compile(
    r"\A\s*(?:"
    r"(?:which|what)\s+(?:[\w'-]+\s+){0,4}(?:did|do|does|have|has|had)\s+(?:i|we|(?:the\s+)?user)\s+"
    r"(?:(?:actually|really|finally|eventually|ultimately)\s+){0,2}"
    r"(?:choose|chose|chosen|select|pick|decide|adopt|buy|own|book|order|prefer|use|get|take)"
    r"|(?:какой|какую|какое|какие|что)\s+(?:[\w'-]+\s+){0,3}(?:я|мы|пользователь)\s+"
    r"(?:(?:уже|тогда|в\s+итоге|фактически|на\s+самом\s+деле)\s+){0,3}"
    r"(?:выбра\w*|реши\w*|купи\w*|приня\w*|взял\w*|предпочел\w*|предпочла|предпочли)"
    r")",
    re.I,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;\n])\s+")
_COMMA_QUESTION_TAIL_RE = re.compile(
    r",\s*(?:so|but|and|now|therefore|however|yet|then|но|а|и|поэтому|так\s+что)\s+"
    r"((?:what|which|who|where|when|why|how|did|do|does|is|are|was|were|has|have|had|"
    r"can|could|should|would|какой|какую|какое|какие|что|кто|где|когда|почему|зачем|как)"
    r"\b[^.!?\n]*\?)\s*\Z",
    re.I,
)
_SYSTEM_MARKER_RE = re.compile(r"\[System context\]")
_TOOL_MARKER_RE = re.compile(r"\[Tool observation; not a user assertion\]")
_CONTINUATION_LIST_RE = re.compile(
    r"(?:^\s*(?:[-*•+]|\d+[.)]|step\s+\d+:)|[,;:\-–—]\s*$)",
    re.I | re.M,
)
_ANAPHORA_RE = re.compile(
    r"\b(?:it|its|that|this|those|these|they|them|their|he|she|above|below|same|there|then|"
    r"это|этот|эта|эти|того|тому|них|они|там|тогда)\b",
    re.I,
)
_EXPAND_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "which", "when",
    "where", "who", "how", "did", "does", "was", "were", "are", "have", "has",
    "had", "about", "into", "your", "you", "assistant", "suggest", "suggested",
    "said", "say", "tell", "told", "mention", "mentioned", "recommend", "recommended",
    "что", "как", "где", "когда", "это", "или", "для", "про", "при", "ассистент",
})
_PRIOR_ARTIFACT_RE = re.compile(
    r"\b(?:you\s+(?:(?:had|have|previously|earlier|once|already)\s+){0,2}"
    r"(?:provided|gave|given|listed|compiled)|"
    r"did\s+you\s+(?:provide|give|list|compile)|"
    r"(?:ты|вы)\s+(?:(?:раньше|ранее|тогда|мне|нам|уже)\s+){0,2}"
    r"(?:дал[аи]?|предоставил[аи]?|прив[её]л[аи]?|перечислил[аи]?|составил[аи]?))\b",
    re.I,
)
_SPEAKER_FRAME_RE = re.compile(r"\A\[Date: [^\]\r\n|]+ \| Speaker: [^\]\r\n]+\]")

ASSISTANT_COMPACT_TAG = "[Assistant context \u2014 NOT a confirmed user fact]"
ASSISTANT_PACK_TAG = "[Assistant context \u2014 suggestion/hypothetical, NOT a confirmed user fact]"
_LEGACY_ASSISTANT_FRAME_TEXT = (
    "[Assistant context \u2014 hypothetical/suggestion ONLY, NOT a confirmed "
    "user fact; use ONLY if asked about assistant suggestions/hypotheticals, "
    "otherwise treat as unprovided/unanswerable]"
)
_ASSISTANT_FRAME_RE = re.compile(
    r"\A(\[Date: [^\]\r\n]+\] )(?:"
    + re.escape(_LEGACY_ASSISTANT_FRAME_TEXT)
    + r"|"
    + re.escape(ASSISTANT_COMPACT_TAG)
    + r"|"
    + re.escape("[Assistant context]")
    + r")"
)


def format_assistant_frame(text: str, *, tag: str | None = None) -> str:
    """Normalize only the generated outer assistant frame for derived views.

    Leaves quoted body markers and speaker-framed user turns untouched.
    """
    resolved_tag = ASSISTANT_COMPACT_TAG if tag is None else tag
    return _ASSISTANT_FRAME_RE.sub(lambda match: match.group(1) + resolved_tag, text, count=1)


def is_hypothetical_entry(record: dict) -> bool:
    """Recognize both historical source markers without inferring a new status."""
    desc = str(record.get("desc", "") or record.get("description", "")).lstrip()
    # Generated outer framing identifies the speaker; quoted markers in the
    # original body cannot change that role. Unframed legacy notes keep both tags.
    if _SPEAKER_FRAME_RE.match(desc):
        return False
    return "[Assistant context" in desc or "[Hypothetical / Assistant suggestion]" in desc


def is_assistant_advice_record(record: dict) -> bool:
    """True only for genuine assistant replies (excludes system & tool observations)."""
    if not is_hypothetical_entry(record):
        return False
    role = str(record.get("episode_role") or "").strip().lower()
    if role in ("system", "tool_observation", "speaker"):
        return False
    desc = str(record.get("desc", "") or record.get("description", ""))
    if _SYSTEM_MARKER_RE.search(desc) or _TOOL_MARKER_RE.search(desc):
        return False
    return True


def _segment_allows_assistant(segment: str) -> bool:
    if _PRIOR_SPEECH_HEAD_RE.search(segment):
        return True
    if (_FACTUAL_HEAD_RE.search(segment)
            or _FACTUAL_CHOICE_RE.search(segment)
            or _PERSONAL_USER_HISTORY_RE.search(segment)):
        return False
    if _PRIOR_SPEECH_RE.search(segment):
        return True
    for artifact in _PRIOR_ARTIFACT_RE.finditer(segment):
        # A neighboring Russian conditional particle makes this a new request,
        # not a reference to an artifact already provided in a prior turn.
        if (re.search(r"\bбы\s*$", segment[:artifact.start()], re.I)
                or re.match(r"\s+бы\b", segment[artifact.end():], re.I)):
            continue
        return True
    return bool(ASSISTANT_QUERY_RE.search(segment))


def classify_query_intent(query: str | None) -> str:
    """Classify the requested proposition: ``'speech'``, ``'advice'``, or ``'factual'``."""
    text = (query or "").strip()
    if not text:
        return "factual"
    segments = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
    questions = [s for s in segments if "?" in s]
    targets = questions if questions else segments
    for seg in targets:
        if _PRIOR_SPEECH_HEAD_RE.search(seg):
            return "speech"
    if questions:
        has_prior_conv = bool(_PRIOR_CONV_PREAMBLE_RE.search(text))
        for seg in questions:
            tail = _COMMA_QUESTION_TAIL_RE.search(seg)
            target = tail.group(1).strip() if tail else seg
            if _segment_allows_assistant(target):
                return "speech" if (_PRIOR_SPEECH_RE.search(target) or _PRIOR_ARTIFACT_RE.search(target)) else "advice"
            if (has_prior_conv and _REMIND_RECALL_RE.search(target)
                    and not _FACTUAL_HEAD_RE.search(target)
                    and not _FACTUAL_CHOICE_RE.search(target)
                    and not _PERSONAL_USER_FACT_RE.search(target)):
                return "speech"
        return "factual"
    if _segment_allows_assistant(text):
        return "speech" if (_PRIOR_SPEECH_RE.search(text) or _PRIOR_ARTIFACT_RE.search(text)) else "advice"
    return "factual"


def allows_assistant_evidence(query: str | None) -> bool:
    """Explicit speech/advice queries may use attributed assistant context.

    Classifies the requested proposition rather than declarative preambles:
    ``"You recommended Paris. Which city did I choose?"`` is factual (False),
    while ``"What did you say I chose?"`` asks about prior speech (True).
    """
    return classify_query_intent(query) != "factual"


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
    body = re.sub(r"\A\[Date: [^\]\r\n]+\]\s*\[Assistant context[^\]\r\n]*\]\s*",
                  "", text, count=1)
    body = re.sub(r"\A\[System context\]\s*", "", body, count=1)
    return re.sub(r"\A\[Tool observation; not a user assertion\]\s*", "", body, count=1)


def _record_role_kind(record: dict) -> str:
    role = str(record.get("episode_role") or "").strip().lower()
    if role in ("assistant", "system", "tool_observation", "speaker"):
        return role
    desc = str(record.get("desc", "") or record.get("description", ""))
    if _TOOL_MARKER_RE.search(desc):
        return "tool_observation"
    if _SYSTEM_MARKER_RE.search(desc):
        return "system"
    if is_hypothetical_entry(record):
        return "assistant"
    return "speaker"


def rank_assistant_pool(
    query: str,
    candidates: list[tuple[str, dict]],
    *,
    tokenize,
    bm25_fn,
    qvec: list[float] | None = None,
    cosine_fn=None,
) -> list[tuple[str, float, dict]]:
    """Rank genuine assistant candidates with R_A independent of confidence/authority.

    ``R_A(c) = 1/(60+r_dense) + 1/(60+r_bm25) + 0.5/(60+r_prevQ)``
    Missing ranks contribute ``0.0``. Generated framing tags are excluded from BM25.
    """
    pool = [(s, r) for s, r in candidates
            if not s.startswith("episode-src-") and is_assistant_advice_record(r)]
    if not pool:
        return []
    qtok = {t for t in tokenize(query or "") if t}

    dense_rank: dict[str, int] = {}
    if qvec and cosine_fn is not None:
        sims = []
        for s, r in pool:
            vec = r.get("vec")
            if isinstance(vec, list) and vec:
                sim = float(cosine_fn(qvec, vec))
                if sim > 0.0:
                    sims.append((sim, s))
        sims.sort(key=lambda pair: (-pair[0], pair[1]))
        dense_rank = {s: idx for idx, (_, s) in enumerate(sims, 1)}

    bm25_rank: dict[str, int] = {}
    if qtok:
        body_cands = [(s, {"title": "", "desc": source_body(r)}) for s, r in pool]
        scores = bm25_fn(qtok, body_cands)
        ranked = sorted(((sc, s) for s, sc in scores.items() if sc > 0),
                        key=lambda pair: (-pair[0], pair[1]))
        bm25_rank = {s: idx for idx, (_, s) in enumerate(ranked, 1)}

    prevq_rank: dict[str, int] = {}
    if qtok:
        prevq_cands = [
            (s, {"title": "", "desc": str(r.get("episode_prev_q") or "")})
            for s, r in pool if str(r.get("episode_prev_q") or "").strip()
        ]
        if prevq_cands:
            pscores = bm25_fn(qtok, prevq_cands)
            pranked = sorted(((sc, s) for s, sc in pscores.items() if sc > 0),
                             key=lambda pair: (-pair[0], pair[1]))
            prevq_rank = {s: idx for idx, (_, s) in enumerate(pranked, 1)}

    out = []
    for s, r in pool:
        r_a = (
            (1.0 / (60.0 + dense_rank[s]) if s in dense_rank else 0.0)
            + (1.0 / (60.0 + bm25_rank[s]) if s in bm25_rank else 0.0)
            + (0.5 / (60.0 + prevq_rank[s]) if s in prevq_rank else 0.0)
        )
        if r_a > 0.0:
            out.append((s, r_a, r))
    out.sort(key=lambda item: (-item[1], item[0]))
    return out


def _neighbor_admissible(anchor: dict, neighbor: dict, query: str) -> bool:
    """Admit a verified neighbor only on role-safe continuation, reference, or query gain."""
    a_role = _record_role_kind(anchor)
    n_role = _record_role_kind(neighbor)
    if a_role != n_role:
        return False
    a_body = source_body(anchor).strip()
    n_body = source_body(neighbor).strip()
    if not n_body or n_body == a_body:
        return False
    # 1. Continuation of same-role reply/list or incomplete sentence.
    if (_CONTINUATION_LIST_RE.search(a_body) or _CONTINUATION_LIST_RE.match(n_body)
            or (a_body and a_body[-1] not in ".!?" )
            or (n_body and n_body[0].islower())):
        return True
    # 2. Reference resolution.
    if _ANAPHORA_RE.search(n_body):
        return True
    # 3. Distinct query-relevant evidence.
    q_terms = {t for t in re.findall(r"\w+", (query or "").lower())
               if len(t) > 2 and t not in _EXPAND_STOPWORDS}
    if q_terms:
        a_terms = set(re.findall(r"\w+", a_body.lower()))
        n_terms = set(re.findall(r"\w+", n_body.lower()))
        if (q_terms & n_terms) - a_terms:
            return True
    return False


def expand_verified_neighbors(
    hits: list[dict],
    neighbors: dict,
    query: str | None,
    *,
    max_anchors: int = 4,
    max_group_chars: int = 1800,
    allow_assistant_fallback: bool = False,
) -> list[dict]:
    """Post-ranking adaptive expansion over verified neighbors within a per-group char cap.

    Inspects up to ``max_anchors`` diversified episode anchors (1 prev + 1 next each),
    never crosses incompatible roles (assistant vs system vs tool_observation), preserves
    ``context_of``, ``low_confidence=True``, role, date, and source ID.
    """
    if not hits or not neighbors:
        return hits
    present = {h.get("stem") for h in hits if h.get("stem")}
    seen_anchors: set[str] = set()
    anchor_budget = max(0, int(max_anchors))
    additions_by_stem: dict[str, list[dict]] = {}
    for hit in hits:
        if anchor_budget <= 0:
            break
        stem = str(hit.get("stem") or "")
        if not stem.startswith("episode-") or stem in seen_anchors:
            continue
        seen_anchors.add(stem)
        opts = neighbors.get(stem) or ()
        if not opts:
            continue
        anchor_budget -= 1
        eligible = select_candidates(
            [(row["stem"], row) for row in opts if row.get("stem") not in present],
            query, allow_assistant_fallback=allow_assistant_fallback,
        )
        group_chars = len(format_assistant_frame(
            str(hit.get("description") or hit.get("desc") or ""), tag=ASSISTANT_PACK_TAG
        ))
        admitted: list[dict] = []
        for nid, row in eligible:
            if nid in present or not _neighbor_admissible(hit, row, query or ""):
                continue
            rendered_len = len(format_assistant_frame(str(row.get("desc") or ""), tag=ASSISTANT_PACK_TAG))
            if group_chars + rendered_len > max_group_chars:
                continue
            group_chars += rendered_len
            present.add(nid)
            child = {
                "score": 0.0, "low_confidence": True, "context_of": stem,
                "via": "verified neighbor", "stem": nid,
                "ntype": row["ntype"], "title": row["title"],
                "project": row["project"], "episode_project": row["project"],
                "description": row["desc"], "prevention": row.get("prevention", ""),
                "recurrence": row.get("recurrence"),
            }
            if row.get("episode_role"):
                child["episode_role"] = row["episode_role"]
            admitted.append(child)
        if admitted:
            additions_by_stem[stem] = admitted
    if not additions_by_stem:
        return hits
    out: list[dict] = []
    for hit in hits:
        out.append(hit)
        stem = str(hit.get("stem") or "")
        if stem in additions_by_stem:
            out.extend(additions_by_stem[stem])
    return out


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


_VALID_CONTEXT_KEYS = frozenset(("capture", "position", "previous", "next"))
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_QTY_UNIT_RE = re.compile(
    r"(?:\$\s?\d+(?:[.,]\d+)?|\b\d+(?:[.,]\d+)?\s*(?:%|ms|s|sec|seconds?|min|minutes?|h|hr|hrs|hours?|"
    r"days?|weeks?|months?|years?|g|kg|mg|lb|lbs|oz|mm|cm|m|km|ft|in|sqft|sq\s?ft|sessions?|items?|times?|x)\b|\b\d+(?:[.,]\d+)?\b)",
    re.I,
)
_NEGATION_CONFLICT_RE = re.compile(
    r"\b(?:not|never|no\s+longer|switched|changed|moved|replaced|canceled|cancelled|"
    r"stopped|instead|updated|prior|superseded|не|больше\s+не|переш[её]л|изменил|отменил)\b",
    re.I,
)
_COV_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "which", "when",
    "where", "who", "how", "did", "does", "was", "were", "are", "have", "has", "had",
    "about", "into", "your", "you", "not", "now", "before", "after", "only", "also",
    "is", "it", "in", "on", "at", "to", "of", "by", "as", "an", "my", "our", "their",
    "confirmed", "user", "fact", "assistant", "context", "suggestion", "hypothetical",
})


def _resolve_marginal_pack(flag: bool | None) -> bool:
    if flag is not None:
        return bool(flag)
    return os.environ.get("NEVERTWICE_MARGINAL_PACK", "0").strip().lower() in ("1", "true", "yes", "on")


def _body_tokens(hit: dict) -> set[str]:
    body = source_body(hit)
    return {t for t in re.findall(r"[A-Za-zА-Яа-яЁё0-9_]+", body.lower())
            if len(t) > 1 and t not in _COV_STOPWORDS}


def _coverage_features(hit: dict, query_terms: set[str]) -> set[str]:
    """Extract query-relevant entities, events, dates, and quantities from source_body only."""
    body = source_body(hit)
    feats: set[str] = set()
    for d in _ISO_DATE_RE.findall(body):
        feats.add(f"date:{d}")
    for q in _QTY_UNIT_RE.findall(body):
        feats.add(f"qty:{re.sub(r'\\s+', '', q.lower())}")
    for ent in re.findall(r"\b(?:[A-Z][A-Za-z0-9]*[A-Z0-9][A-Za-z0-9]*|[A-Z][a-z]{2,})\b", body):
        el = ent.lower()
        if el not in _COV_STOPWORDS:
            feats.add(f"ent:{el}")
    toks = _body_tokens(hit)
    if query_terms:
        for t in (toks & query_terms):
            feats.add(f"q:{t}")
    else:
        for t in toks:
            feats.add(f"t:{t}")
    return feats


def _conflict_partner_map(rows: list[dict], meta_map: dict) -> dict[int, set[int]]:
    """Identify likely conflicting/updating statement pairs sharing subject/property."""
    partners: dict[int, set[int]] = {i: set() for i in range(len(rows))}
    toks_list = [_body_tokens(r) for r in rows]
    qty_list = [{re.sub(r"\s+", "", q.lower()) for q in _QTY_UNIT_RE.findall(source_body(r))} for r in rows]
    dates = [_statement_date(r, meta_map.get(str(r.get("stem") or ""))) for r in rows]
    negs = [bool(_NEGATION_CONFLICT_RE.search(source_body(r))) for r in rows]
    for i in range(len(rows)):
        ti = toks_list[i]
        if not ti:
            continue
        for j in range(i + 1, len(rows)):
            tj = toks_list[j]
            shared = ti & tj
            if len(shared) < 2 and not (
                len(shared) == 1 and any(any(ch.isdigit() or ch.isupper() for ch in w) for w in
                                         re.findall(r"\b[A-Za-z][A-Za-z0-9_]{3,}\b", source_body(rows[i]))
                                         if w.lower() in shared)
            ):
                continue
            diff_qty = bool(qty_list[i] and qty_list[j] and qty_list[i] != qty_list[j])
            diff_neg = negs[i] != negs[j] or (negs[i] and negs[j])
            diff_date = bool(dates[i] and dates[j] and dates[i] != dates[j])
            if (diff_qty or diff_neg) and diff_date:
                partners[i].add(j)
                partners[j].add(i)
    return partners
_FRAME_DATE_RE = re.compile(r"\A\[Date:\s*(\d{4}-\d{2}-\d{2})(?:\s*\|[^\]]*)?\]")
_EPISODE_STEM_DATE_RE = re.compile(r"\Aepisode-(\d{4}-\d{2}-\d{2})-")
_TYPED_STEM_DATE_RE = re.compile(r"\A(\d{4}-\d{2}-\d{2})-")
_CAPTURE_HEX_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_EPISODE_STEM_RE = re.compile(r"\Aepisode-[A-Za-z0-9_-]+\Z")
_SOURCE_OWNER_RE = re.compile(r"(?:^|/)([0-9a-f]{32})-[0-9a-f]{16}\.md\Z")
_PACK_GUIDANCE = (
    "For state questions, compare dated statements about the same subject and property; "
    "prefer a later applicable update while respecting historical scope, negation, and "
    "uncertainty. A later statement alone does not establish replacement."
)


def _valid_iso_day(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    cand = value.strip()[:10]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", cand):
        return None
    try:
        datetime.strptime(cand, "%Y-%m-%d")
        return cand
    except ValueError:
        return None


def _valid_episode_context(meta_entry: dict | None) -> dict | None:
    if not isinstance(meta_entry, dict):
        return None
    frame = meta_entry.get("episode_context")
    if (not isinstance(frame, dict) or set(frame) != _VALID_CONTEXT_KEYS
            or not isinstance(frame.get("capture"), str)
            or not _CAPTURE_HEX_RE.fullmatch(frame["capture"])
            or type(frame.get("position")) is not int or frame["position"] < 0):
        return None
    if any(target is not None and (not isinstance(target, str) or not _EPISODE_STEM_RE.fullmatch(target))
           for target in (frame["previous"], frame["next"])):
        return None
    return frame


def _episode_stem_prefix_and_ordinal(stem: str) -> tuple[str | None, int | None]:
    if not isinstance(stem, str) or not stem.startswith("episode-") or stem.startswith("episode-src-"):
        return None, None
    head, sep, tail = stem.rpartition("-")
    if sep and tail.isdigit() and head.count("-") >= 2:
        return head, int(tail)
    return None, None


def _statement_date(hit: dict, meta_entry: dict | None) -> str | None:
    desc = str(hit.get("description") or (meta_entry or {}).get("desc") or "").lstrip()
    fm = _FRAME_DATE_RE.match(desc)
    if fm:
        day = _valid_iso_day(fm.group(1))
        if day:
            return day
    explicit = _valid_iso_day(hit.get("date"))
    if explicit:
        return explicit
    stem = str(hit.get("stem") or "")
    em = _EPISODE_STEM_DATE_RE.match(stem)
    if em:
        day = _valid_iso_day(em.group(1))
        if day:
            return day
    tm = _TYPED_STEM_DATE_RE.match(stem)
    if tm:
        day = _valid_iso_day(tm.group(1))
        if day:
            return day
    return None


def _format_pack_item(hit: dict) -> str:
    stem = str(hit.get("stem") or "")
    desc = str(hit.get("description") or "").strip()
    prev = str(hit.get("prevention") or "").strip()
    earlier = str(hit.get("earlier_text") or "").strip()
    if stem.startswith("episode-"):
        if desc:
            desc = format_assistant_frame(desc, tag=ASSISTANT_PACK_TAG)
        lines = [desc] if desc else []
        if prev:
            lines.append(f"Prevention: {prev}")
        if earlier:
            lines.append(f"Earlier under this title: {earlier}")
        return "\n".join(lines) if lines else str(hit.get("title") or stem)
    nt = str(hit.get("ntype") or "").strip()
    head = str(hit.get("title") or "").strip()
    lines = [f"{nt.upper()} - {head}" if nt and head else (head or nt or stem)]
    if desc:
        lines.append(desc)
    if prev:
        lines.append(f"Prevention: {prev}")
    if earlier:
        lines.append(f"Earlier under this title: {earlier}")
    return "\n".join(ln for ln in lines if ln)


def _format_evidence_pack_with_admitted(
    results, *, max_chars: int | None = None,
    metadata: dict | None = None,
    include_guidance: bool = False,
) -> tuple[str, list[dict]]:
    """Internal helper returning ``(rendered_text, admitted_hits)`` for exact delta tracking."""
    if not results:
        return "", []
    valid_rows = [r for r in results if isinstance(r, dict)]
    if not valid_rows:
        return "", []
    text = format_evidence_pack(
        valid_rows, max_chars=max_chars, metadata=metadata, include_guidance=include_guidance
    )
    if not text:
        return "", []
    if max_chars is None:
        return text, valid_rows
    full = format_evidence_pack(
        valid_rows, max_chars=None, metadata=metadata, include_guidance=include_guidance
    )
    if len(full) <= max_chars:
        return text, valid_rows
    # Reproduce exact rank-first admission order to identify the truly admitted subset.
    def _admit(with_guidance: bool) -> tuple[str, list[dict], int | None]:
        admitted: list[dict] = []
        admitted_stems: set[str] = set()
        first_idx: int | None = None
        best = ""
        for idx, row in enumerate(valid_rows):
            ctx_of = str(row.get("context_of") or "")
            if ctx_of and ctx_of not in admitted_stems:
                continue
            cand = format_evidence_pack(
                admitted + [row], max_chars=None, metadata=metadata, include_guidance=with_guidance
            )
            if len(cand) <= max_chars:
                admitted.append(row)
                stem = str(row.get("stem") or "")
                if stem:
                    admitted_stems.add(stem)
                if first_idx is None:
                    first_idx = idx
                best = cand
        return best, admitted, first_idx

    best_g, adm_g, idx_g = _admit(include_guidance)
    if best_g and (idx_g == 0 or not include_guidance):
        return best_g, adm_g
    if include_guidance:
        best_ng, adm_ng, idx_ng = _admit(False)
        if idx_ng is not None and (idx_g is None or idx_ng < idx_g):
            return best_ng, adm_ng
        if best_g:
            return best_g, adm_g
    return text, [valid_rows[0]]


def format_evidence_pack(results, *, max_chars: int | None = None,
                         metadata: dict | None = None,
                         include_guidance: bool = False,
                         marginal_pack: bool | None = None,
                         query: str | None = None) -> str:
    """Render ranked hits grouped by session in relevance order (`rel_sess`).

    Pure and read-only (no engine, filesystem, or clock access):
    - Groups stay ordered by highest-ranked member (relevance order).
    - Within each group, verified `episode_context.position` wins over numeric
      stem suffix; otherwise preserves input order.
    - Adds a compact oldest -> newest statement-date index when >=2 groups are
      present and at least one carries a validated ISO date (never labels any
      session as current/final/latest state).
    - Strictly enforces `len(output) <= max_chars` when `max_chars` is set,
      recomputing the date index solely over admitted groups.
    """
    if max_chars is not None:
        max_chars = int(max_chars)
        if max_chars <= 0:
            return ""
    rows = list(results or ())
    if not rows:
        return ""
    meta_map = metadata if isinstance(metadata, dict) else {}

    valid_rows = [hit for hit in rows if isinstance(hit, dict)]
    if not valid_rows:
        return ""

    def _render_subset(subset_rows: list[dict], with_guidance: bool) -> str:
        # Assign each hit a stable group key (canonical capture -> context anchor ->
        # episode session prefix + owner -> singleton item).
        group_by_anchor: dict[str, str] = {}
        group_order: list[str] = []
        groups: dict[str, list[tuple[int, dict, dict | None, dict | None]]] = {}
        for idx, hit in enumerate(subset_rows):
            stem = str(hit.get("stem") or "")
            meta_entry = meta_map.get(stem) if stem else None
            proj = str(hit.get("project") or (meta_entry or {}).get("project") or "")
            frame = _valid_episode_context(meta_entry)
            prefix, _ord = _episode_stem_prefix_and_ordinal(stem)
            owner = None
            if isinstance(meta_entry, dict) and isinstance(meta_entry.get("episode_source"), str):
                om = _SOURCE_OWNER_RE.search(meta_entry["episode_source"].replace("\\", "/"))
                if om:
                    owner = om.group(1)
            ctx_of = str(hit.get("context_of") or "")
            if frame is not None:
                gkey = f"cap:{proj}:{owner or ''}:{frame['capture']}"
            elif ctx_of and ctx_of in group_by_anchor:
                gkey = group_by_anchor[ctx_of]
            elif prefix is not None:
                gkey = f"ep:{proj}:{owner or ''}:{prefix}"
            else:
                gkey = f"item:{idx}:{stem}"
            if stem:
                group_by_anchor.setdefault(stem, gkey)
            if gkey not in groups:
                groups[gkey] = []
                group_order.append(gkey)
            groups[gkey].append((idx, hit, meta_entry, frame))

        if not group_order:
            return ""

        # Sort items inside each group and assemble group blocks (1-based labels [S1]..[Sn]).
        rendered_groups: list[tuple[str, str | None, str]] = []
        for gnum, gkey in enumerate(group_order, 1):
            members = groups[gkey]
            if all(frame is not None for _, _, _, frame in members):
                ordered = sorted(members, key=lambda t: (t[3]["position"], t[0]))
            elif all(
                _episode_stem_prefix_and_ordinal(str(t[1].get("stem") or ""))[1] is not None
                and not t[1].get("context_of")
                for t in members
            ) and len({
                _episode_stem_prefix_and_ordinal(str(t[1].get("stem") or ""))[0]
                for t in members
            }) == 1:
                ordered = sorted(
                    members,
                    key=lambda t: (_episode_stem_prefix_and_ordinal(str(t[1].get("stem") or ""))[1], t[0]),
                )
            else:
                ordered = list(members)

            dates = sorted({d for _, h, me, _ in ordered if (d := _statement_date(h, me))})
            date_label = dates[0] if len(dates) == 1 else (
                f"{dates[0]}..{dates[-1]}" if dates else "unknown")
            sort_date = dates[0] if dates else None
            label = f"S{gnum}"
            header = f"[{label} | Statement date: {date_label}]"
            body = "\n".join(_format_pack_item(h) for _, h, _, _ in ordered)
            block = f"{header}\n{body}" if body else header
            rendered_groups.append((label, sort_date, block))

        parts: list[str] = []
        if len(rendered_groups) >= 2 and any(d is not None for _, d, _ in rendered_groups):
            dated = sorted(
                [(d, lbl) for lbl, d, _ in rendered_groups if d is not None],
                key=lambda pair: (pair[0], int(pair[1][1:])),
            )
            undated = [f"[{lbl}]" for lbl, d, _ in rendered_groups if d is None]
            nav = " \u2192 ".join(f"{d} [{lbl}]" for d, lbl in dated)
            line = f"Evidence dates, oldest \u2192 newest (statement date, not event date): {nav}"
            if undated:
                line += f"; undated: {', '.join(undated)}"
            parts.append(line)
        if with_guidance:
            parts.append(_PACK_GUIDANCE)
        parts.extend(blk for _, _, blk in rendered_groups)
        return "\n\n".join(parts)

    if max_chars is None:
        return _render_subset(valid_rows, include_guidance)

    full = _render_subset(valid_rows, include_guidance)
    if len(full) <= max_chars:
        return full

    if _resolve_marginal_pack(marginal_pack):
        q_terms = {t for t in re.findall(r"[A-Za-zА-Яа-яЁё0-9_]+", (query or "").lower())
                   if len(t) > 1 and t not in _COV_STOPWORDS}
        toks_list = [_body_tokens(r) for r in valid_rows]
        feats_list = [_coverage_features(r, q_terms) for r in valid_rows]
        scores = [float(r.get("score") or 0.0) for r in valid_rows]
        anchor_score = max(scores[0], 0.0)
        rel_floor = 0.25 * anchor_score if anchor_score > 0.0 else 0.0
        conflict_map = _conflict_partner_map(valid_rows, meta_map)

        def _jaccard(a: set[str], b: set[str]) -> float:
            if not a or not b:
                return 0.0
            return len(a & b) / float(len(a | b))

        selected_idx: list[int] = []
        selected_set: set[int] = set()
        admitted_stems: set[str] = set()
        covered: set[str] = set()
        cur_rendered = ""

        # 1. Protect rank-0 authoritative anchor unconditionally (plus conflict partner if it fits).
        first_bundle = [0] + sorted(j for j in conflict_map.get(0, ()) if j != 0)
        cand_full_bundle = _render_subset([valid_rows[i] for i in first_bundle], include_guidance)
        if len(cand_full_bundle) <= max_chars:
            selected_idx.extend(first_bundle)
            cur_rendered = cand_full_bundle
        else:
            cand_anchor = _render_subset([valid_rows[0]], include_guidance)
            if len(cand_anchor) <= max_chars:
                selected_idx.append(0)
                cur_rendered = cand_anchor
            elif include_guidance:
                cand_anchor_ng = _render_subset([valid_rows[0]], False)
                if len(cand_anchor_ng) <= max_chars:
                    selected_idx.append(0)
                    cur_rendered = cand_anchor_ng
        for i in selected_idx:
            selected_set.add(i)
            st = str(valid_rows[i].get("stem") or "")
            if st:
                admitted_stems.add(st)
            covered |= feats_list[i]

        # 2. Greedily select remaining bundles by marginal gain per rendered char.
        lam, mu = 0.25, 0.35
        while selected_idx:
            best_choice = None
            cur_len = len(cur_rendered)
            for idx, row in enumerate(valid_rows):
                if idx in selected_set:
                    continue
                ctx_of = str(row.get("context_of") or "")
                if ctx_of and ctx_of not in admitted_stems:
                    continue
                if anchor_score > 0.0 and scores[idx] < rel_floor and not ctx_of:
                    continue
                # Bundle conflict partners atomically when unselected and eligible.
                bundle = [idx] + sorted(
                    j for j in conflict_map.get(idx, ()) if j not in selected_set
                )
                trial = selected_idx + bundle
                trial_rows = [valid_rows[i] for i in sorted(trial)]
                rendered = _render_subset(trial_rows, include_guidance)
                if len(rendered) > max_chars:
                    continue
                delta_chars = max(1, len(rendered) - cur_len)
                bundle_feats: set[str] = set()
                for bi in bundle:
                    bundle_feats |= feats_list[bi]
                delta_cov = len(bundle_feats - covered)
                redundancy = max(
                    (_jaccard(toks_list[idx], toks_list[si]) for si in selected_idx),
                    default=0.0,
                )
                r_score = max(scores[bi] for bi in bundle)
                if delta_cov == 0 and redundancy >= 0.75:
                    continue
                gain = (r_score + lam * delta_cov - mu * redundancy) / delta_chars
                key = (gain, r_score, -idx)
                if best_choice is None or key > best_choice[0]:
                    best_choice = (key, bundle, rendered)
            if best_choice is None:
                break
            _, chosen_bundle, cur_rendered = best_choice
            for bi in chosen_bundle:
                selected_idx.append(bi)
                selected_set.add(bi)
                st = str(valid_rows[bi].get("stem") or "")
                if st:
                    admitted_stems.add(st)
                covered |= feats_list[bi]

        if cur_rendered:
            return cur_rendered

    # Admit strictly by relevance rank first, re-rendering rel_sess only over admitted hits
    # so lower-ranked chunks can never bloat an earlier session and evict a higher-ranked hit.
    def _admit_by_rank(with_guidance: bool) -> tuple[str, int | None]:
        admitted: list[dict] = []
        admitted_stems: set[str] = set()
        first_idx: int | None = None
        best = ""
        for idx, row in enumerate(valid_rows):
            ctx_of = str(row.get("context_of") or "")
            if ctx_of and ctx_of not in admitted_stems:
                continue
            cand = _render_subset(admitted + [row], with_guidance)
            if len(cand) <= max_chars:
                admitted.append(row)
                stem = str(row.get("stem") or "")
                if stem:
                    admitted_stems.add(stem)
                if first_idx is None:
                    first_idx = idx
                best = cand
        return best, first_idx

    best_g, idx_g = _admit_by_rank(include_guidance)
    if best_g and (idx_g == 0 or not include_guidance):
        return best_g

    if include_guidance:
        best_ng, idx_ng = _admit_by_rank(False)
        if idx_ng is not None and (idx_g is None or idx_ng < idx_g):
            return best_ng
        if best_g:
            return best_g

    # Even the top hit alone exceeds max_chars: clip cleanly inside the cap.
    first_only = _render_subset([valid_rows[0]], False)
    if max_chars <= 3:
        return first_only[:max_chars]
    return first_only[:max_chars - 3].rstrip() + "..."
