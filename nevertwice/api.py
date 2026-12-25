#!/usr/bin/env python3
"""Nevertwice - stable in-process Python API.

The CLIs (`memory_search`, `remember`, `ingest`) and the MCP server are the
universal interface, but a Python caller - a framework adapter, a custom agent, a
notebook - shouldn't have to shell out. This module is that library surface: one thin
function per capability (recall/remember/capture, the entity graph, digest/conflicts/
dashboard, guards/anticipation/causal, interop), stdlib-only, no argparse, no
`sys.exit`. Every function delegates to the engine modules, so there is exactly one
write path and one read path no matter which surface (CLI, MCP, LangChain/LlamaIndex,
or this API) a call came from.

    from nevertwice.api import recall, remember, capture_session

    remember("Crash-safe writes", project="myproj", type="pattern",
             prevention="write to a tmp file then os.replace - never partial files")
    hits = recall("how do I persist files safely", project="myproj", k=5)
    capture_session(transcript_text, project="myproj", agent="my-bot")
"""
import os
import re
import time
import sys
import uuid
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from . import memory_hook as m
    from . import memory_search as _search
    from . import digest as _digest
    from . import dashboard as _dashboard
    from . import guards as _guards
    from . import budget as _budget
    from . import outcomes as _outcomes
    from . import why_fired as _why
except ImportError:                 # run as a script, not as a package
    import memory_hook as m
    import memory_search as _search
    import digest as _digest
    import dashboard as _dashboard
    import guards as _guards
    import budget as _budget
    import outcomes as _outcomes
    import why_fired as _why
import inbox as _inbox
try:
    from . import anticipate as _anticipate
    from . import causal as _causal
except ImportError:                 # run as a script, not as a package
    import anticipate as _anticipate
    import causal as _causal
import integrity as _integrity
try:
    from . import evidence as _evidence
    from . import lenses as _lenses
    from . import session_delta as _session_delta
    from . import temporal as _temporal
except ImportError:                 # run as a script, not as a package
    import evidence as _evidence
    import lenses as _lenses
    import session_delta as _session_delta
    import temporal as _temporal
import emit as _emit

CacheReadUnavailable = m.CacheReadUnavailable
CacheWriteUnavailable = m.CacheWriteUnavailable


def recall(query: str, project: str | None = None, k: int = 5,
           *, rerank: bool = False, xrerank: bool | None = None,
           diversify: bool | None = None,
           expand_relations: bool = False, max_expand: int = 5) -> list[dict]:
    """Rank memory notes for `query`. Returns a list of dicts with keys:
    `score, ntype, project, title, stem, description, prevention`. Empty list
    when nothing is embedded or matches. Semantic (embedding cosine) with a GPU-free
    lexical fallback when Ollama is busy; `rerank=True` adds an opt-in cloud rerank.
    Raises `CacheReadUnavailable` when a required cache read cannot be admitted.

    There are TWO rerankers and only one of them is off by default. `xrerank` is the trained
    cross-encoder (bge-reranker-v2-m3): left as None it resolves through `reranker_ce.enabled()`,
    which is OFF until the weights are cached and ON by itself afterwards - deliberate, so one
    `NEVERTWICE_XRERANK=1` run keeps paying off, and the reason this parameter exists is that
    the docstring used to offer one opt-in reranker while a second could already be reordering
    the caller's results with no way to say no. Pass `xrerank=False` to refuse it, True to
    require it; it takes precedence over `rerank` when both are on.

    `expand_relations=True` is relation-aware retrieval (Phase 2b): after the direct
    hits, it appends up to `max_expand` graph-connected lessons reached by the hits'
    typed relation edges (a query about a bug also surfaces its fixed-by fix), each
    tagged with `via`. Off by default, so plain recall is unchanged."""
    if not query or not query.strip():
        return []
    started = time.perf_counter()
    _sc_kwargs: dict = {"rerank": rerank, "xrerank": xrerank}
    if diversify is not None:
        # Preserve existing `search_core(q, proj, k, rerank=..., xrerank=...)` contract (tests/_test_api.py:62).
        _sc_kwargs["diversify"] = diversify
    results, _mode = _search.search_core(query, project, k, **_sc_kwargs)
    if expand_relations and results:
        results = results + m.relation_expand(results, project, max_add=max_expand)
    # `search_latency` had no caller, so its percentiles were computed over an empty sample for
    # every store (T1 review 2026-09-19). Timed around the ranking itself, after the empty-query
    # guard, so the sample is of searches that actually searched.
    #
    # A6.4/M34: a READ against a read-only store must leave the store byte-for-byte unchanged,
    # and `record_search` writes telemetry.json (and its .bak) on every call.
    # NEVERTWICE_TELEMETRY_READONLY is the explicit switch ("1" = a read must not mutate).
    # NEVERTWICE_SANDBOX is the fallback: a store that declares itself sandboxed/sealed and says
    # nothing about telemetry is read-only too. The explicit switch wins over that fallback in
    # BOTH directions, which is what lets the test harness - whose sandbox is a disposable temp
    # directory - record a read and observe it (`sandbox_guard.isolate()` sets it to "0"), while
    # a store that inherits only the sandbox flag stays untouched. Checked BEFORE the write is
    # attempted, not inside it: the recorder is deliberately best-effort, so a failure there
    # would be swallowed and the mutation would already have happened.
    _readonly = os.environ.get("NEVERTWICE_TELEMETRY_READONLY")
    if _readonly is None:
        _readonly = "1" if os.environ.get("NEVERTWICE_SANDBOX") == "1" else "0"
    _sealed = False
    try:
        _sealed = (Path(m.VAULT).parent / "store.seal.json").is_file()
    except Exception:  # noqa: BLE001
        _sealed = False
    if _readonly != "1" and not _sealed:
        try:
            try:
                from . import telemetry as _tel
            except ImportError:              # B7: the flat shape (api.py:45 imports the same way)
                import telemetry as _tel  # noqa: PLC0415
            _tel.record_search((time.perf_counter() - started) * 1000.0)
        except Exception:       # noqa: BLE001 - a search never fails on bookkeeping
            pass
    return results


def recall_stats() -> dict:
    """A copy of this process's search counters: `searches`; `recall_degraded` (the store holds notes
    for the filter but the vectors did not rank them - a transport or configuration failure);
    `recall_empty_store` (the store holds no notes for the filter - the product's own outcome, not a
    failure); `xrerank_calls`; `rerank_calls`. Running totals; a caller that wants its own share reads
    them before and after its calls."""
    return dict(_search.SEARCH_STATS)


def format_note(result: dict) -> str:
    """Render a `recall()` result as a compact block for an LLM context window or a
    human: 'TYPE - title' then the description, then 'Prevention: …' (empties omitted).
    Shared by the LangChain/LlamaIndex adapters and the capture helpers so every
    surface renders a memory the same way."""
    nt = (result.get("ntype") or "").strip()
    head = (result.get("title") or "").strip()
    lines = [f"{nt.upper()} - {head}" if nt and head else (head or nt)]
    desc = (result.get("description") or "").strip()
    prev = (result.get("prevention") or "").strip()
    if desc:
        lines.append(desc)
    if prev:
        lines.append(f"Prevention: {prev}")
    return "\n".join(ln for ln in lines if ln)


def format_evidence_pack(results, *, max_chars: int | None = None,
                         metadata: dict | None = None,
                         include_guidance: bool = False) -> str:
    """Pure opt-in `rel_sess` renderer with a compact oldest -> newest statement-date index.

    Leaves `recall()` ordering and `format_note()` unchanged. Never accesses the store,
    clock, or models; optional `metadata` supplies canonical `episode_context`/`episode_source`
    cache entries for verified ordering within captures.
    """
    return _evidence.format_evidence_pack(
        results, max_chars=max_chars, metadata=metadata, include_guidance=include_guidance)


def _entity_view(n: dict) -> dict:
    """A note meta → the same shape recall() returns, plus `entities`/`date`."""
    return {"ntype": n.get("ntype"), "project": n.get("project"),
            "title": n.get("title"), "stem": n.get("stem"),
            "description": n.get("desc", ""), "prevention": n.get("prevention", ""),
            "entities": n.get("entities", []), "recurrence": n.get("recurrence", 1),
            "date": n.get("date", "")}


def notes_for_entity(entity: str, project: str | None = None, k: int = 20) -> list[dict]:
    """Every live note tagged with `entity` (faceted recall, no query needed), newest
    first. The entity knowledge graph (Phase 1): the LLM tags each lesson with its key
    entities (tools, concepts, files), so 'show me everything about CUDA' is one call.
    Reads note frontmatter, so it works with NO embedder. Returns recall-shaped dicts."""
    return [_entity_view(n) for n in m.notes_for_entity(entity, project, k)]


def co_occurring(entity: str, project: str | None = None, k: int = 10) -> list[dict]:
    """Entities that share a note with `entity` (implicit relations), strongest first:
    `[{entity, shared}]` where `shared` is the number of notes the two appear in together."""
    return [{"entity": e, "shared": c} for e, c in m.co_occurring(entity, project, k)]


def entity_graph(project: str | None = None, top: int = 30) -> dict:
    """Overview of the entity knowledge graph: the most-connected entities, each with its
    note count and top co-occurring neighbours. `{entity: {notes, links}}`."""
    return m.entity_graph(project, top)


def related_by(entity: str, rel: str | None = None, project: str | None = None,
               k: int = 20) -> list:
    """Typed edges declared by lessons about `entity` (Phase 2, relation-aware multi-hop):
    `[{rel, target, notes}]`, optionally filtered to one `rel` (causes / caused-by / fixes /
    fixed-by / depends-on / ...). Each `target` is itself an entity, so chain the call to
    traverse: related_by(related_by('cuda','fixed-by')[0]['target'])."""
    return m.related_by(entity, rel, project, k)


def relation_graph(project: str | None = None, top: int = 30) -> dict:
    """Per-entity typed-edge overview: `{entity: [{rel, target, notes}]}`, entities ranked
    by total edge weight. The Phase-2 graph."""
    return m.relation_graph(project, top)


def graph_export(project: str | None = None, fmt: str = "mermaid", top: int = 40,
                 cooccurrence: bool = False) -> str:
    """Render the knowledge graph to a portable string: `mermaid` (renders in Obsidian /
    a GitHub markdown block, no tool needed), `dot` (Graphviz), or `json` (nodes/edges).
    Typed relation edges are directed and labelled; `cooccurrence=True` adds dashed edges
    for entities that share notes."""
    return m.graph_export(project, fmt, top, cooccurrence)


def entity_card(entity: str) -> str:
    """The Brain-layer card for a first-class entity (paper / method / dataset / ...): a
    distilled, cross-project rollup of everything the memory knows about it - where it is used,
    its typed neighbours, and the lessons grouped by kind. Built on the fly if not cached.
    PULL-ONLY by design: this is how Brain knowledge reaches an agent - by explicit request,
    never by injection. '' when the entity has no notes (or no brain profile is active)."""
    return m.entity_card(entity)


def entities_by_type(etype: str, project: str | None = None) -> list:
    """Every entity classified as `etype` (e.g. all 'method' or 'paper' entities), sorted -
    the enumeration behind the entity cards. Empty until a brain profile has typed something."""
    return m.entities_by_type(etype, project)


def entity_timeline(entity: str, project: str | None = None) -> dict:
    """The chronological history of an entity across LIVE and SUPERSEDED notes (Brain F3):
    `{entity, first_seen, last_seen, count, mentions, evolution}`. `evolution` lists the points
    where an earlier take was superseded - how the understanding of the entity changed over time.
    Pull-only - surfaced in the entity card and here, never injected. `{}` for an unknown entity."""
    return m.entity_timeline(entity, project)


def _note_description(path: str, limit: int = 1200) -> str:
    """The prose of a note for lexical ranking: frontmatter and headings dropped, the
    first `limit` characters of what follows - the lesson. A retired note has no vector,
    so the as-of ranking is lexical and this is what it reads."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            text = text[end + 4:]
    lines = [ln for ln in text.splitlines() if not ln.startswith("#")]
    return "\n".join(lines).strip()[:limit]


def as_of(query: str, date: str, project: str | None = None, k: int = 5) -> list[dict]:
    """What the memory believed on `date` about `query` (ledger I6, bi-temporal recall).

    Every note whose belief interval `[valid_from, valid_to)` contains the date is a
    candidate - live and retired alike - so a fact that was later superseded is found when
    asked for a day on which it held, and the fact that replaced it is not. Ranked lexically
    by the query (a retired note has no vector, and one project's history is small enough for
    BM25). Returns `[{stem, ntype, project, title, description, valid_from, valid_to,
    score}]`, best first; `[]` for a malformed date or nothing believed on that day.
    `project=None` walks every project. Read-only: nothing is written or embedded."""
    if not query or not query.strip() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return []
    proj = m.slug_project(project) if project else None
    held = m.as_of(proj, date)
    if not held:
        return []
    # Read each note once. `_note_description` opens the file, and the top-k were being read
    # a second time to fill the result - the same bytes, parsed again, for every row a caller
    # actually sees (T1 review). The ranking and the answer want the same string, so they
    # take it from the same read.
    descriptions = {h["stem"]: _note_description(h["path"]) for h in held}
    cands = [(h["stem"], {"title": h["title"], "desc": descriptions[h["stem"]]}) for h in held]
    scores = m._bm25_scores(m._tokens(query), cands)
    by_stem = {h["stem"]: h for h in held}
    out = []
    for stem in sorted(scores, key=lambda s: (-scores[s], s))[:k]:
        h = by_stem[stem]
        out.append({"stem": stem, "ntype": h["ntype"], "project": h["project"],
                    "title": h["title"], "description": descriptions[stem],
                    "valid_from": h["valid_from"], "valid_to": h["valid_to"],
                    "score": round(scores[stem], 4)})
    return out


def conflicts(project: str | None = None, limit: int = 50) -> list[dict]:
    """The contradiction / supersession ledger - every fact the memory revised, newest
    first: `[{kind, project, ntype, old_stem, old_title, old_date, new_stem, new_title,
    new_date, resolved}]`. Nevertwice resolves contradictions at write time (M-2: a new
    fact supersedes the old, retired to `Superseded/`), so this IS that audit trail.
    `resolved=False` flags a still-evolving chain. Pure frontmatter scan - no embedder,
    no LLM, no network. The read-side answer to memanto's `conflicts`."""
    return _digest.compute_conflicts(m.slug_project(project) if project else None, limit=limit)


def integrity(project: str | None = None, links: bool = True) -> dict:
    """Check the knowledge graph against its own laws: every relation target resolves to a
    known entity, every `rel` is a type some part of the system defines, the causal
    orientation is acyclic, no pair is asserted with a relation AND its converse, and
    `[[wikilinks]]` resolve. Returns `{stats, totals, findings, vocabulary}`.
    `stats.dangling_rate` is the headline - the share of typed edges the graph cannot
    traverse - and `vocabulary` reports drift between the relation types extraction WRITES
    and the ones the causal model READS. Read-only: it reports, it never edits."""
    return _integrity.check_store(project, links=links)


def frontier(project: str | None = None, k: int = 20, fmt: str | None = None):
    """The falsification frontier: the beliefs nearest to being wrong, most-testable first,
    ranked by (1 - confidence) x recurrence x revision history. Returns the rows by default,
    or a rendered string when `fmt` is given ("markdown", "json", "base" - the last being an
    Obsidian Base approximating what a relational view can express of it; a table view has
    no edges, so "mermaid" falls back to markdown rather than discard the rows).
    The question no memory system asks itself: what do I believe that I should test first?"""
    v = _lenses.falsification_frontier(project, k)
    return _emit.emit(v, fmt) if fmt else v.rows


def lens_causal(entity: str, project: str | None = None, depth: int = 2,
                fmt: str | None = None):
    """The causal closure of `entity` - everything a change to it can reach, following typed
    impact edges. Rows by default; `fmt="mermaid"` renders a graph that Obsidian and GitHub
    display without any tool installed."""
    v = _lenses.causal_closure(entity, project, depth=depth)
    return _emit.emit(v, fmt) if fmt else v.rows


def digest(project: str | None = None, days: int = 7) -> dict:
    """A point-in-time rollup of the store - what was added/revised in the last `days`,
    per project and type, plus the most-connected entities: `{generated, window_days,
    totals, by_project, recent, changed, top_entities}`. Read-only synthesis (the
    daily/weekly "what's new" view); no embedder, no LLM, no network."""
    return _digest.compute_digest(project, days=days)


def dashboard(project: str | None = None, days: int = 30) -> str:
    """Render the whole memory store to one self-contained HTML string (inline CSS, no
    server, no external asset) - stats, per-project breakdown, recent notes, the
    contradiction ledger, and the most-connected entities. Write it to a `.html` file and
    open it in a browser. Read-only frontmatter scan; no embedder, no LLM, no network."""
    return _dashboard.build_html(project, days=days)


def what_breaks(entity: str, project: str | None = None, *, depth: int = 2) -> dict:
    """Active memory, axis C - the counterfactual. What may break if you change / touch
    `entity`: `{entity, impacts:[{effect, via, hops, notes}], failure_modes:[...], evidence}`,
    induced by traversing the causal model (the store's typed relation edges, oriented into a
    cause→effect impact graph) plus the failure modes mistakes attach to the entity. A
    synthesized consequence set, not an episode dump - the whole point is answering the
    question at a fraction of the tokens a recall-everything would spend."""
    res = _causal.what_breaks(entity, project, depth=depth)
    try:                                     # credit the counterfactual: each evidence note it
        import stats as _st                  # synthesised from is a note it did NOT have to dump
        notes_not_dumped = len(res.get("evidence", []) or []) + len(res.get("impacts", []) or [])
        _st.record("counterfactual", saved=notes_not_dumped * 60)   # ~60 tok/note, conservative
    except Exception:
        pass
    return res


def counterfactual(entity: str, project: str | None = None) -> str:
    """The one-paragraph synthesized answer to 'what happens if I change `entity`' (axis C):
    top downstream impacts + known failure modes + evidence stems, in a few lines. '' when the
    entity has no causal footprint. This is the token-economical face of causal memory."""
    out = _causal.counterfactual(entity, project)
    if out:
        try:                                 # same ledger credit as what_breaks: each synthesized
            import stats as _st              # line stands in for a note that was NOT dumped
            _st.record("counterfactual", saved=max(1, out.count("\n") + 1) * 60)
        except Exception:
            pass
    return out


def why(entity: str, project: str | None = None, *, depth: int = 2) -> dict:
    """The upstream counterfactual (axis C): what causes / underpins `entity`, by traversing the
    causal impact graph in reverse. `{entity, causes:[{cause, via, hops}]}`."""
    return _causal.why(entity, project, depth=depth)


def guards_check(action_text: str, *, project: str | None = None,
                 path: str | None = None, tool: str | None = None,
                 explain: bool = False, deep: bool = False,
                 budget: "_budget.Ledger | None" = None,
                 policy: "_budget.Policy | None" = None,
                 session: str | None = None) -> list[dict]:
    """Active memory, axis A - the 0-token hot path. Return the guards that fire for a
    proposed action (a diff, command, or code the agent is about to write), or `[]` - and
    NOTHING reaches context unless one matches. Each hit is `{id, status, message, scope}`;
    a `blocking` status means stop and comply or override-with-reason. Pure regex+scope
    match: no embedder, no LLM, no network. See `research/ACTIVE_MEMORY.md`.

    `explain=True` attaches `hit["why"]` - the full `WhyFired` object: the matched span, the
    recorded failure it came from and how often that recurred, confidence, age, the policy
    that made it a warning rather than a block, and what it cost. It is **opt-in** because
    the default path runs before every tool call and must stay a regex match; the explanation
    reads notes. `deep=True` additionally walks the causal graph. Same object as the CLI, the
    MCP tool and the dashboard render - see `nevertwice/why_fired.py`.
    """
    ledger = _guards.load_guards()                          # one read shared by check + telemetry
    hits = _guards.check(action_text, project=project, path=path, tool=tool, guards=ledger)
    if hits:
        try:
            # `session` records the delivery so the same advisory stays silent on a repeat
            # within the session. It is not corroboration: promotion needs feedback
            # (`guards.feedback`). Optional, so existing callers are unchanged.
            _guards.record_fired([h["id"] for h in hits], guards=ledger, session=session)
        except Exception:
            pass
        if explain:
            for hit, why in zip(hits, _why.explain_hits(
                    hits, action_text, project=project, path=path, tool=tool,
                    guards=ledger, deep=deep)):
                hit["why"] = why
        if budget is not None:
            hits = _apply_budget(hits, ledger, budget, policy or _budget.Policy())
    return hits


def _apply_budget(hits, ledger, spend_ledger, policy):
    """Decide, per hit, whether it is worth the context it would cost.

    A blocking guard is not subject to the value threshold - refusing to mention a hard stop
    to save tokens would be the budget overruling safety, which is not a trade this project
    is willing to make. It still consumes budget, so the accounting stays honest, and the
    decision is recorded like any other.
    """
    kept = []
    for hit in hits:
        guard = next((g for g in ledger if g.get("id") == hit["id"]), {})
        tokens = max(1, len(hit.get("message", "")) // 4)
        # `guards.json` is hand-editable and model-written, so `confidence` can be null, a word, or
        # missing. `float()` raised straight out of the public `guards_check()`; the engine's own
        # coercer is the one parse rule for this field, and a malformed guard should lose its budget
        # priority rather than abort the hot-path check.
        value = m._coerce_confidence(guard.get("confidence"))
        if value is None:                     # unreadable or absent - the old default
            value = 0.5
        if hit.get("status") == "blocking":
            decision = _budget.Decision(
                item=hit["id"], tokens=tokens, value=value, spend=True, reason="spent",
                threshold=policy.min_value,
                detail="a blocking guard is exempt from the value threshold: a hard stop is "
                       "not withheld to save context")
            spend_ledger.record(decision)
            # The exemption belongs in the reason, not in a missing key: a caller that reads
            # `hit["budget"]["reason"]` - the natural thing to do once you pass `budget=` - used to
            # get a KeyError on exactly the hits that matter most.
            hit["budget"] = decision.as_dict()
            kept.append(hit)
            continue
        decision = policy.decide(spend_ledger, item=hit["id"], tokens=tokens, value=value)
        hit["budget"] = decision.as_dict()
        if decision.spend:
            kept.append(hit)
    return kept


def budget_policy(**overrides) -> "_budget.Policy":
    """The spending policy: per-turn and per-session token and latency caps, plus the
    expected-value threshold below which memory stays quiet even when it could afford to
    speak. Every field is env-overridable; `overrides` wins over the environment."""
    return _budget.Policy(**overrides) if overrides else _budget.Policy()


def budget_ledger() -> "_budget.Ledger":
    """A fresh session ledger. Pass it to `guards_check(budget=...)` and read `.report()`
    afterwards for consumed, avoided and net tokens with every abstention and its reason."""
    return _budget.Ledger()


def why_fired(guard_id: str, action_text: str = "", *, project: str | None = None,
              path: str | None = None, tool: str | None = None,
              deep: bool = False) -> dict | None:
    """The whole reason one guard fired, or None if the id is unknown.

    One object, four surfaces: this, `nevertwice-guards check --why`, the MCP
    `memory_guard_check` tool with `explain`, and the dashboard's guard section all render
    exactly this. A test asserts they agree, because four hand-written formatters is how four
    surfaces start giving four different answers to the same question.
    """
    return _why.explain(guard_id, action_text, project=project, path=path, tool=tool,
                        deep=deep)


def guard_restore(guard_id: str, *, reason: str = "manual restore") -> dict | None:
    """Reversibly restore an ``advisory-quiet`` or ``retired`` guard back to ``advisory``."""
    return _guards.restore_guard(guard_id, reason=reason)


def guard_oracle_outcome(
    guard_id: str,
    *,
    tests_passed: bool,
    followed: bool = True,
    override: bool = False,
    session_id: str | None = None,
    reason: str | None = None,
) -> dict | None:
    """Record an automatic oracle-gated ``helped``/``hurt`` outcome for a guard (V1.2)."""
    return _guards.record_oracle_outcome(
        guard_id, tests_passed=tests_passed, followed=followed,
        override=override, session_id=session_id, reason=reason,
    )


def guard_feedback(guard_id: str, outcome: str, *, session_id: str | None = None,
                   reason: str | None = None) -> dict | None:
    """The Popperian loop: record what happened after a guard fired.

    `outcome` ∈ {'prevented_failure', 'accepted', 'overridden', 'false_positive', 'unknown'}.
    The first two are evidence **for**; 'overridden' and 'false_positive' are evidence
    **against** and answer different questions - burden versus correctness - so they are
    counted separately and reported separately. 'unknown' is recorded and counts for nothing.
    The pre-2.4 names 'helped' and 'corroborated' still work and map onto 'accepted'.

    K distinct sessions in one direction promote, M demote a rung. **Both** directions count
    distinct sessions, and an outcome with no `session_id` moves neither threshold - otherwise
    one caller repeating itself could promote or retire a guard on its own. A `reason` is
    stored as a learned exception that narrows the guard.

    Returns the updated guard, or None if the id is unknown. Raises `guards.LedgerBusy` when the
    vault lock could not be taken, because a lifecycle decision that was not written must not be
    reported as one. This is how reality falsifies a wrong guard - memory proposes, reality
    disposes."""
    return _guards.feedback(guard_id, outcome, session_id=session_id, reason=reason)


def guard_outcomes(guard_id: str) -> dict | None:
    """What a guard has actually earned: per-outcome counts, precision and override rate with
    Wilson intervals, distinct supporting and opposing sessions, and the lifecycle verdict
    those imply.

    `fired` is deliberately not an input. Displaying a warning is not evidence that it helped,
    and a loop that treated it as evidence would confirm every guard it ever created.
    """
    guard = next((g for g in _guards.load_guards() if g.get("id") == guard_id), None)
    if guard is None:
        return None
    summary = _outcomes.summary(guard)
    summary["verdict"] = _outcomes.verdict(guard, promote_at=_guards.K_PROMOTE,
                                           retire_at=_guards.M_RETIRE)
    return summary


def inbox(project: str | None = None) -> dict:
    """The intervention inbox as data: guards by status with what each has earned,
    unresolved contradictions, and stale facts (guards whose source note is gone, notes
    nobody has re-confirmed). The screen `nevertwice-inbox` renders - one place to see
    everything the memory is currently asserting on your behalf."""
    return _inbox.build(project)


def inbox_action(action: str, target: str, *, reason: str | None = None,
                 message: str | None = None, promote: bool = False,
                 session_id: str | None = None) -> dict:
    """Apply one inbox action: approve · edit · override · retire · confirm.

    Returns `{ok, detail, changed}` where `changed` lists the files written, so the
    round-trip into the store is checkable rather than asserted - every action lands in
    `guards.json` or in the note's own Markdown frontmatter and shows up in `git diff`.

    An operator's opinion is recorded as an operator's opinion: `approve` records one honest
    `accepted` outcome from one session and does **not** promote, because promotion needs K
    distinct sessions. `promote=True` and `retire` force the status and stamp it
    `promoted_by`/`retired_by: operator` with the reason, rather than manufacturing evidence
    the guard never earned.
    """
    if action == "approve":
        return _inbox.approve(target, session_id=session_id, promote=promote, reason=reason)
    if action == "override":
        return _inbox.override(target, reason or "", session_id=session_id)
    if action == "retire":
        return _inbox.retire(target, reason=reason)
    if action == "edit":
        return _inbox.edit(target, message or "")
    if action == "confirm":
        return _inbox.confirm(target)
    return {"ok": False, "detail": f"unknown action {action!r}; "
                                   f"expected one of {', '.join(_inbox.ACTIONS)}",
            "changed": []}


def anticipate(trajectory: str, project: str | None = None, *, k: int = 1,
               use_embeddings: bool = False) -> list[dict]:
    """Active memory, axis B - predict the failure the current `trajectory` (the plan / files /
    recent steps the agent is about to act on) is heading toward, by resemblance to past
    mistakes. Returns up to `k` `{stem, risk, title, message}` above an adaptive threshold, or
    `[]` (SILENT, 0 tokens) - one precise warning, never a dump; token spend ∝ predicted risk.
    Lexical by default; `use_embeddings=True` adds a semantic blend when the embedder is free.
    Pair with `guard_feedback`-style `anticipate` feedback to keep a cry-wolf predictor quiet."""
    return _anticipate.anticipate(trajectory, project, k=k, use_embeddings=use_embeddings)


def anticipate_feedback(mistake_stem: str, outcome: str) -> dict:
    """Adapt axis B: `outcome` ∈ {'helped','false_alarm'}. A false alarm raises that failure
    mode's firing bar (Popperian - a cry-wolf predictor goes quiet); 'helped' keeps it
    sensitive. Returns the updated per-failure state; anything else raises ValueError rather
    than returning the zeroed state a caller reads as a successful first record."""
    return _anticipate.feedback(mistake_stem, outcome)


def guards_generate(project: str | None = None, *, limit: int | None = None) -> int:
    """Distill guards from the vault's mistake notes (sleep-time, off the hot path); returns
    how many new guards were actually WRITTEN to the ledger - 0 when the vault lock was busy,
    and fewer than minted when another writer installed part of them meanwhile. Idempotent.
    Uses the cloud/Ollama router for precise patterns with a deterministic fallback."""
    return _guards.generate_from_vault(project, limit=limit)


def remember(title: str, *, project: str, type: str = "pattern",
             description: str = "", prevention: str = "", tags=(),
             supersedes: str = "", entities=(), relations=None,
             embed: bool = True) -> str | None:
    """Write one typed memory note and return its stem, or None if it was rejected
    as a prompt-injection payload. `type` ∈ {pattern, mistake, decision}. Embeds
    immediately when the embedder is free (so it is recallable at once); otherwise
    the note is immediately available to lexical recall and folded into semantic
    recall on the next embed run. `embed=False` explicitly skips model work while
    still registering the text for immediate search.
    `entities` (tools/concepts/files) feed the entity knowledge graph.

    Raises ValueError on bad arguments and RuntimeError if the vault lock is busy."""
    if type not in m.TYPED_TYPES:
        raise ValueError(f"type must be one of {sorted(m.TYPED_TYPES)}")
    if not project or not title:
        raise ValueError("project and title are required")
    # One write path (review 2026-08 G7): this used to re-implement remember_lessons
    # for the single-item case - same lock, same write, same embed/index/commit tail -
    # and every write-path fix had to be made twice (both docstrings carry the same
    # "gating on embedder_available left the note invisible" scar). Now it is
    # argument validation plus delegation.
    ent = entities.split(",") if isinstance(entities, str) else list(entities or [])
    stems = remember_lessons([{"type": type, "title": title,
                               "description": description or "",
                               "prevention": prevention or "",
                               "tags": tags, "supersedes": supersedes or "",
                               "entities": ent,
                               "relations": list(relations or [])}],
                             project=project, embed=embed)
    return stems[0] if stems else None


def remember_lessons_aligned(lessons, *, project: str, embed: bool = True) -> list:
    """Write a BATCH of agent-extracted lessons - the turnkey "the agent is the
    extractor" path (#34). No separate extraction model runs: the agent (Claude Code
    or any LLM) decides what it learned, emits structured lessons, and this persists
    them through the same write path as `remember()`. Each lesson is a dict with keys
    `type` (pattern|mistake|decision), `title`, and optional `description`,
    `prevention`, `tags`, `supersedes`. Returns ONE entry per input lesson, in the input's
    own order: the written stem, or `None` where the lesson was malformed, untitled, or
    rejected as injection-shaped (skipped, not raised). The alignment is the point - see
    `remember_lessons` for the filtered list.

    One vault lock / one index rebuild / one git commit for the whole batch - so an
    agent recording five lessons at end-of-task doesn't produce five commits. Empty
    list → no-op. Raises RuntimeError only if the vault lock can't be acquired."""
    if not project:
        raise ValueError("project is required")
    proj = m.slug_project(project)
    lessons = list(lessons or [])
    valid = []
    for i, ln in enumerate(lessons):
        if not isinstance(ln, dict):
            continue
        title = (ln.get("title") or "").strip()
        typ = (ln.get("type") or "pattern").strip()
        if not title or typ not in m.TYPED_TYPES:
            continue
        valid.append((i, typ, title, ln))
    if not valid:
        return [None] * len(lessons)
    already_owned = m.holds_lock()
    if not already_owned and not m.acquire_lock(timeout_s=60):
        raise RuntimeError("vault busy (lock held by another process) - try again")
    try:
        date = datetime.now().strftime("%Y-%m-%d")
        out: list = [None] * len(lessons)
        written, embed_recs = [], []
        for idx, typ, title, ln in valid:
            raw_tags = ln.get("tags") or ()
            tag_list = m._norm_tags(raw_tags.split(",") if isinstance(raw_tags, str)
                                    else list(raw_tags))
            item = {"title": title, "description": ln.get("description") or "",
                    "prevention": ln.get("prevention") or "",
                    "supersedes": ln.get("supersedes") or "",
                    "entities": ln.get("entities") or [],
                    "relations": ln.get("relations") or []}
            if embed:
                stem = m.write_typed_note(m.TYPE_FOLDER[typ], item, proj, date, tag_list, typ)
            else:
                stem = m.write_typed_note(m.TYPE_FOLDER[typ], item, proj, date, tag_list, typ, embed=False)
            if stem:                       # None == rejected (injection-shaped) - skip it
                out[idx] = stem
                written.append(stem)
                embed_recs.append((stem, typ, proj, title,
                                   item["description"], item["prevention"]))
        if embed_recs:
            # vectors when an embedder is up, else text-only (still FTS-recallable, #32)
            if embed:
                indexed = m.update_embeddings(embed_recs)
            else:
                indexed = m.register_note_text(embed_recs)
            if indexed is False:
                raise m.CacheWriteUnavailable(
                    "Memory notes were saved, but search index publication is incomplete; "
                    "preserve the memory files and inspect the storage before retrying.")
        if written:
            m.rebuild_index()
            m.git_autocommit()
        return out
    finally:
        if not already_owned:
            m.release_lock()


def remember_lessons(lessons, *, project: str, embed: bool = True) -> list[str]:
    """The written stems, in order, for a BATCH of agent-extracted lessons - the turnkey
    "the agent is the extractor" path (#34). See `remember_lessons_aligned`, of which this is
    the filtered view: malformed, untitled and injection-shaped lessons are skipped, not raised,
    so the result can be SHORTER than `lessons` and its positions do not line up with the input.

    A caller that needs to know which lesson a stem came from - an importer carrying provenance,
    say - must use `remember_lessons_aligned`: `migrate.apply` paired these two lists with `zip`
    and stamped every note after the first skip with another record's author and source reference
    (T1 review 2026-09-19)."""
    return [s for s in remember_lessons_aligned(lessons, project=project, embed=embed) if s]


def capture_session(text: str, *, project: str | None = None,
                    agent: str | None = None, session_id: str | None = None,
                    cwd: str | None = None, trigger: str = "ingest",
                    date: str | None = None, embed: bool = True) -> dict:
    """Extract memory from a finished agent session: the same extraction →
    Patterns/Mistakes/Decisions → Context → embeddings pipeline the live hook and
    `ingest.py` run, tagged with `agent`. Returns a summary dict:
    `{stored, project, agent, patterns, mistakes, decisions, session_id}`.

    A stable `session_id` makes re-ingestion idempotent. `date` (ISO `YYYY-MM-DD` or full
    ISO timestamp, slash/LME, LoCoMo, or BEAM unambiguous date) says when the session
    happened - an importer of old transcripts places its facts in time, and `as_of` can then
    answer for that time; default today.
    Needs an LLM backend (cloud key or local Ollama) unless `NEVERTWICE_EXTRACT_MODE=episodic`;
    raises RuntimeError if none is reachable or the vault lock is busy, ValueError on empty
    text, malformed date, or contradictory mode config. `embed=False` registers episodic text
    without calling the embedding model in `episodic` mode.
    Raises `CacheReadUnavailable` when a required cache read cannot be admitted."""
    if not text or not text.strip():
        raise ValueError("empty transcript text")
    if date is not None:
        parsed_date = _temporal._parse_timestamp_with_precision(date)
        if parsed_date is None:
            raise ValueError(
                f"date must be an unambiguous ISO, slash/LME, LoCoMo, or BEAM date/timestamp, got {date!r}"
            )
        dt_val, has_time = parsed_date
        date = dt_val.isoformat() if has_time else dt_val.date().isoformat()
    agent = (agent or m.DEFAULT_AGENT).strip() or m.DEFAULT_AGENT
    cwd = cwd or os.getcwd()
    sid = session_id or f"ingest-{uuid.uuid4().hex[:16]}"
    if not m.capture_backend_available():
        raise RuntimeError("no LLM backend (cloud key unset + Ollama down)")
    if not m.acquire_lock(timeout_s=120):
        raise RuntimeError("could not acquire vault lock - another process is busy")
    try:
        m.VAULT.mkdir(parents=True, exist_ok=True)
        db = m.load_processed()
        run_log: list[dict] = []
        extra = {"embed": False} if embed is False else {}
        ok = m.process_session(sid, cwd, "", trigger, db, run_log=run_log,
                               agent=agent, transcript_text=text,
                               project_override=project, timestamp=date, **extra)
        if ok:
            m.rebuild_index()
            m.archive_old_sessions()
            m.archive_old_typed()
            m.prune_processed_db(db)
            m.git_autocommit()
        r = run_log[-1] if run_log else {}
        return {"stored": bool(ok), "project": r.get("project", project),
                "agent": agent, "patterns": r.get("patterns", 0),
                "mistakes": r.get("mistakes", 0), "decisions": r.get("decisions", 0),
                #: What the extractor proposed, and how much of it the write path refused.
                #: A caller that sees three zeros cannot otherwise tell "nothing was produced"
                #: from "everything produced was rejected", and a measurement built on the
                #: first when the second is true reports a property of the workload where
                #: there is a defect.
                "proposed": r.get("proposed", {}), "refused": r.get("refused", {}),
                "quarantined": r.get("quarantined", {}), "skipped": r.get("skipped", {}),
                "off_topic": r.get("off_topic", {}), "relevant": r.get("relevant"),
                "session_id": sid}
    finally:
        m.release_lock()


def write_agents_md(project: str, target_dir=None):
    """Interop (M-13): write/refresh the `## Memory (Nevertwice)` block in a project's
    AGENTS.md so any AGENTS.md-reading tool (Codex, Cursor, …) sees the project card.
    Returns the path written."""
    import interop as _interop
    return _interop.write_agents_md(project, target_dir or os.getcwd())


def okf_index():
    """Interop (M-14): export the store's OKF index (the draft knowledge-interchange
    format), so other tools can read what this memory knows. Returns the path written."""
    import interop as _interop
    return _interop.write_okf_index()


def session_ledger(session_id: str, *, persist: bool = False) -> _session_delta.SessionDeltaLedger:
    """Create a session-scoped delta ledger (optionally backed by `.prompt_recall/<sid>.json`)."""
    state_path = m._prompt_recall_state_path(session_id) if persist else None
    return _session_delta.SessionDeltaLedger(session_id, state_path=state_path)


def session_recall(
    query: str,
    project: str | None = None,
    *,
    session_id: str | None = None,
    ledger=None,
    k: int = 5,
    max_chars: int = 1200,
    coverage_gate: bool | str = True,
    compact: bool = True,
    persist: bool = False,
    rerank: bool = False,
    xrerank: bool | None = None,
    expand_relations: bool = False,
    max_expand: int = 5,
) -> dict:
    """Recall unseen lessons for a session with coverage abstention and compact delta rendering.

    Leaves `api.recall()` and `RetrievalHit` dicts unchanged. Only stems actually admitted
    within `max_chars` are marked delivered in `ledger`.
    """
    if ledger is None:
        ledger = session_ledger(session_id or "default", persist=persist)
    is_prefix = not ledger.prefix_emitted
    if not query or not query.strip():
        ledger.abstained_turns += 1
        return {
            "text": "", "hits": [], "delivered_stems": [], "skipped_seen": 0,
            "abstained": True, "reason": "empty_query", "is_prefix": is_prefix, "chars": 0,
        }
    fetch_k = max(1, int(k)) + len(ledger.delivered_stems)
    raw_hits = recall(
        query, project=project, k=fetch_k, rerank=rerank, xrerank=xrerank,
        expand_relations=expand_relations, max_expand=max_expand,
    )
    if not raw_hits:
        ledger.abstained_turns += 1
        return {
            "text": "", "hits": [], "delivered_stems": [], "skipped_seen": 0,
            "abstained": True, "reason": "no_hits", "is_prefix": is_prefix, "chars": 0,
        }
    unseen, skipped_seen = ledger.filter_unseen(raw_hits)
    if not unseen:
        ledger.abstained_turns += 1
        return {
            "text": "", "hits": [], "delivered_stems": [], "skipped_seen": skipped_seen,
            "abstained": True, "reason": "all_seen", "is_prefix": is_prefix, "chars": 0,
        }
    kept, _dropped = _session_delta.filter_by_coverage(
        query, unseen, mode=coverage_gate
    )
    kept = kept[:max(1, int(k))]
    if not kept:
        ledger.abstained_turns += 1
        return {
            "text": "", "hits": [], "delivered_stems": [], "skipped_seen": skipped_seen,
            "abstained": True, "reason": "coverage_abstain", "is_prefix": is_prefix, "chars": 0,
        }
    if compact:
        text, admitted = _session_delta.format_compact_coding_pack(
            kept, max_chars=max_chars, is_prefix=is_prefix
        )
    else:
        has_ep = any(str(r.get("stem") or "").startswith("episode-") for r in kept)
        meta = m.load_embed_cache() if has_ep else None
        text, admitted = _evidence._format_evidence_pack_with_admitted(
            kept, max_chars=max_chars, metadata=meta, include_guidance=False
        )
    if not text or not admitted:
        ledger.abstained_turns += 1
        return {
            "text": "", "hits": [], "delivered_stems": [], "skipped_seen": skipped_seen,
            "abstained": True, "reason": "budget_abstain", "is_prefix": is_prefix, "chars": 0,
        }
    stems = [h["stem"] for h in admitted if h.get("stem")]
    ledger.mark_delivered(stems, bump_turn=True)
    return {
        "text": text,
        "hits": admitted,
        "delivered_stems": stems,
        "skipped_seen": skipped_seen,
        "abstained": False,
        "reason": "ok",
        "is_prefix": is_prefix,
        "chars": len(text),
    }


def coding_session_recall(
    query: str,
    project: str | None = None,
    *,
    session_id: str | None = None,
    ledger=None,
    ast_map: str = "",
    repo_rules: str = "",
    k: int = 5,
    static_max_chars: int = 700,
    delta_max_chars: int = 500,
    total_max_chars: int | None = 1200,
    coverage_gate: bool | str = True,
    persist: bool = False,
    rerank: bool = False,
    xrerank: bool | None = None,
) -> dict:
    """TRIZ X2 coding recall: cache-stable static prefix + compact dynamic episodic delta.

    Leaves `api.recall()` and `api.session_recall()` unchanged. Returns the dict
    from `session_delta.split_coding_injection(...)` plus `abstained`/`reason`.
    """
    if ledger is None:
        ledger = session_ledger(session_id or "default", persist=persist)
    kept: list[dict] = []
    skipped_seen = 0
    reason = "empty_query"
    if query and query.strip():
        fetch_k = max(1, int(k)) + len(ledger.delivered_stems)
        raw_hits = recall(
            query, project=project, k=fetch_k, rerank=rerank, xrerank=xrerank,
        )
        if not raw_hits:
            reason = "no_hits"
        else:
            unseen, skipped_seen = ledger.filter_unseen(raw_hits)
            if not unseen:
                reason = "all_seen"
            else:
                covered, _ = _session_delta.filter_by_coverage(
                    query, unseen, mode=coverage_gate
                )
                if not covered:
                    reason = "coverage_abstain"
                else:
                    kept = covered[:max(1, int(k))]
                    reason = "ok"
    res = _session_delta.split_coding_injection(
        kept,
        ledger=ledger,
        ast_map=ast_map,
        repo_rules=repo_rules,
        static_max_chars=static_max_chars,
        delta_max_chars=delta_max_chars,
        total_max_chars=total_max_chars,
    )
    res["skipped_seen"] = skipped_seen + int(res.get("skipped_seen") or 0)
    if not res["dynamic_delta"] and reason == "ok":
        reason = "budget_abstain"
    if not res["dynamic_delta"]:
        ledger.abstained_turns += 1
    res["abstained"] = not bool(res["dynamic_delta"])
    res["reason"] = reason if not res["dynamic_delta"] else "ok"
    return res
