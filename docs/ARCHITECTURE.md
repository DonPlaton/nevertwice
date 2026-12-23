# Architecture

Nevertwice turns finished agent sessions into durable, recallable knowledge, stored
as plain markdown under git. There is no server and no database in the core path:
just files, embeddings, and a thin engine.

## Data flow

```mermaid
flowchart TD
    A[Agent session] -->|Claude Code hooks| H(memory_hook.py)
    A2[Other agent] -->|ingest.py / MCP| H
    H --> X{extract\n(cloud-first, local fallback)}
    X -->|redact secrets| N[Typed notes\nMistakes / Patterns / Decisions]
    H -->|all-domain, redacted chunks| EP[Episodic evidence\nEpisodes/ Markdown]
    X --> C[Per-project card\nContext/&lt;project&gt;.md]
    N --> E[Embeddings\nbge-m3, local]
    EP --> E
    N & EP & C & E --> S[(markdown + git store\n~/.nevertwice)]
    S -->|SessionStart| I1[Inject project card + relevant facts]
    S -->|UserPromptSubmit| I2[Task-aware recall by prompt text]
    S -->|on demand| I3[memory_search / MCP memory_search]
    I1 & I2 & I3 --> A
    S -.optional accelerator.-> Q[(SQLite index\nFTS5 + vectors)]
```

## Components

| Module | Role |
|---|---|
| `config.py` | Cross-platform, env-driven paths & settings (`NEVERTWICE_*`). |
| `memory_hook.py` / `_engine.py` / `_engine_*.py` | One shared engine namespace: the entrypoint loads ordered source parts for event dispatch, extraction, note writing, supersession, retrieval, injection and locking. The parts are not independently imported modules. |
| `mcp_server.py` | Zero-dep MCP stdio server → any MCP client. |
| `memory_search.py` | On-demand recall (shared `search_core`), BM25 lexical fallback across degraded/CPU routes, and per-result `low_confidence` propagation (including assistant-context evidence). |
| `modes.py` | Content-based extraction mode selection (`code`, `all`, `auto`) and explicit offline zero-LLM `episodic` mode validation. |
| `evidence.py` | Pure opt-in `rel_sess` evidence-pack renderer with rank-first admission under `max_chars` and a compact chronological date index (does not alter default `api.recall()` ordering). |
| `graph.py` | Entity + typed-relation knowledge graph over the notes (faceting, multi-hop, relation-aware recall, Mermaid/DOT/JSON export). Also the opt-in **Brain layer**: typed-entity index, per-entity timeline/evolution, and graph-centrality salience. |
| `remember.py` / `ingest.py` | Agent self-write / generic transcript ingestion. |
| `embed_index.py` | (Re)build the embedding cache or run offline `--text-only` index rebuilds without an embedder/LLM. |
| `episodic.py` / `episodic_store.py` | Deterministic dated/role-tagged chunks and their canonical atomic Markdown storage. No extra extraction or embedding call. |
| `consolidate_memory.py` | Sleep-time dedup + compaction + recurrence; stamps Brain-layer salience. |
| `principles.py` | Optional promotion of rules supported by multiple projects; retirement of unsupported universal notes. |
| `index_sqlite.py` | Optional SQLite scale-index (derived from markdown): FTS5 + vectors, plus the entity/relation graph tables for fast Brain-layer queries at scale. |
| `api.py` | The one-import Python surface (`recall`, `remember`, `guards_check`, …). |
| `capture.py` / `watch.py` | Wrap any LLM client in one line / polling daemon that mines other agents' session logs. |
| `guards.py` · `anticipate.py` · `causal.py` | Active Memory: executable guards (PreToolUse hot path, including `when`/`unless_line` context predicates), trajectory-resemblance warnings, induced causal graph (`what_breaks` / `counterfactual`). |
| `integrity.py` | **Graph laws.** Checks the knowledge graph against its own algebra: relation targets resolve, `rel` types are defined, the causal orientation is acyclic, no pair is asserted with a relation *and* its converse, `[[wikilinks]]` resolve. Also reports **vocabulary coherence** - drift between the relation types extraction writes and the ones the causal model reads. Read-only; `--strict` makes it a CI gate. |
| `lenses.py` / `emit.py` | **Refraction.** A small algebra of pure `store -> View` projections: relational primitives (`where` / `order_by` / `top` / `select`) plus semantic lenses a row-view cannot express - `falsification_frontier` (beliefs nearest to being wrong) and `causal_closure`. Emitters render one View as markdown, mermaid, JSON, or an Obsidian `.base`. |
| `receipt.py` | The SessionStart injection accounts for itself: what it cost, what the budget refused, what it saved. Never displaces content (appended into leftover room only). |
| `digest.py` / `dashboard.py` | Read-only rollups: what changed, the contradiction ledger; a self-contained HTML snapshot. |
| `docparse.py` | .docx / HTML / text intake for `ingest` (stdlib, size-capped). |
| `sync.py` + `merge.py` | Cross-machine git sync with a structured merge driver (concurrent edits to one note auto-resolve). |
| `integrations/` | LangChain / LlamaIndex retriever + memory adapters. |
| `manage_tasks.py` / `install.py` | Scheduling (Windows tasks / POSIX cron) and setup. |
| `research/` | Eval harness, temporal-graph prototype, contradiction scan. |

Same-project hook retrieval without a supplied cache reads index metadata and all
project rows in one SQLite transaction, then closes the connection before query
embedding. Vectors remain packed until each cosine calculation; MMR decodes only
its existing candidate window from those same bytes. Role eligibility belongs to
the captured scope, including when the whole request falls back to JSON. This
avoids losing semantic-only facts at an FTS cutoff, but full-scope ranking has
CPU cost that grows with project size. Cross-project, universal and supplied-cache
selection retain their previous candidate paths. Canonical Markdown checks and
the final context budget still apply after ranking.

The Claude JSONL reader retains string tool results as bounded `tool:` JSON records,
including the recorded call ID and error flag. It redacts secrets before clipping;
embedded line separators and markup delimiters remain data. The existing 2,000
character per-message body cap and 12,000 character default extraction transcript
cap still apply. A result-only session tail now reaches extraction, so actual input
and invocation counts can increase compared with the former discarded tail.
Nested or multimodal result blocks are not imported by this path. In all-domain
episodic parsing, only the generated tool format receives an explicit observation
label under the existing non-user context class. That label records provenance,
not verified correctness, and keeps conservative context eligibility.

PromptSubmit reserves its short note lines, sections and diagnostic notice before
using leftover space for complete descriptions of already shown, same-project
typed notes. Each complete form comes from the same file read as its short form;
ambiguous source metadata, headings or evidence roles prevent expansion. The
whole payload remains subject to the existing character cap. More delivered text
can still mean more tokens. Selection, ordering and stem-based session dedup stay
unchanged: a note shown briefly on an earlier turn is not reissued just because a
later turn has more room. SessionStart and on-demand readers keep their own caps.
Typed source text is redacted before body parsing and truncation so a manually
inserted credential cannot lose its recognition delimiters before sanitization.

Write-side duplicate comparison can reuse an already published vector on a retry.
The record must belong to an existing excluded typed stem in the same project and
type, match all current text fields and the effective embedding-input proof, and
carry a finite nonzero vector in the exact admitted cache generation. It still
compares the other candidates and applies the separate lossless-retirement check.
Cloud local-only abstention and ordinary embedding fallback remain unchanged;
dedup memo publication and pending pruning occur only after obtaining a vector.
The proof identifies the configured input and embedding space, not a provider's
immutable model revision or the provenance of arbitrary manually edited vectors.

Applying principle promotion holds the shared vault writer lock from the initial
cache check through retirement. A call from consolidation borrows its caller's
lock; only the operation that acquired a lock releases it. Standalone CLI lock
contention returns status 2; incomplete search publication returns status 3.
Dry runs retain their separate principle-vector cache behavior without publishing
canonical notes or the main search indexes.

Principle retirement removes the stem from SQLite as well as the JSON cache,
including when its JSON entry was already missing. SQLite deletion treats absent
legacy tables as optional, but an error deleting from an existing table rolls
back the whole SQL deletion. Pure deletion does not rebuild or decode vectors,
and also handles graph-only indexes. A failed publication preserves the archived
Markdown and reports the partial operation. Newly retired principles preserve
their original bytes in `Archive/Superseded/`, which embedding rebuilds exclude.
The filename allocator reserves those retired stems, so later valid promotion
uses a distinct identity and subsequent unchanged promotion refreshes that note.
Ordinary flat archives remain recallable; existing flat-archive principles are
not automatically reclassified. Failure to prepare the destination or move a note
leaves that note and its index entries intact, logs the failure, and is not counted
as a successful retirement.

## Knowledge model

- **Typed notes:** one fact per file: a *mistake* (with "how to avoid"), a *pattern*,
  or a *decision*. Filenames encode date + project + type + slug.
- **Episodic evidence (all-domain mode):** redacted dialogue chunks under `Episodes/`.
  Frontmatter records schema, stable identity, hashed session ownership and retrieval
  metadata; the Markdown body preserves the exact indexed text. Vectors stay derived.
  Atomic source writes precede cache updates and processed-session acknowledgment.
  Retries reuse identities; transcript growth and session-suffix collisions cannot
  overwrite earlier evidence. Code mode keeps its existing typed-note path.
- **Supersession:** exact complete payload repeats and explicit `supersedes`/`contradicts`
  can replace a note. A shared slug, number or similar embedding is not sufficient proof.
  Retired notes move to `Superseded/` and leave active recall.
- **Updates across sessions:** known or unknown session ownership does not authorize
  replacement. Identical generated description/prevention payloads can refresh their
  same-day notes, including siblings; unconfirmed changes remain separate. Unrecognized
  trailing Markdown prevents a destructive refresh. Similarity candidates require a
  separate conservative preservation check; maintenance applies the same full-text rule.
  In dense lexical neighborhoods, maintenance checks cached source equality before
  vector similarity; sparse neighborhoods retain similarity-first evaluation to avoid
  unnecessary file reads. Before applying a duplicate cluster, maintenance rereads all
  member identities. A missing, unreadable, pending or unequal source skips the entire
  cluster without transferring metadata or archiving its members. Direct editors can
  still race after this final check; the writer lock coordinates engine operations only.
- **Deferred explicit claims:** with `NEVERTWICE_EXPLICIT_RETIRE=judge`, a cross-title
  claim records `replacement_candidates` on the successor, naming exact target stems,
  with `replacement_payloads` binding each target and successor's full substantive text
  and scope. Editing either assertion or withdrawing the claim prevents its use; legacy
  unbound claims cannot authorize retirement. Metadata-only recurrence changes retain
  the binding. This is pending authority, not a completed `supersedes` edge. The existing judge and
  value guard still decide retirement. A negative verdict consumes the claim; the
  retirement carry consumes it atomically with provenance updates. Normal failed retirement
  restores the original successor bytes. Interruption after the carry preserves both
  sources but can require inspection and an explicit renewed claim. Unresolved successors
  stay available until their pending claims are handled. Maintenance also scans forward
  claims to recover a failed reverse stamp, deduplicating the same pair and respecting
  existing disputed state and judge budgets. This adds a maintenance header scan and
  can process an explicitly authorized pair that the old broken queue missed. Exact
  retries preserve pending targets and union newly authorized targets. Payload and
  authority are checked again after judging; uncooperative external editing is not
  covered by an atomic filesystem transaction. Recall budgets are unchanged.
- **RESOLVES edges:** a fix (decision/pattern) links to the bug it closed; the resolved
  mistake is flagged and de-emphasised in recall.
- **Project card:** a distilled, regenerated block (status · stack · open gotchas ·
  decisions · recurring) at the top of each `Context/<project>.md`; the high-signal
  injection surface.
- **Links:** notes cross-link with `[[wikilinks]]`; `graph.json` is the machine-readable
  graph. Obsidian can render both, but is not required.
- **Brain layer (opt-in):** a research/general profile turns the captured sessions into a
  self-wiring knowledge graph - typed entities, per-entity cards (a cross-project rollup),
  an evolution timeline, and graph-centrality salience. It is **pull-only**: stored under
  `Entities/` (never in the recall pool) and read on demand, so the token-bounded hot path
  is byte-for-byte unchanged when off. See [BRAIN_LAYER_DESIGN.md](BRAIN_LAYER_DESIGN.md).

Embedding rebuilds validate the episodic sources before replacing the live generation.
Legacy cache-only episodes are exported first, preserving their historical text and
annotations without certifying them as correct. Canonical provenance prevents a deleted
source from being resurrected from stale cache. Malformed sources and the existing
embedding-failure threshold abort a rebuild while retaining the previous usable cache.
Copying the Markdown/Git store retains the evidence needed to recreate episodic indexes.
The format uses JSON values in YAML-compatible frontmatter and requires no new dependency.
`Episodes/.gitattributes` disables Git newline conversion for the evidence files,
preserving their exact bytes across Windows checkouts without changing global settings.

This adds disk and Git history, not ordinary model or context tokens. Full re-embedding
includes these episodes and can therefore use more embedding quota than the old rebuild
that discarded them. An unchanged incremental migration reuses an existing valid vector.

## Retrieval

Automatic extraction mode is decided by `modes.resolve_mode` from transcript content;
explicit `code` / `all` settings override it. Raw and file ingestion classify the actual
dialogue, excluding the engine's generated working-directory frame. The extractor's filename or wrapper never selects
the domain. Automatic mode preserves the extractor's off-topic verdict; explicit all mode
retains its documented override.

The episodic tier adds date and role framing, resolved dates and bounded question carryover.
It does not infer another speaker's choices or current relationship status. Recall returns
each entry's own description; an unrelated note's country is not evidence for that entry.

**Calibrated score fusion** of the semantic signal (bge-m3 cosine) and the lexical signal
(BM25), recurrence-weighted, behind an abstention gate (`NEVERTWICE_FUSION=rrf` restores the
legacy rank fusion). The semantic side runs only if the local embedder answers a fast ping,
so a busy GPU degrades gracefully to BM25 lexical recall, then to recency; recall never blocks.
Every result carries the `low_confidence` invariant for query-low, lexical-only, or
assistant-context hits. `api.format_evidence_pack(...)` groups hits by session
in relevance order (`rel_sess`) with a budgeted chronological date index while preserving rank-first admission
under `max_chars`. Two opt-in second stages exist for deliberate search: a trained cross-encoder
(auto-on once its deps, a GPU-enabled torch build (`cuda` or `hip`), and cached model are present locally; see
[confirmatory-2026-12/README.md](confirmatory-2026-12/README.md) for why `NEVERTWICE_XRERANK=0` is
recommended by default pending further ablation, noting that the OFF default does not inherit ON-arm confirmatory claims) and a cloud-judge rerank.

## Privacy

Embeddings are local by default (Ollama); setting `NEVERTWICE_EMBED_PROVIDER` to a
cloud provider sends note and query text to that provider too (local-only projects
stay exempt). Extraction is cloud-first (configurable, e.g. a zero-retention
provider) or fully local. Secrets are regex-redacted before anything is written or
sent. Per-project routing (`NEVERTWICE_LOCAL_ONLY` / `NEVERTWICE_CLOUD_ONLY`)
keeps sensitive projects off the network entirely.

Injection-side: typed notes pass an unsafe-content check at write time, but that
check is deliberately narrow (legitimate prose about prompts and overrides must
survive), so every agent-facing payload built from note text is framed as *recalled
reference, not instructions* - the SessionStart card, the per-prompt recall, the
PreToolUse guard warning and the MCP `memory_search` result. The agent reads memory
as data, not as a directive channel.
