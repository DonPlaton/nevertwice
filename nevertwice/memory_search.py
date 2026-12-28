#!/usr/bin/env python3
"""On-demand search over the memory vault - the recall tool ANY agent can shell
out to mid-task (audit C3). Read-only; never touches the write pipeline.

    python memory_search.py "gpu memory leak"               # all projects, with facts
    python memory_search.py "beam search" myproject         # one project
    python memory_search.py "race condition" --k=15         # more hits
    python memory_search.py "cuda oom" --expand             # + linked sibling notes
    python memory_search.py "cuda oom" --json               # machine-readable (for agents)
    python memory_search.py "cuda oom" --brief              # titles only

Works even with the GPU fully busy: if Ollama can't embed the query it falls
back to lexical token overlap over the cached note text (audit H5).
"""
import json
import math
import os
import re
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, str(Path(__file__).parent))
try:
    from . import memory_hook as m
    from . import evidence as _evidence
    from . import reranker_ce as _ce  # opt-in trained cross-encoder (lazy heavy deps)
    from . import temporal as _temporal
except ImportError:                 # run as a script, not as a package
    import memory_hook as m
    import evidence as _evidence
    import reranker_ce as _ce       # opt-in trained cross-encoder (lazy heavy deps)
    import temporal as _temporal

# Adaptive abstention lives in the core (memory_hook._low_confidence) so the CLI and the
# SessionStart/per-prompt hook gate identically (DRY). CONFIDENT_SIM kept as the absolute-floor
# alias for back-compat; the relative margin is NEVERTWICE_CONFIDENT_MARGIN.


def __getattr__(name):
    """`ICON`, `CONFIDENT_SIM` and `_low_confidence` are the ENGINE's, resolved on each access.

    They were captured at import under the comment above, which promises the CLI and the
    hook "gate identically (DRY)". A snapshot is the opposite of DRY: the moment anything
    rebinds the engine's floor or its gate - an env re-read, a sandbox rebase, a caller
    tightening abstention - this module kept gating by whatever it happened to import with,
    and nothing said so. A module-level __getattr__ (PEP 562) keeps both public names and
    reads them live. It fires only for attribute access on the MODULE, so every use inside
    this file goes through `m.` explicitly.
    """
    if name == "ICON":                 # the one type→icon map write_typed_note stamps
        return m.TYPE_ICON
    if name == "CONFIDENT_SIM":
        return m.RETRIEVAL_SIM_FLOOR
    if name == "_low_confidence":
        return m._low_confidence
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Historical private names remain available; the policy is shared with hook retrieval.
_HYPOTHETICAL_QUERY_RE = _evidence.ASSISTANT_QUERY_RE
_is_hypothetical_entry = _evidence.is_hypothetical_entry


def _query_tokens(query: str) -> set:
    """Return the query's normalized lexical tokens without domain-specific synonym injection."""
    return set(m._tokens(query))


def _linked(stem: str, ntype: str, limit: int = 6) -> list[str]:
    """Sibling/linked notes of a hit - makes the wikilink graph usable from
    recall, not just Obsidian's graph view (audit H4). Delegates to the hook's
    _note_links so --expand and retrieval's multi-hop expansion read the SAME
    edges (the line-for-line local copy had started to drift, review 2026-08)."""
    return m._note_links(stem, ntype)[:limit]


def _as_result(h: dict, low: bool, record: dict) -> dict:
    """Keep the index score while serving the current eligible cache payload."""
    return {"score": h.get("score", 0.0), "ntype": record.get("ntype"),
            "project": record.get("project"), "title": record.get("title"),
            "stem": h.get("stem"), "description": record.get("desc", ""),
            "prevention": record.get("prevention", ""),
            "low_confidence": bool(low or _evidence.is_hypothetical_entry(record))}


def _ep_sess_key(stem: str) -> str | None:
    """Session-grouping key for an episode stem, excluding `episode-src-*` fragments."""
    if not isinstance(stem, str) or not stem.startswith("episode-") or stem.startswith("episode-src-"):
        return None
    head, sep, tail = stem.rpartition("-")
    if sep and tail.isdigit() and head.count("-") >= 2:
        return head
    return None


def _lex_overlap(qtok: set, r: dict, s: str) -> float:
    """Token-overlap lexical score (title+desc+prevention+stem) plus the recurrence
    prior, or 0.0 when no query term matches. One source for the lexical-fallback
    formula that three recall paths share (launch-round dedup)."""
    toks = m._tokens(f"{r.get('title','')} {r.get('desc','')} {r.get('prevention','')} {s}")
    ov = len(qtok & toks)
    return (ov / ((len(qtok) ** 0.5) or 1.0) + m._recur_boost(r)) if ov else 0.0


def _bm25_ranked(qtok: set, pool: list[tuple[str, dict]],
                 *, score_pool: list[tuple[str, dict]] | None = None) -> list[tuple[float, str, dict]]:
    """IDF-weighted BM25 ranking with deterministic stem tie-break and recurrence prior."""
    if not qtok or not pool:
        return []
    bm25 = m._bm25_scores(qtok, pool if score_pool is None else score_pool)
    scored = []
    for s, r in pool:
        sc = bm25.get(s, 0.0)
        if sc > 0:
            scored.append((sc + m._recur_boost(r), s, r))
    scored.sort(key=lambda x: (-x[0], x[1]))   # stem tie-break: stable across hash seeds
    return scored


def _lexical_only(query: str, project: str | None, k: int, cache: dict,
                  *, excluded_count: int = 0) -> list[dict]:
    """Pure lexical recall for a store with no usable embeddings (#32) - so a user
    who never ran an embedder (no Ollama, no cloud key) still gets recall instead of
    nothing. Prefers the SQLite FTS5 index (bm25, scales, indexes text-only notes);
    falls back to IDF-weighted BM25 over the cached note text when FTS is unavailable.
    Always flagged low_confidence - lexical is a weaker signal than confident semantic."""
    eligible_items = [(s, r) for s, r in cache.items()
                      if isinstance(r, dict) and (not project or r.get("project") == project)]
    qtok = _query_tokens(query)
    try:
        idx = m._scale_index()
        if idx:
            # Rejected assistant rows must not consume the requested result count.
            # The cache is the index's authority and already holds the eligible scope.
            hits, mode = idx.search(query, project or None, k + excluded_count)
            if hits and "lexical" in mode:
                out = [_as_result(h, True, cache[h["stem"]])
                       for h in hits if h.get("stem") in cache][:k]
                if out and any(h["score"] <= 0 for h in out):
                    if all(h["score"] <= 0 for h in out):
                        # Tiny-corpus SQLite bm25() can yield <= 0 for every hit; fall back
                        # to full-corpus BM25 so score families never mix and LIMIT cannot drop hits.
                        scored = _bm25_ranked(qtok, eligible_items) if qtok else []
                        if scored:
                            return [{"score": round(sc, 3), "ntype": r.get("ntype"),
                                     "project": r.get("project"), "title": r.get("title"),
                                     "stem": s, "description": r.get("desc", ""),
                                     "prevention": r.get("prevention", ""),
                                     "low_confidence": True}
                                    for sc, s, r in scored[:k]]
                        for h in out:
                            h["score"] = 0.001
                    else:
                        # Only tail hits rounded to <= 0: floor strictly below the smallest
                        # positive FTS score so monotonic order holds without creating ties.
                        pos = [h["score"] for h in out if h["score"] > 0]
                        half = round(min(pos) / 2.0, 6) or (min(pos) / 2.0)
                        floor = min(0.001, half)
                        for h in out:
                            if h["score"] <= 0:
                                h["score"] = floor
                if out:
                    return out
    except Exception:
        pass
    if not qtok:
        return []
    scored = _bm25_ranked(qtok, eligible_items)
    return [{"score": round(sc, 3), "ntype": r.get("ntype"), "project": r.get("project"),
             "title": r.get("title"), "stem": s, "description": r.get("desc", ""),
             "prevention": r.get("prevention", ""), "low_confidence": True}
            for sc, s, r in scored[:k]]


#: Running counters of this process's searches, read as deltas by a caller around its own calls
#: (`api.recall_stats()`; PREREG-V3 TB3(e)). `api.recall()` drops the mode string, so without them
#: nothing outside the process could tell a read the vectors ranked from one served by word matching.
#: `recall_degraded`: a transport or configuration failure - the store holds notes for the filter but
#: the vectors did not rank them: embedder unreachable, query embed failed, vectors from another
#: embedder, or notes stored without vectors (their embed failed at write time).
#: `recall_empty_store`: the store holds no notes for the filter at all - what an extractor that wrote
#: nothing leaves behind. That is the product's own outcome, not a failure, and it is counted apart so
#: that a benchmark never treats "we stored nothing" as a transport incident (the auditor's TB3(e)
#: ruling: an empty store answers with what it has and counts toward the writer-yield figure, K76).
#: A low-confidence result is neither: the vectors ran and abstained.
#: `xrerank_calls` / `rerank_calls`: reorders by the trained cross-encoder / the cloud reranker.
SEARCH_STATS = {"searches": 0, "recall_degraded": 0, "recall_empty_store": 0,
                "xrerank_calls": 0, "xrerank_fallbacks": 0, "rerank_calls": 0}


def _diversify_episodes(hits: list[dict], limit: int) -> list[dict]:
    """Take at most one episode per session in rank order first, then fill from overflow."""
    prim: list[dict] = []
    over: list[dict] = []
    seen_sess: set[str] = set()
    for h in hits:
        sk = _ep_sess_key(h.get("stem", ""))
        if sk is not None:
            if sk in seen_sess:
                over.append(h)
                continue
            seen_sess.add(sk)
        prim.append(h)
    return (prim + over)[:limit]


def _resolve_diversify(diversify: bool | None, k: int, rerank: bool, xrerank: bool) -> bool:
    """Resolve per-session episode diversification.

    Explicit ``diversify`` or ``NEVERTWICE_SESSION_DIVERSIFY`` (1/0) always wins.
    ``auto`` defaults to ``True`` across budgets and reranker modes (V2 2x2 R2
    ablation: ``xr1_dv1`` achieved ``LB95 > 0`` on Coding tight/wide MRR and tight
    In-Pack over ``xr0_dv0`` / ``xr1_dv0`` with zero regressions).
    """
    if diversify is not None:
        return bool(diversify)
    raw = os.environ.get("NEVERTWICE_SESSION_DIVERSIFY", "auto").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def _resolve_expand_neighbors(expand_neighbors: bool | None) -> bool:
    """Resolve post-ranking adaptive verified neighbor expansion (A3.2).

    Explicit ``expand_neighbors`` wins; else ``NEVERTWICE_ADAPTIVE_EXPAND`` (1/0/auto).
    Defaults to ``False`` to preserve existing ``complete_context`` / ``k=1`` no-IO
    contracts (see ``tests/_test_episode_context_delivery.py`` and
    ``tests/_test_search_fallback_and_tokens.py``). Pass ``expand_neighbors=True`` or
    set ``NEVERTWICE_ADAPTIVE_EXPAND=1`` to enable adaptive expansion.
    """
    if expand_neighbors is not None:
        return bool(expand_neighbors)
    raw = os.environ.get("NEVERTWICE_ADAPTIVE_EXPAND", "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _resolve_two_pool(two_pool: bool | None) -> bool:
    """Resolve two-pool assistant retrieval (A3.3).

    Explicit ``two_pool`` wins; else ``NEVERTWICE_TWO_POOL`` (1/0).
    Defaults to ``True`` (explicit ``0``/``false``/``no``/``off`` opts out).
    """
    if two_pool is not None:
        return bool(two_pool)
    raw = os.environ.get("NEVERTWICE_TWO_POOL", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _resolve_temporal_parse(temporal_parse: bool | None) -> bool:
    """Resolve read-time temporal query parsing (D4).

    Experimental opt-in (defaults to ``False`` in ``3.3.0`` pending standalone ``4.0.0``
    confirmation); set ``NEVERTWICE_TEMPORAL_PARSE=1`` to enable.
    """
    if temporal_parse is not None:
        return bool(temporal_parse)
    raw = os.environ.get("NEVERTWICE_TEMPORAL_PARSE", "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _resolve_rare_bridge(rare_bridge: bool | None) -> bool:
    """Resolve guarded 1-hop rare-term bridge (D5).

    Experimental opt-in (defaults to ``False`` in ``3.3.0`` pending standalone ``4.0.0``
    confirmation); set ``NEVERTWICE_RARE_BRIDGE=1`` to enable.
    """
    if rare_bridge is not None:
        return bool(rare_bridge)
    raw = os.environ.get("NEVERTWICE_RARE_BRIDGE", "0").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _entity_tokens(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"\b(?:[A-Z][A-Za-z0-9]*[A-Z0-9][A-Za-z0-9]*|[A-Z][a-z]{2,})\b", text or "")
            if w.lower() not in {"the", "and", "for", "with", "this", "that", "what", "when", "where", "how"}}


def _guarded_rare_bridge(
    results: list[dict],
    scoped_authoritative: list[tuple[str, dict]],
    query: str,
    *,
    max_anchors: int = 3,
    max_terms_per_anchor: int = 2,
    max_additions: int = 2,
    k: int | None = None,
) -> list[dict]:
    """Guarded 1-hop rare-term bridge (D5): authoritative anchors only, df band, anti-drift."""
    if not results or not scoped_authoritative:
        return results
    anchors = [h for h in results if not _evidence.is_hypothetical_entry(h)
               and str(h.get("episode_role") or "") not in ("system", "tool_observation", "assistant")][:max_anchors]
    if not anchors:
        return results
    qtok = {t for t in _query_tokens(query) if t}
    q_ents = _entity_tokens(query)
    present = {h.get("stem") for h in results if h.get("stem")}
    for h in results:
        for e in (h.get("earlier") or ()):
            if e:
                present.add(e)
    doc_toks: dict[str, set[str]] = {}
    df: dict[str, int] = {}
    sess_ids: set[str] = set()
    for s, r in scoped_authoritative:
        body = _evidence.source_body(r)
        toks = {t for t in _query_tokens(f"{r.get('title', '')} {body}") if len(t) >= 4 and not t.isdigit()}
        doc_toks[s] = toks
        for w in toks:
            df[w] = df.get(w, 0) + 1
        sk = _ep_sess_key(s)
        sess_ids.add(sk or s)
    df_max = max(2, int(0.02 * len(sess_ids)))
    anchor_rare: list[tuple[dict, set[str], set[str]]] = []
    for anc in anchors:
        stem = str(anc.get("stem") or "")
        atoks = doc_toks.get(stem) or {
            t for t in _query_tokens(f"{anc.get('title', '')} {_evidence.source_body(anc)}")
            if len(t) >= 4 and not t.isdigit()
        }
        rare = sorted(
            (w for w in atoks if w not in qtok and 2 <= df.get(w, 0) <= df_max),
            key=lambda w: (df.get(w, 0), w),
        )[:max_terms_per_anchor]
        if rare:
            anchor_rare.append((anc, set(rare), _entity_tokens(_evidence.source_body(anc))))
    if not anchor_rare:
        return results

    scored_candidates: list[tuple[float, str, dict]] = []
    for s, r in scoped_authoritative:
        if s in present:
            continue
        ctoks = doc_toks.get(s) or set()
        cents = _entity_tokens(_evidence.source_body(r))
        best_score = 0.0
        for _anc, rare_set, a_ents in anchor_rare:
            shared_rare = ctoks & rare_set
            if not shared_rare:
                continue
            has_query_overlap = bool(qtok & ctoks)
            has_entity_agreement = bool((q_ents & cents) or (a_ents & cents))
            if not (has_query_overlap or has_entity_agreement):
                continue  # anti-drift gate
            sc = sum(1.0 / max(1, df.get(w, 1)) for w in shared_rare)
            if sc > best_score:
                best_score = sc
        if best_score > 0.0:
            scored_candidates.append((best_score, s, r))
    if not scored_candidates:
        return results
    scored_candidates.sort(key=lambda item: (-item[0], item[1]))
    added = [
        {"score": round(sc, 3), "ntype": r.get("ntype"), "project": r.get("project"),
         "title": r.get("title"), "stem": s, "description": r.get("desc", ""),
         "prevention": r.get("prevention", ""), "low_confidence": True,
         "via": "rare_bridge"}
        for sc, s, r in scored_candidates[:max_additions]
    ]
    if k is not None and k >= 1:
        add_list = added[:max(0, k - 1)]  # keep rank-0 authoritative anchor protected
        if not add_list:
            return list(results)[:k]
        keep_head = max(1, k - len(add_list))
        return list(results)[:keep_head] + add_list
    return list(results) + added


def _apply_temporal_boost_and_endpoints(
    hits: list[dict],
    parsed_query: dict,
    k: int,
    meta_map: dict,
) -> list[dict]:
    """Apply soft additive temporal boost and preserve duration endpoints without dropping unknowns."""
    if not hits:
        return hits
    has_targets = bool(parsed_query.get("ranges") or parsed_query.get("target_days"))
    is_duration = bool(parsed_query.get("is_duration"))
    if not has_targets and not is_duration:
        return list(hits)[:k]
    scored = []
    any_boost = False
    for idx, h in enumerate(hits):
        stem = str(h.get("stem") or "")
        stmt = _evidence._statement_date(h, meta_map.get(stem))
        events = _temporal.extract_event_dates(h.get("description", ""), statement_day=stmt)
        boost = _temporal.score_temporal_match(parsed_query, stmt, events) if has_targets else 0.0
        new_h = dict(h)
        base_score = float(h.get("score") or 0.0)
        if boost > 0.0:
            any_boost = True
            new_h["score"] = round(base_score + boost, 3)
        xr_val = h.get("xrerank_score")
        sort_key = (float(xr_val) + boost) if xr_val is not None else (base_score + boost)
        eff_day = min(events) if events else stmt
        max_day = max(events) if events else stmt
        scored.append((sort_key, idx, new_h, eff_day, max_day))
    if any_boost:
        scored.sort(key=lambda t: (-t[0], t[1]))
    ordered = [t[2] for t in scored]
    if not is_duration or k < 2:
        return ordered[:k]
    dated = [(t[3], t[4], t[2]) for t in scored if t[3] is not None]
    if len(dated) < 2:
        return ordered[:k]
    earliest = min(dated, key=lambda x: x[0])[2]
    latest = max(dated, key=lambda x: x[1])[2]
    if earliest["stem"] == latest["stem"]:
        return ordered[:k]
    top = ordered[:k]
    top_stems = {h.get("stem") for h in top}
    for ep in (earliest, latest):
        if ep["stem"] not in top_stems:
            for pos in range(len(top) - 1, -1, -1):
                if top[pos].get("stem") not in {earliest["stem"], latest["stem"]}:
                    top[pos] = ep
                    top_stems.add(ep["stem"])
                    break
    return top


def search_core(query: str, project: str | None = None, k: int = 10,
                rerank: bool | None = None, xrerank: bool | None = None,
                diversify: bool | None = None,
                two_pool: bool | None = None,
                expand_neighbors: bool | None = None,
                temporal_parse: bool | None = None,
                question_date: str | None = None,
                rare_bridge: bool | None = None):
    """Rank memory notes for a query - calibrated score fusion of semantic (embedding
    cosine) and lexical (BM25), recurrence-boosted, with a pure-lexical fallback when the
    GPU/Ollama is busy. Returns (results, mode); results is a list of dicts. Shared by the
    CLI and the MCP server (I-8) so both rank identically and stay DRY. The same fusion the
    hook injection path uses; NEVERTWICE_FUSION=rrf restores the legacy semantic-primary path.

    Two opt-in rerankers over an over-fetched candidate pool. `rerank` is off by default;
    `xrerank` resolves through `reranker_ce.enabled()`, which is off until the weights are
    cached and on by itself afterwards - so "both off by default" was true only of a
    machine that had never run it:
    - xrerank (NEVERTWICE_XRERANK=1): a trained cross-encoder (bge-reranker-v2-m3) -
      the measured precision win (LongMemEval R@1 0.55→0.61, MRR +0.06). Local GPU,
      needs the [reranker] extra. Takes precedence when both are set.
    - rerank (I-3, NEVERTWICE_RERANK=1): a free cloud model reorders the top-k -
      higher precision at the cost of cloud latency.
    Never used on the hot hook paths."""
    # `scored[:k]` with a negative k means "every hit but the last n" - it silently
    # returned a truncated list for `--k=-3` instead of refusing an impossible request.
    # Clamped HERE because this is the one funnel the CLI, the MCP server and api.recall
    # all reach (mcp_server.py clamps at its own door as well, for its 25-result ceiling).
    k = max(1, int(k))
    SEARCH_STATS["searches"] += 1
    if rerank is None:
        rerank = m.RERANK_ENABLED
    if xrerank is None:
        xrerank = _ce.enabled()
    # Writers normalize the project via slug_project; comparing the RAW caller value
    # ('My-App') against stored slugs ('my_app') silently returned zero hits for
    # exactly the repo-name shapes slug_project rewrites (review 2026-08 C2). Every
    # search surface (CLI, MCP, api.recall) funnels through here.
    project = m.slug_project(project) if project else None
    use_two_pool = _resolve_two_pool(two_pool)
    use_expand = _resolve_expand_neighbors(expand_neighbors)
    use_temporal = _resolve_temporal_parse(temporal_parse)
    use_bridge = _resolve_rare_bridge(rare_bridge)
    parsed_tq = _temporal.parse_temporal_query(query, question_date=question_date) if use_temporal else None
    scoped = [(s, r) for s, r in m.load_embed_cache().items()
              if isinstance(r, dict) and (not project or r.get("project") == project)]
    non_src = [(s, r) for s, r in scoped if not s.startswith("episode-src-")]
    authoritative_scoped = [(s, r) for s, r in non_src if not _evidence.is_hypothetical_entry(r)]
    assistant_only_store = bool(non_src) and all(
        _evidence.is_hypothetical_entry(row) for _, row in non_src)
    assistant_allowed = _evidence.allows_assistant_evidence(query)
    if use_two_pool and assistant_allowed and not assistant_only_store:
        eligible = [(s, r) for s, r in non_src if not _evidence.is_hypothetical_entry(r)]
        assistant_candidates = [(s, r) for s, r in non_src if _evidence.is_assistant_advice_record(r)]
    else:
        eligible = _evidence.select_candidates(scoped, query)
        assistant_candidates = []
    excluded_count = len(scoped) - len(eligible)
    cache = dict(eligible)
    ctx_cache = dict(scoped) if assistant_candidates else cache

    def with_context(hits):
        if use_bridge:
            hits = _guarded_rare_bridge(hits, authoritative_scoped, query, k=k)
        if use_expand:
            return m._complete_episode_context(
                hits, query, project, k, candidates=ctx_cache,
                allow_assistant_fallback=assistant_only_store,
                expand_neighbors=True)
        return m._complete_episode_context(
            hits, query, project, k, candidates=ctx_cache,
            allow_assistant_fallback=assistant_only_store)

    def _merge_assistant_pool(factual_hits: list[dict], qvec_for_pool) -> list[dict]:
        if not assistant_candidates:
            return factual_hits
        ranked_a = _evidence.rank_assistant_pool(
            query, assistant_candidates,
            tokenize=_query_tokens, bm25_fn=m._bm25_scores,
            qvec=qvec_for_pool, cosine_fn=m.cosine,
        )
        if not ranked_a:
            return factual_hits
        a_hits = [
            {"score": round(sc, 3), "ntype": r.get("ntype"),
             "project": r.get("project"), "title": r.get("title"), "stem": s,
             "description": r.get("desc", ""), "prevention": r.get("prevention", ""),
             "low_confidence": True}
            for s, sc, r in ranked_a
        ]
        # Interleave assistant pool first on explicit speech/advice queries so
        # high-relevance assistant replies are never starved by factual noise.
        merged: list[dict] = []
        seen_stems: set[str] = set()
        ai = fi = 0
        while len(merged) < k and (ai < len(a_hits) or fi < len(factual_hits)):
            if ai < len(a_hits):
                h = a_hits[ai]; ai += 1
                if h["stem"] not in seen_stems:
                    merged.append(h); seen_stems.add(h["stem"])
            if len(merged) >= k:
                break
            if fi < len(factual_hits):
                h = factual_hits[fi]; fi += 1
                if h["stem"] not in seen_stems:
                    merged.append(h); seen_stems.add(h["stem"])
        return merged

    cands = [(s, r) for s, r in eligible if isinstance(r.get("vec"), list)]
    if not cands:
        # No embedded vectors for this filter. Before giving up, try a pure lexical
        # answer - the FTS5 index covers text-only notes (#32), so a no-embedder user
        # gets recall, not silence. Only fall through to the embed-rebuild hint when
        # lexical also finds nothing.
        lex_k = max(k, 12) if (use_temporal and parsed_tq and parsed_tq.get("is_duration")) else k
        lex = _lexical_only(query, project, lex_k, cache, excluded_count=excluded_count)
        if use_temporal and parsed_tq is not None and lex:
            lex = _apply_temporal_boost_and_endpoints(lex, parsed_tq, k, ctx_cache)
        if assistant_candidates:
            merged_lex = _merge_assistant_pool(m.pair_siblings(lex, attach=True) if lex else [], None)
            if merged_lex:
                SEARCH_STATS["recall_degraded"] += 1
                return with_context(merged_lex), "lexical (no embedder)"
        has_notes = bool(lex) or any(isinstance(r, dict) and (not project or r.get("project") == project)
                                     for r in cache.values())
        SEARCH_STATS["recall_degraded" if has_notes else "recall_empty_store"] += 1
        if lex:
            return with_context(m.pair_siblings(lex, attach=True)), "lexical (no embedder)"
        # "nothing embedded at all" ≠ "this project has no notes" - don't tell the
        # user to rebuild a perfectly good index when a filter just missed (audit A14).
        # 'empty-project' only when a project FILTER was given: with no filter a
        # text-only store used to mislabel as empty-project ("no memory for None").
        return [], ("empty-project" if project else "empty")

    scored, mode = [], "semantic"
    qvec = (m.embed_text(query, kind=m.query_embed_kind(), project=project)
            if m.embed_cache_usable() and m.embedder_available(2) else None)
    if qvec:
        sims = [(m.cosine(qvec, r.get("vec") or []), s, r) for s, r in cands]
        raw = sorted((c for c, _, _ in sims), reverse=True)
        amb = m._ambiguity(raw)                                   # adaptive recurrence
        rec_of = {s: r for _, s, r in sims}
        if m.RETRIEVAL_FUSION == "rrf":                           # legacy: semantic-primary
            for sim, s, r in sims:
                if sim > m.RETRIEVAL_NEAR_FLOOR:      # named floor, not a magic 0.15 (audit)
                    scored.append((sim + m._recur_boost(r) * amb, s, r))
        else:                                                     # calibrated fusion (shipped default)
            sem_scores = {s: sim for sim, s, r in sims if sim > m.RETRIEVAL_NEAR_FLOOR}
            fused = m._calibrated_fusion(sem_scores, m._bm25_scores(_query_tokens(query), cands))
            # SAME post-fusion tail as the hook's injection ranker: the fusion-scale
            # recurrence constant (not the cosine-scale _recur_boost, which is 50%
            # larger on logistic scores) and the salience/resolved/confidence
            # multiplier - the CLI/MCP/api previously ranked resolved mistakes and
            # low-confidence notes at full weight while injection down-weighted them.
            for s, fsc in fused.items():
                r = rec_of.get(s, {})
                n = m._coerce_recurrence(r.get("recurrence"))
                fsc += m.RETRIEVAL_RECUR_FUSION_BOOST * math.log(max(1, n)) * amb
                fsc *= m._salience_mult(s, r)
                scored.append((fsc, s, r))
            mode = "hybrid"
        raw_conf = raw
        if assistant_candidates:
            asst_sims = [m.cosine(qvec, r.get("vec") or []) for _, r in assistant_candidates
                         if isinstance(r.get("vec"), list)]
            if asst_sims:
                raw_conf = sorted(raw + asst_sims, reverse=True)
        if m._low_confidence(raw_conf):
            mode = mode + " (low-confidence)"
    else:
        # embedder pinged OK but the query embed failed → IDF-weighted BM25 ranking. Mark it
        # low-confidence like every other lexical path - `low_conf` below is derived from this
        # string, so omitting it silently bypassed the abstention gate for programmatic callers
        # (code-review 2026-07, HIGH).
        mode = "lexical (Ollama/GPU busy) (low-confidence)"
        SEARCH_STATS["recall_degraded"] += 1
        scored = _bm25_ranked(_query_tokens(query), cands, score_pool=eligible)
    scored.sort(key=lambda x: (-x[0], x[1]))   # stem tie-break: stable across hash seeds
    # Mixed store: text-only notes (no vector - written while no embedder was up, #32)
    # never enter `cands`, so without this they'd be INVISIBLE to recall as soon as the
    # store holds ANY embedded note (audit 2026-06-18 CRIT - the all-text-only path above
    # only fires when `cands` is empty). Supplement the ranking with their BM25 matches
    # (IDF computed over the eligible corpus) so they stay reachable; they rank after
    # vector hits and carry low_confidence.
    seen = {s for _, s, _ in scored}
    text_only = [(s, r) for s, r in eligible
                 if isinstance(r, dict) and r.get("vec") is None and s not in seen]
    text_extra = _bm25_ranked(_query_tokens(query), text_only, score_pool=eligible)
    pool = max(k, m.RERANK_POOL) if (rerank or xrerank) else k
    # carry the abstention signal ON the results too - api.recall() drops `mode`, so a
    # programmatic caller (integrations, custom agents) otherwise can't tell these are
    # nearest-but-weak matches the hook would not auto-inject (audit 2026-06-18).
    low_conf = "low-confidence" in mode
    def _mk(sc, s, r, lc):
        # Result-level invariant (R2): attributed assistant context always carries
        # low_confidence=True, even on a confident hybrid query.
        return {"score": round(sc, 3), "ntype": r.get("ntype"),
                "project": r.get("project"), "title": r.get("title"), "stem": s,
                "description": r.get("desc", ""), "prevention": r.get("prevention", ""),
                "low_confidence": bool(lc or _evidence.is_hypothetical_entry(r))}
    # K8 layer 2 / F12 (xhigh review): fold BEFORE the `[:pool]` cut, over a window at least
    # 2*pool wide - folding after the cut can never see a sibling just outside it, and every
    # successful fold shrinks the list by one with nothing pulled in to replace it (fewer than
    # k results with no reranker set). The wider pre-fold window gives the post-fold cut real
    # candidates to top up with instead. A6.7 widens it again to 4*pool (never below 12) so the
    # per-session episode diversity below still has sessions to choose between rather than
    # sampling only the head's own run.
    fold_pool = max(pool, k * 4, 12)
    combined = ([_mk(sc, s, r, low_conf) for sc, s, r in scored]
               + [_mk(sc, s, r, True) for sc, s, r in text_extra])[:fold_pool]
    # the same pairing the hook's injection path applies (memory_hook.pair_siblings)
    paired = m.pair_siblings(combined, attach=True)
    # V2 R2 default: per-session episode diversity runs post-rerank across budgets
    # when `auto` is active (explicit diversify=False / --no-diversify / env=0 turns it off).
    # Episodes are consecutive chunks of one session; taking one episode per session in
    # rank order first (non-episode notes always pass) prevents a verbose session from
    # crowding out other relevant sessions before overflow slots fill back in.
    use_diversify = _resolve_diversify(diversify, k, bool(rerank), bool(xrerank))
    # Decoupled xrerank x diversify (V2):
    # - Neither reranker: apply per-session diversity over `paired` iff `use_diversify`.
    # - xrerank / rerank: pass the wide over-fetched pool into the reranker, then apply
    #   post-rerank `_diversify_episodes(results, k)` iff `use_diversify` (else `results[:k]`)
    #   so `(xrerank=True, diversify=True)` governs the final top-k cleanly.
    if xrerank and len(paired) > 1:                 # trained cross-encoder wins if both set
        results = paired[:pool]
        ce_limit = len(results) if (use_diversify or use_temporal) else k
        reordered = _ce.reorder(query, results, ce_limit)
        SEARCH_STATS["xrerank_calls"] += 1
        if getattr(_ce, "last_fallback", lambda: False)():
            SEARCH_STATS["xrerank_fallbacks"] += 1
            mode += " (xrerank_fallback)"
        else:
            mode += " + xrerank"
        pre_cut = _diversify_episodes(reordered, len(reordered)) if use_diversify else reordered
    elif rerank and len(paired) > 1:
        results = paired[:pool]
        rerank_limit = len(results) if (use_diversify or use_temporal) else k
        reordered = m.rerank_notes(query, results, k=rerank_limit, project=project)
        SEARCH_STATS["rerank_calls"] += 1
        mode += " + rerank"
        pre_cut = _diversify_episodes(reordered, len(reordered)) if use_diversify else reordered
    elif use_diversify:
        pre_cut = _diversify_episodes(paired, len(paired))
    else:
        pre_cut = paired
    if use_temporal and parsed_tq is not None:
        # Apply temporal boost/endpoints strictly on the pre-cut factual pool
        # BEFORE merging the uncalibrated R_A assistant pool.
        results = _apply_temporal_boost_and_endpoints(pre_cut, parsed_tq, k, ctx_cache)
    else:
        results = pre_cut[:k]
    if assistant_candidates:
        results = _merge_assistant_pool(results, qvec)
    return with_context(results), mode


def main():
    argv = sys.argv[1:]
    flags = {a for a in argv if a.startswith("--")}
    rest = [a for a in argv if not a.startswith("--")]
    k = 10
    as_of_date = None
    max_chars = None
    for a in flags:
        if a.startswith("--k="):
            # A typo used to fall through to the default 10 without a word, so the results
            # a caller read were answering a different question than the one they asked.
            raw_k = a.split("=", 1)[1]
            try:
                k = int(raw_k)
            except ValueError:
                k = 0
            if k < 1:
                print(f"--k= needs a positive integer, got {raw_k!r}", file=sys.stderr)
                sys.exit(2)
        elif a.startswith("--max-chars="):
            raw_mc = a.split("=", 1)[1]
            try:
                max_chars = int(raw_mc)
            except ValueError:
                max_chars = 0
            if max_chars < 1:
                print(f"--max-chars= needs a positive integer, got {raw_mc!r}", file=sys.stderr)
                sys.exit(2)
        elif a.startswith("--as-of="):
            as_of_date = a.split("=", 1)[1].strip()

    # Entity knowledge graph (no query needed): facet by one entity, the entity graph,
    # the typed-relation graph, or a portable export of the whole graph.
    entity = next((a.split("=", 1)[1] for a in flags if a.startswith("--entity=")), None)
    graph_fmt = next(("mermaid" if a == "--graph" else a.split("=", 1)[1]
                      for a in flags if a == "--graph" or a.startswith("--graph=")), None)
    if entity or "--entities" in flags or "--relations" in flags or graph_fmt:
        proj = rest[0] if rest else None     # the positional is the project in entity mode
        if graph_fmt:
            print(m.graph_export(proj, fmt=graph_fmt, cooccurrence="--cooccurrence" in flags))
            return
        if entity:
            idx = m.entity_index(proj)        # one scan, shared across the three facets
            notes = m.notes_for_entity(entity, proj, k, idx=idx)
            co = m.co_occurring(entity, proj, idx=idx)
            edges = m.related_by(entity, project=proj, idx=idx)
            if "--json" in flags:
                print(json.dumps({"entity": entity, "notes": [
                    {"ntype": n["ntype"], "title": n["title"], "stem": n["stem"],
                     "project": n.get("project")} for n in notes],
                    "co_occurring": [{"entity": e, "shared": c} for e, c in co],
                    "relations": edges}, ensure_ascii=False, indent=2))
            else:
                print(f"{len(notes)} note(s) tagged {entity!r}" + (f" [{proj}]" if proj else "") + ":")
                for n in notes:
                    print(f"  {m.TYPE_ICON.get(n['ntype'], '·')} {n['title']}  ({n['stem']})")
                if co:
                    print("  co-occurs: " + ", ".join(f"{e} x{c}" for e, c in co))
                if edges:
                    print("  edges: " + ", ".join(f"--{e['rel']}--> {e['target']}" for e in edges))
        elif "--relations" in flags:
            rg = m.relation_graph(proj)
            if "--json" in flags:
                print(json.dumps(rg, ensure_ascii=False, indent=2))
            else:
                print(f"Relation graph{(' [' + proj + ']') if proj else ''} - {len(rg)} source(s):")
                for src, edges in rg.items():
                    for e in edges:
                        print(f"  {src} --{e['rel']}--> {e['target']}  (x{e['notes']})")
        else:
            g = m.entity_graph(proj)
            if "--json" in flags:
                print(json.dumps(g, ensure_ascii=False, indent=2))
            else:
                print(f"Entity graph{(' [' + proj + ']') if proj else ''} - {len(g)} entit(y/ies):")
                for e, info in g.items():
                    links = ", ".join(f"{le} x{lc}" for le, lc in info["links"])
                    print(f"  {e}  ({info['notes']} notes)" + (f"  -> {links}" if links else ""))
        return

    usage = ("usage: nevertwice-search <query> [project] [--k=N] [--expand] [--expand-relations] "
             "[--json] [--brief] [--pack] [--max-chars=N] [--rerank] [--xrerank] [--as-of=YYYY-MM-DD] | --entity=X [project] | "
             "--entities [project] | --relations [project] | --graph[=mermaid|dot|json] [project]")
    if "--help" in flags or "--h" in flags:
        print(usage)                       # asking for help is not an error
        return
    if not rest:
        print(usage, file=sys.stderr)
        sys.exit(1)
    query = rest[0]
    project = rest[1] if len(rest) > 1 else None

    # M-5: point-in-time recall - what we believed about <project> on a given day
    if as_of_date:
        if not project:
            print("--as-of needs a project: memory_search.py <ignored> <project> --as-of=DATE",
                  file=sys.stderr)
            sys.exit(1)
        # the same slug `search_core` applies 190 lines above, for the same reason: `as_of`
        # compares against slugged stems, so a raw `My-App` reads zero beliefs for a project
        # that has history (review 2026-08-C2, fixed there and not carried here)
        snap = m.as_of(m.slug_project(project), as_of_date)
        if "--json" in flags:
            print(json.dumps(snap, ensure_ascii=False, indent=2))
            return
        print(f"As of {as_of_date}, project {project} held {len(snap)} belief(s):")
        for r in snap:
            span = f"{r['valid_from']}…{r['valid_to'] or 'now'}"
            print(f"  {m.TYPE_ICON.get(r['ntype'], '·')} {r['title']}  ({span})  {r['stem']}")
        return

    try:
        div_flag = True if "--diversify" in flags else (False if "--no-diversify" in flags else None)
        sc_kw = {"rerank": ("--rerank" in flags) or None,
                 "xrerank": ("--xrerank" in flags) or None}
        if div_flag is not None:
            sc_kw["diversify"] = div_flag
        top, mode = search_core(query, project, k, **sc_kw)
    except m.CacheReadUnavailable:
        if "--json" in flags:
            print("[]")
        print("Memory cache temporarily unavailable. Retry shortly.", file=sys.stderr)
        sys.exit(75)
    if "--expand-relations" in flags and top:        # Phase 2b: relation-aware expansion
        top = top + m.relation_expand(top, project, max_add=k)
    if mode == "empty":
        if "--json" in flags:       # the --json contract: stdout is ALWAYS valid JSON
            print("[]")
        print("(no memory stored yet - add a lesson with `nevertwice-remember`, or capture a "
              "session; `python -m nevertwice.embed_index` vectorises text-only notes)",
              file=sys.stderr)
        sys.exit(1)
    if mode == "empty-project":
        if "--json" in flags:
            print("[]")
        else:
            print(f"(no memory for project {project!r})")
        return

    if "--json" in flags:
        print(json.dumps(top, ensure_ascii=False, indent=2))
        return

    if not top:
        print("(no results)")
        return
    if "--pack" in flags:
        has_ep = any(str(r.get("stem") or "").startswith("episode-") for r in top)
        try:
            meta = m.load_embed_cache() if has_ep else None
        except m.CacheReadUnavailable:
            print("Memory cache temporarily unavailable. Retry shortly.", file=sys.stderr)
            sys.exit(75)
        print(_evidence.format_evidence_pack(top, max_chars=max_chars, metadata=meta))
        return
    if "low-confidence" in mode:
        print("⚠ no confident match - nearest notes below may be off-topic:")
    print(f"Top {len(top)} for {query!r}" + (f" [{project}]" if project else "")
          + f"  - {mode}")
    if "+ xrerank" in mode and "--xrerank" not in flags:
        # engaged by auto, not the flag: the cold model load costs seconds per CLI
        # process, so say once how to switch it off (long-lived callers amortize it)
        print("  (cross-encoder rerank auto-active; NEVERTWICE_XRERANK=0 disables it)",
              file=sys.stderr)
    for r in top:
        nt = r.get("ntype", "")
        title = m._strip_lead_icon(r.get("title") or r.get("stem", ""))
        via = f"  (via {r['via']})" if r.get("via") else ""    # Phase 2b graph-expansion marker
        print(f"  {r['score']:5.2f} {m.TYPE_ICON.get(nt, '·')} [{r.get('project')}] {title}{via}")
        if "--brief" not in flags:
            snip = m._note_snippet(r["stem"], nt, max_chars=300) or r.get("description", "")
            if snip:
                print(f"        {snip}")
            # F12 (xhigh review): the on-disk snippet above shadows the fold's OWN description
            # augmentation, so the earlier sibling attached by pair_siblings never reached this
            # surface at all - print it explicitly from its own field regardless of what `snip`
            # showed instead.
            if r.get("earlier_text"):
                print(f"        earlier under this title: {r['earlier_text']}")
        print(f"        {r['stem']}")
        if "--expand" in flags:
            for sib in _linked(r["stem"], nt):
                print(f"          ↳ [[{sib}]]")


if __name__ == "__main__":
    main()
