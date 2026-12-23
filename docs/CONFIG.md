# Configuration reference

**You do not need this file to run Nevertwice.** Everything auto-detects (see
[QUICKSTART.md](../QUICKSTART.md)); `install.py` prints the backend it chose. This page
is the full list of knobs for when you want to tune something. Every one is optional and
has a sensible default.

Set any of these in your shell environment or in a `.env` file next to the package /
at the repo root (see [`.env.example`](../.env.example)). `NEVERTWICE_*` is the canonical
prefix; the legacy `CLAUDE_MEMORY_*` names are still read for back-compat.

> Privacy note: `NEVERTWICE_LOCAL_ONLY` / `NEVERTWICE_CLOUD_ONLY` decide which projects may
> ever touch a cloud backend. They gate **both** extraction and the cloud embedder. See
> [Privacy & data routing](#privacy--data-routing).

---

## The ten you might actually touch

These are the only vars in [`.env.example`](../.env.example). Most people set zero of them.

| Variable | Default | What it does |
|---|---|---|
| `NEVERTWICE_CLOUD` | `auto` | Cloud extraction backend: `cerebras` / `groq` / `deepseek` / `gemini` / `none` / `auto` (picks whichever key is present, else local Ollama). |
| `CEREBRAS_API_KEY` · `GROQ_API_KEY` · `DEEPSEEK_API_KEY` · `GEMINI_API_KEY` | n/a | One key enables fast off-GPU extraction. None → local Ollama. |
| `NEVERTWICE_CLOUD_FALLBACK` | on | `0` (or `false` / `off` / `no`): a failed cloud extraction, or a cloud backend already marked down this run, is NOT replaced by local Ollama - the session returns empty and is counted (`fallback_refused` / `breaker_skips`). For benchmarks that pin one LLM. Ollama as the primary backend (no key) is unaffected. |
| `NEVERTWICE_HOME` | `~/.nevertwice` | Where the Markdown + Git store lives. `NEVERTWICE_VAULT` wins over it when both are set. Either may live in `.env`/`.secrets.env`: the env files load before the paths resolve, so a per-machine store location needs no code edit. |
| `NEVERTWICE_PROJECTS_ROOT` | `~/.claude/projects` | Host-agent transcript dir for the catch-up sweep. |
| `NEVERTWICE_PROJECT_ROOTS` | n/a | Extra roots whose git repos are tracked as projects (`os.pathsep`-separated). |
| `NEVERTWICE_EMBED_PROVIDER` | `ollama` | Embedder for semantic recall: `ollama` (local) / `openai` / `voyage` / `cohere` / `gemini`. |
| `NEVERTWICE_EMBED_MODEL` | per-provider | Override the embedding model (e.g. `text-embedding-3-small`). |
| `OPENAI_API_KEY` · `VOYAGE_API_KEY` · `COHERE_API_KEY` | n/a | Key for the matching cloud embedder (Gemini reuses `GEMINI_API_KEY`). |

**Why the default embedder is still `bge-m3`, and not the model we fine-tuned for this.** A
LoRA fine-tune trained on this project's own store beat stock `bge-m3` on that store by a wide
margin, and then did not transfer: on an external held-out set its gain does not resolve - the
confidence interval crosses zero. Four attempts to widen it - hard-negative mining,
distillation, Matryoshka training and a large increase in adapter capacity - each missed a
threshold declared before it ran and were deleted, and dimension truncation costs recall while
buying nothing a naive truncation does not. The default moves when an external benchmark
separates the two, and not before. Figures and method:
[`research/EMBED_HELDOUT_BASELINE.md`](../research/EMBED_HELDOUT_BASELINE.md) and the
`EMBED_*` pages beside it.

Everything below is **advanced**: rarely needed, safe to ignore.

---

## Extraction backends (cloud LLM, with local Ollama fallback)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_CEREBRAS_MODEL` | `gpt-oss-120b` | Cerebras model. |
| `NEVERTWICE_GROQ_MODEL` | `llama-3.3-70b-versatile` | Groq model. |
| `NEVERTWICE_DEEPSEEK_MODEL` | `deepseek-v4-flash` | DeepSeek model. |
| `NEVERTWICE_GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model. |
| `CEREBRAS_URL` · `GROQ_URL` · `DEEPSEEK_URL` · `GEMINI_URL` | provider default | Override the API endpoint (self-host / proxy). |
| `NEVERTWICE_GEMINI_TIMEOUT` / `_RETRIES` / `_BACKOFF` | `60` / `2` / `2.0` | Gemini HTTP retry policy. |

## Local models (Ollama)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_MODEL` | `qwen3:8b` | Local extraction model (fallback, or primary if no cloud key). Bigger public tags (`qwen3:14b`, `qwen3:30b-a3b`, `qwen3:32b`) extract better with more VRAM. |
| `OLLAMA_URL` | `http://127.0.0.1:11434/api/generate` | Generation endpoint. |
| `OLLAMA_EMBED_URL` | `http://127.0.0.1:11434/api/embed` | Embedding endpoint. |
| `OLLAMA_TAGS_URL` | `http://127.0.0.1:11434/api/tags` | Liveness/model-list endpoint. |
| `NEVERTWICE_TIMEOUT` / `_RETRIES` / `_RETRY_BACKOFF` | `120` / `2` / `1.5` | Ollama call retry policy. |

## Embedding / semantic recall

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_EMBED_BASE_URL` | n/a | Any OpenAI-compatible `/v1/embeddings` host (together / deepinfra / localai). |
| `NEVERTWICE_EMBED_TIMEOUT` | `20` | Per-embed HTTP timeout (s). |
| `NEVERTWICE_EMBED_PREFIX` | `0` | Enable nomic-style task prefixes (asymmetric embedders). |
| `NEVERTWICE_EMBED_DOC_PREFIX` | `search_document: ` | Doc-side prefix when enabled. |
| `NEVERTWICE_EMBED_QUERY_PREFIX` | `search_query: ` | Query-side prefix when enabled. |
| `NEVERTWICE_EMBED_QUANT` | n/a | `binary` packs the scale-index as 1-bit sign codes: 16x smaller than the float16 default, ~lossless recall (R@5 0.802 to 0.796 on LongMemEval), and a popcount scan that stays instant into six figures of notes. For very large vaults. The float32 cache is unchanged; switching just rebuilds the index. See `research/QUANTIZATION.md`. |

After switching provider/model, re-embed once: `python nevertwice/embed_index.py --rebuild`.
The cache self-invalidates: recall stays on lexical until the rebuild, never wrong.
After setting `NEVERTWICE_EMBED_QUANT`, rebuild the index once the same way.

## Retrieval & ranking

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_FUSION` | `calibrated` | The shipped ranker: calibrated score fusion (z-normalise each signal, combine magnitudes). `rrf` falls back to reciprocal rank fusion. See `research/RETRIEVAL_FUSION.md`. |
| `NEVERTWICE_FUSION_SEM_WEIGHT` | `1.0` | Dense (semantic) weight in calibrated fusion; the lexical weight is fixed at one. Re-swept on whole-session vectors with the stemmed lexical arm (`research/fusion_sweep.py`); the curve is on `research/RETRIEVAL_FUSION.md`. |
| `NEVERTWICE_LEXICAL_MORPHOLOGY` | `1` | Stop words out and stems in on the lexical signal (BM25 and the FTS5 index): Porter for English, Snowball for Russian, pure Python. `0` restores raw tokens; the SQLite index is rebuilt once either way. Measured in `research/LEXICAL_MORPHOLOGY.md`. |
| `NEVERTWICE_RECUR_FUSION_BOOST` | `0.02` | Recurrence tiebreak scaled to the calibrated (0,1) score range (inert on a no-recurrence corpus). |
| `NEVERTWICE_RANKER` | `hybrid` | Legacy RRF path / signal selector: `hybrid` (RRF) / `semantic` / `lexical`. Only active when `NEVERTWICE_FUSION=rrf` or `posterior`. |
| `NEVERTWICE_SEM_WEIGHT` | `2.0` | Semantic weight in the **RRF** fusion (distinct from `NEVERTWICE_FUSION_SEM_WEIGHT`). |
| `NEVERTWICE_SIM_FLOOR` | `0.40` | Min cosine to consider a semantic hit. |
| `NEVERTWICE_RETRIEVAL_K` | `5` | Candidates returned for on-demand search. |
| `NEVERTWICE_RETRIEVAL_EMBED_TIMEOUT` | `5` | Embed timeout during retrieval (s). |
| `NEVERTWICE_CONF_FLOOR` | `0.6` | Abstention floor: below this, "no confident match". |
| `NEVERTWICE_CONFIDENT_MARGIN` | `0.15` | Margin between top-1 and top-2 to call a result confident. |
| `NEVERTWICE_NEAR_FLOOR` | `0.15` | Near-duplicate / proximity floor. |
| `NEVERTWICE_AMBIGUITY_K` | `15` | Pool size used to judge query ambiguity. |
| `NEVERTWICE_RERANK` | `0` | Cloud-judge rerank for on-demand search (opt-in). |
| `NEVERTWICE_RERANK_POOL` | `15` | First-stage pool size fed to the reranker. |
| `NEVERTWICE_XRERANK` | `auto` | Trained cross-encoder rerank. `auto` = on once the `[reranker]` deps are installed, a GPU-enabled torch build (`cuda` or `hip`) is present, AND the model is in the local HF cache (device visibility is checked lazily at load time; one `=1` run downloads it); `1`/`0` forces it. Note: the 2026-12 held-out `k=10` evaluation did not confirm a general advantage over disabling reranking; set `NEVERTWICE_XRERANK=0` unless opting in for tight budgets (OFF does not inherit ON-arm confirmatory claims; changing the code default is deferred to v3.2). |
| `NEVERTWICE_XRERANK_MODEL` | `BAAI/bge-reranker-v2-m3` | Cross-encoder model. |
| `NEVERTWICE_XRERANK_MAXLEN` | `512` | Cross-encoder max sequence length. |

## Recurrence / salience prior

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_ADAPTIVE_RECUR` | `1` | Adaptive recurrence scaling (inert on a no-recurrence corpus). |
| `NEVERTWICE_RECUR_BOOST` | `0.03` | Score boost per recurrence. |
| `NEVERTWICE_RECUR_RRF_BOOST` | `0.0003` | Recurrence boost inside RRF. |
| `NEVERTWICE_RESOLVED_WEIGHT` | `0.6` | Down-weight for already-resolved (superseded) notes. |

## Recall on each prompt (task-aware)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_PROMPT_RECALL` | `1` | Recall relevant lessons on every prompt. |
| `NEVERTWICE_PROMPT_RECALL_MODE` | `smart` | `smart` / `once` / `every`. |
| `NEVERTWICE_PROMPT_RECALL_K` | `3` | Lessons injected per prompt. |
| `NEVERTWICE_PROMPT_RECALL_MAX` | `6` | Hard ceiling per session. |
| `NEVERTWICE_PROMPT_RECALL_MIN_CHARS` | `16` | Skip recall for trivially short prompts. |
| `NEVERTWICE_PROMPT_RECALL_ALIVE_TIMEOUT` | `1` | Embedder liveness ping budget (s). |
| `NEVERTWICE_PROMPT_RECALL_EMBED_TIMEOUT` | `2` | Embed budget per prompt (s). |

## Injection / context budget

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_INJECT` | `1` | Inject the project card + lessons at SessionStart. |
| `NEVERTWICE_INJECT_BUDGET_CHARS` | `2200` | Char budget for injected memory (bounds the WHOLE payload). |
| `NEVERTWICE_INJECT_RECEIPT` | `1` | Append the one-line injection receipt (cost / lessons held back by the budget / tokens saved). `0` makes the payload byte-identical to a receipt-less build. |
| `NEVERTWICE_PROJECT_CARD` | `1` | Maintain & inject the per-project card. |
| `NEVERTWICE_CARD_MAX_ITEMS` | `5` | Max items per card section. |
| `NEVERTWICE_CONTEXT_MAX_BYTES` | `12000` | Byte cap for `Context/<project>.md`. |
| `NEVERTWICE_CONTEXT_KEEP_RECENT` | `12` | Recent entries kept verbatim before compaction. |
| `NEVERTWICE_CONTEXT_KEEP_MIN` | `3` | Minimum entries always kept. |
| `NEVERTWICE_CONTEXT_LINKS_MAX` | `60` | Max `[[wikilinks]]` tracked per context. |
| `NEVERTWICE_USER_MODEL` | `1` | Maintain the cross-project user profile. |

## Forgetting / retention

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_ARCHIVE_DAYS` | `30` | Move Sessions/ notes to Archive after N days. |
| `NEVERTWICE_TYPED_ARCHIVE_DAYS` | `90` | Move typed notes (patterns/mistakes/decisions) to `Archive/` after N days. Only the live folders shrink: an archived note keeps its vector and index row and stays recallable, aged by the ranking's decay (B2). |
| `NEVERTWICE_PRUNE_DAYS` | `90` | Prune horizon for stale candidates. |
| `NEVERTWICE_DECAY_HALFLIFE` | `365` | Salience half-life (days). |
| `NEVERTWICE_DECAY_FLOOR` | `0.5` | Minimum decayed salience. |
| `NEVERTWICE_MAX_LIVE_PER_PROJECT` | `0` | `0`=off; >0 archives lowest-salience excess (submodular cap). |

## Cross-project transfer

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_CROSS_PROJECT` | `all` | C8 (2026-09-24): default reverted to `all` - Q5's gates did not hold ([`research/Q5_PRINCIPLE_LAYER.md`](../research/Q5_PRINCIPLE_LAYER.md): G5.1 VOID/underpowered, G5.3 not distinguishable, G5.5 not measured), so under PREREG-Q3Q5:83-85 the merge default is the pre-Q5 behaviour. `off` (`0`) - no cross-project section at all. `all` (`1`, unset, or empty, DEFAULT) - every OTHER project's own notes, shown labelled with their source project (the original, unrestricted behaviour). `universal` - ONLY the synthetic `universal` project's notes: lessons the sleep-time promoter (`nevertwice/principles.py`) de-identified (`principle_scan`) and found independently recurring across >=2 different projects; OPT-IN, together with `NEVERTWICE_PRINCIPLE=1` below (the promoter has nothing to promote if the extractor was never asked for a `principle` field). A project's own notes never reach another project through this path in `universal` mode. An unrecognised value degrades to `all` with one logged warning. |
| `NEVERTWICE_PRINCIPLE` | `0` | C8 (2026-09-24): default reverted to `0` (off), same reasoning as `NEVERTWICE_CROSS_PROJECT` above. `1` asks the extractor for a de-identified, project-independent `principle` sentence on pattern/mistake items (off = the schema line and its rubric are both fully omitted from the prompt). Set together with `NEVERTWICE_CROSS_PROJECT=universal` to opt into that mode. |
| `NEVERTWICE_PRINCIPLE_T` | `0.75` | Cosine threshold `principles.py`'s promoter clusters candidate principles at (`universal`-mode promotion only). G5.6 (`research/principle_twins.py`, `research/data/principle_twins_v1.json`, read on [`research/Q5_PRINCIPLE_LAYER.md`](../research/Q5_PRINCIPLE_LAYER.md)): 0/40 false merges, Wilson upper bound 0.088, merge recall 15/40; `0.75` is the floor of the swept range `[0.75, 0.95]`; the max negative cosine was not recorded. At `0.90` (the pre-C8 default) the same sweep merges 0/40 paraphrases - no benefit was ever measured at that threshold. |
| `NEVERTWICE_CROSS_K` | `2` | Max cross-project lessons. |
| `NEVERTWICE_CROSS_SIM_FLOOR` | `0.5` | Min similarity for a cross-project hit. |

## Scaling (large stores)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_PREFILTER_LIMIT` | `600` | FTS candidate limit for cross-project, universal and supplied-cache selection. Same-project hooks without a supplied cache scan the full project using packed vectors, preserving semantic-only evidence and the full confidence background. Their CPU cost grows with project size; this setting does not cap it. |
| `NEVERTWICE_GRAPH_HOPS` | `0` | Multi-hop graph expansion over `[[wikilinks]]` (0 = off). |
| `NEVERTWICE_RELATION_EXPAND` | `0` | Append up to N graph-connected lessons (reached by the top hits' typed relation edges) to the **SessionStart** card, so a bug also carries its fix. 0 = off (keeps injection precise + token-lean); never runs on the per-prompt path. See `docs/INTEGRATIONS.md` (entity graph). |

## Capture / sweep / ingest

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_AGENT` | `claude-code` | Agent label stamped on captured notes. |
| `NEVERTWICE_TRACK_ANY_PROJECT` | `1` | Track any git repo you work in, beyond the configured roots. |
| `NEVERTWICE_MAX_TRANSCRIPT` | `12000` | Max transcript chars sent to extraction. |
| `NEVERTWICE_EXTRACT_NUM_PREDICT` | `4096` | Output cap of every engine LLM call (Ollama `num_predict`, OpenAI-compatible `max_tokens`, Gemini `maxOutputTokens`). Derived from the input bound: 12,000 chars at about three chars a token is 4,000 tokens, and an extraction is shorter than its source. An answer that reaches the cap is used when its JSON is whole and counted `capped`; a cut one fails, counted `truncated`. |
| `NEVERTWICE_EXTRACT_MAX_ATTEMPTS` | `3` | Tries for a session whose extraction fails on its content (cut by the cap, unparsable, empty, blocked) before it is parked: marked processed with a `parked` reason and counted. A backend that is down is never counted - that session waits. |
| (doctor) `YIELD_WINDOW` | `10` | Not a variable - a declared constant in `doctor.py`. `doctor` WARNs when the last 10 relevant, non-trivial sessions were all extracted with no lesson proposed (telemetry `extraction_yield`). Derived, not tuned: with a pessimistic design bound of half of real sessions carrying no lesson, 0.5^10 < 0.001 false alarms per window. A second rule from the same bound catches a partial failure the run rule misses (one lesson in ten resets it): WARN at 40 or more empty of the last 50 (`YIELD_SHARE_WINDOW`, `YIELD_SHARE_MIN_EMPTY`; binomial tail 1.2e-5). |
| `NEVERTWICE_REMINE_MIN_GROWTH` | `1` | JSONL bytes a processed transcript must grow by before it is mined again. Any growth by default: a re-mine reads only the new region, and a floor of one extractor window lost the tail of every session that ended within it. |
| `NEVERTWICE_MAX_SWEEP_BYTES` | `10485760` | Per-file cap for the `--dir` sweep / `watch` (DoS guard). |
| `NEVERTWICE_SWEEP_DAYS` | `30` | Only sweep transcripts modified in the last N days. |
| `NEVERTWICE_SWEEP_CAP` | `8` | Max transcripts processed per SessionStart catch-up. |
| `NEVERTWICE_SWEEP_CAP_END` | `25` | Max transcripts processed per SessionEnd catch-up. |
| `NEVERTWICE_WATCH_MAX_PER_CYCLE` | `40` | Max transcripts the `watch` daemon mines per poll cycle. |
| `NEVERTWICE_TRUNCATE_HEAD_FRAC` | `0.4` | Fraction of a truncated transcript kept from the head (rest from the tail). |
| `NEVERTWICE_TRUNCATE_HEAD_CHARS` | n/a | Absolute head-char override for `truncate_smart` (wins over the fraction). |
| `NEVERTWICE_ENV_FILE` | n/a | Custom `.env` location (otherwise package/repo-root only). |
| `NEVERTWICE_DOTENV` | unset | `explicit` reads only `NEVERTWICE_ENV_FILE` and none of the fixed `.env` / `.secrets.env` files beside the package or at the clone root. A sandbox (`sandbox_guard.isolate()`) sets it, so a test never picks up a model pin or a key kept in those fixed files. |

## Memory domain (A6: personal/biographical memory & offline episodic mode)

Three modes. `code` is the coding-agent prompt every existing store was built with, unchanged.
`all` appends a compact rubric to the extraction prompt (personal, biographical, conversational
and technical facts are all relevant, and belong in `decisions`/`patterns` with their speaker,
exact numbers and dates), resolves relative dates against the session's own day, stamps every
note with `[Date: YYYY-MM-DD]`, and indexes dated speaker turns as a second, model-free recall
tier. `episodic` is an explicit offline mode that indexes dated episodic Markdown with **zero LLM
extraction calls** (bypasses `llm_available()` and `maintain_contexts()`), requires
`NEVERTWICE_EPISODIC_INDEX` not set to `0` (defaults to `1`), and never synthesizes today's date as a historical anchor for undated
imports. Read-side additions: a superseded or absorbed note carries one `[Prior <date>: <value>]`
line, and `api.recall()` leaves `telemetry.json` alone in a store marked read-only.

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_EXTRACT_MODE` | `auto` | `code` / `all` / `auto` / `episodic` / `code-episodic`. `auto` reads the transcript: code markers (`def `, `import `, `.py`, `git `, a fenced block, the hook's `Working directory:` header) mean `code`. A transcript the hook reads from disk always carries that header, so a personal store must set `all` or `episodic` explicitly; ingested text (`api.capture_session`, `ingest.py`) is classified on its own body. `episodic` and `code-episodic` perform zero LLM calls; `episodic` raises on contradictory `NEVERTWICE_EPISODIC_INDEX=0`, while `code-episodic` extracts deterministic coding failure signatures (`Mistakes/`) and falls back to `Episodes/` only when `NEVERTWICE_EPISODIC_INDEX` is enabled. |
| `NEVERTWICE_COVERAGE_GATE` | `entities` | Entity/file-coverage abstention gate for `UserPromptSubmit` recall: `entities` (default) abstains when a prompt names explicit files or code symbols missing from candidate hits while leaving plain-prose prompts untouched; `strict` / `1` also requires topic-term overlap on plain-prose prompts; `off` / `0` disables the gate. |
| `NEVERTWICE_EPISODIC_INDEX` | `1` | In `all` mode, index the session's dated speaker turns as episodic entries beside the extracted notes (one `update_embeddings` batch, no model call). `0` disables the second tier. Assistant turns are never indexed as user facts. |
| `NEVERTWICE_TELEMETRY_READONLY` | unset | `1` makes `api.recall()` a pure read: `telemetry.json` and `telemetry.json.bak` are not written. `0` overrides the `NEVERTWICE_SANDBOX` fallback below (a sandbox's store is disposable; `sandbox_guard.isolate()` sets it). |
| `NEVERTWICE_SANDBOX` | unset | `1` marks a sandboxed/sealed store; with no explicit `NEVERTWICE_TELEMETRY_READONLY`, a read records nothing. `sandbox_guard.isolate()` sets it. |

## Claude Code hook wiring (`install.py` / `nevertwice-hosts`)

Not for tuning what Nevertwice remembers - for pointing `install.py` and the `claude-code`
host adapter at a settings.json that is not the real one. Both read them the same way
(`hookwire.settings_path()`), so a test harness or a portable-config setup can move both
`install.py --uninstall` and `nevertwice-hosts`'s wired/dead check together.

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_CLAUDE_SETTINGS` | `~/.claude/settings.json` | Where the hook entries AND the shim (`<its parent>/nevertwice/hook_shim.py`) live. Moving this moves both. |
| `NEVERTWICE_CLAUDE_PROJECTS` | `~/.claude/projects` | Where the `claude-code` host adapter looks for session transcripts (`CLAUDE_PROJECTS_ROOT` is the legacy name; `NEVERTWICE_PROJECTS_ROOT` above is the separate, engine-wide sweep root). |

## Graph (`graph.json` for code navigation)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_PROJECT_ROOT` | (cwd) | Root the graph generator scans. |
| `NEVERTWICE_GRAPH_MAX_FILES` | `800` | File cap for graph generation. |
| `NEVERTWICE_GRAPH_MAX_BYTES` | `120000` | Byte cap for `graph.json`. |

## Active memory (guards / anticipation)

The active layer is stdlib-only and needs no model on the hot path, so it works fully on a weak
machine and against a cloud coding agent.

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_GUARD_PACK` | `0` | `1` installs the **universal guard pack** at consolidation: high-precision, almost-always-a-smell pitfalls (eval, `shell=True`, `verify=False`, `pickle.loads`, `== None`, bare `except`, `yaml.load`, weak hashes, …) that fire from the first session with no history and no model. Advisory-only and never promotes to blocking. Add anytime with `python -m nevertwice.guards pack`. |
| `NEVERTWICE_GUARD_PROMOTE` | `3` | Distinct-session corroborations before an advisory guard earns `blocking` (pack guards never promote). Corroboration is feedback (`guards feedback <id> accepted`), never the guard merely matching. |
| `NEVERTWICE_GUARD_SEEN_CAP` | `50` | How many session ids a guard remembers, for both its support list and its delivery list (a guard stays silent on a repeat within a session it was already delivered to). |
| `NEVERTWICE_GUARD_RETIRE` | `3` | False positives before a guard demotes / self-retires. |
| `NEVERTWICE_GUARD_ENFORCE` | `0` | `1` lets a `blocking` guard actually deny the PreToolUse edit; default only warns (advisory). |
| `NEVERTWICE_ANTICIPATE_TAU` | `0.22` | Min trajectory-resemblance risk before anticipation surfaces one warning (silent below). |

## Privacy & data routing

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_LOCAL_ONLY` | n/a | Comma-list of projects that must NEVER use a cloud backend (extraction **and** embedder). |
| `NEVERTWICE_CLOUD_ONLY` | n/a | Fail-safe allowlist: if set, only these projects may use the cloud; every other (incl. unknown) stays local. Takes precedence over `LOCAL_ONLY`. |
| `NEVERTWICE_QUARANTINE` | `0` | Opt-in corroboration quarantine for multi-tenant stores. |
| `NEVERTWICE_QUARANTINE_CONF` | `0.95` | Confidence required to auto-release from quarantine. |

## Sync

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_GIT_PUSH` | `0` | Push the store to a remote after each commit (cross-machine sync). |

## Research / experimental

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_DIVERGENCE` | `0` | Divergent-retrieval experiment (off). |
| `NEVERTWICE_STALE_CHECK` | `0` | Periodic stale-note check (off by default). |
| `NEVERTWICE_DEDUP_SIM` | `0.86` | Cosine threshold for the weekly consolidation merge (sleep-time dedup). The old 0.92 default was measured near-inert on real bge-m3 cosines. |
| `NEVERTWICE_POST_W_REL` / `_FREQ` / `_SAL` | `1.0` / `0.3` / `0.2` | Weights for the opt-in posterior ranker (`NEVERTWICE_RANKER=posterior`). |

## K8: same-slug siblings, kept apart until proven the same fact

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_EXPLICIT_RETIRE` | `write` | How an item's explicit `supersedes`/`contradicts` naming ANOTHER title is acted on. `write` (default): the extractor's own claim retires the named note on the spot. `judge`: the named note is only stamped `contested` and the sleep-time judge (below) confirms before anything is retired - safer, at the cost of a live sibling until the next consolidation run. |
| `NEVERTWICE_EARLIER_MAX_CHARS` | `100` | Length cap on the compact "earlier under this title: …" line a folded sibling attaches to its lead at read time. |
| `NEVERTWICE_CONTESTED_BUDGET` | `100000` | Token budget per weekly consolidation run for the sleep-time judge over `contested` same-slug pairs (prompt + answer as the backend reports them; a call that reports no counts is charged the measured mean, 415). ~240 pairs a run at that mean - three times the ~73/week measured on the reference vault. `0` switches the judge off; the pairs stay contested and visible in `conflicts()`/`integrity()`. |
| `NEVERTWICE_CONTESTED_CAP` | `0` | Optional hard cap on judge *calls* per run, on top of the token budget (`0` = no extra cap). |
| `NEVERTWICE_CONTESTED_SECONDS` | `900` | Wall-clock ceiling on the judge step, independent of the token budget - a hung backend (Ollama retry×timeout) can cost minutes a call, and the step holds the vault lock the whole time. `0` disables the ceiling. |

## Write-time near-duplicate gate (v2.3)

| Variable | Default | Notes |
|---|---|---|
| `NEVERTWICE_WRITE_DEDUP_SIM` | `0.80` | Cosine threshold for the write-time twin reconcile (`0` disables the gate). Calibrated on a live store: distinct pairs top out at 0.737, re-phrasings sit at 0.78–0.90. |
| `NEVERTWICE_WRITE_DEDUP_MODE` | `twin` | `twin` scores candidates with the learned five-feature classifier; `cosine` restores the plain threshold gate (the kill-switch). |
| `NEVERTWICE_WRITE_DEDUP_TWIN_P` | `0.90` | Classifier probability above which a candidate is treated as the same lesson (precision 1.000 / twin-recall 0.852 at this point on the calibration store). |
| `NEVERTWICE_WRITE_DEDUP_PREFILTER` | `0.70` | Cheap cosine prefilter in `twin` mode; only survivors get the full feature score. |
| `NEVERTWICE_TWIN_SPACE` | `bge-m3` | The embedding space the classifier weights were calibrated on. On a mismatch with the active embed model the gate falls back to `cosine` mode, loudly. Overrides the space label from the calibration file / baked default. |
| `NEVERTWICE_TWIN_FILE` | `twin_calibration.json` next to the code | Retrained twin-gate calibration as data: `{"space", "w", "b", "mu", "sd"}` (five features, see `research/TWIN_GATE.md`). Bounds-checked (`sd >= 1e-6`, `\|w\|,\|mu\|,\|b\| <= 1e3`); invalid → baked weights, loudly; absent → baked weights, silently. A `NEVERTWICE_TWIN_SPACE` that contradicts the file's own `space` is refused, so the gate can never run with weights from another embedding space. |

---

*Generated against the codebase on 2026-06-20; dedup section refreshed 2026-08-18. If you
find a knob that isn't here, it's experimental and unsupported; open an issue.*
