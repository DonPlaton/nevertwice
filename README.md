<div align="center">

<img src="docs/banner.png" alt="Nevertwice: memory that acts before mistakes repeat. A path leaves a loop after an orange marker; project lessons stay in Markdown and Git, with zero core dependencies." width="880">

# Nevertwice

### Keep project lessons across sessions. Catch past mistakes before the next edit.

*Nevertwice turns agent sessions into durable Markdown notes under Git. Hybrid recall brings back
relevant lessons; guards check an edit against past mistakes and warn on a match. An idle guard
adds no context tokens. Session-start context and task-aware recall have their own token budgets.
Distilled notes and dated, role-tagged episodes preserve what happened and when; `auto` selects
coding or all-domain extraction from the transcript, and `episodic` captures dated episodes with
zero LLM calls. [How it works](docs/ARCHITECTURE.md).*

**No external database. No account. No telemetry. Zero core pip dependencies.**

[![tests](https://github.com/DonPlaton/nevertwice/actions/workflows/ci.yml/badge.svg)](https://github.com/DonPlaton/nevertwice/actions/workflows/ci.yml)
[![CodeQL](https://github.com/DonPlaton/nevertwice/actions/workflows/codeql.yml/badge.svg)](https://github.com/DonPlaton/nevertwice/actions/workflows/codeql.yml)
[![PyPI](https://img.shields.io/pypi/v/nevertwice)](https://pypi.org/project/nevertwice/)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue)](#install)
[![Core deps](https://img.shields.io/badge/core%20deps-0%20(stdlib)-orange)](#privacy)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Evidence](https://img.shields.io/badge/evidence-methods%20and%20limitations-blueviolet)](#the-evidence)
[![Active Memory](https://img.shields.io/badge/active%20memory-0--token%20guards-2ea043)](#memory-that-acts)

```bash
pip install nevertwice          # the library, the CLI, and the MCP server
git clone https://github.com/DonPlaton/nevertwice && cd nevertwice
python install.py               # native Claude Code wiring; everything else via MCP
```

**The whole product, in four beats** - `python examples/guard_demo.py`, no model, no key, no network:

<img src="docs/never-twice.svg" alt="Four frames. In session A the mistake is recorded as one Markdown note under git, named mistake-sql-built-by-fstring. Still in session A, a guard is distilled from it into a ledger rather than into your context. In a later session B the repeat is flagged - the guard fires with a one-line warning, and nothing was spent on context until that line. Then the corrected action, using a query parameter, runs clean and no guard fires, so this is a warning and not a blanket block." width="880">

<sub>Beat 3 is the product: the lesson lives in a JSON ledger, **not** in your context, so it costs
zero tokens until the moment it fires. `--check` prints that transcript byte-identically on three
platforms and CI fails if a beat stops holding. More demos - the whole machine on one project
(**`scenario_demo.py`**), the 25-second recall demo (**`demo.py`**, any OS) - all on a throwaway
store, with a test that runs each one against an exported real vault path to prove yours is
untouched.</sub>

</div>

---

## Memory that acts

Your agent starts every session from zero: same files re-read, same gotchas rediscovered, and now
and then Tuesday's mistake repeated. Nevertwice watches each session, distils the durable lessons
into short Markdown notes, commits them to git, and feeds the relevant ones back. That much is a
useful **library**. The next step is to make that experience actionable: a warning at the edit
where it matters, with the source lesson attached. [COMPARISON.md](docs/COMPARISON.md) describes
the alternatives; [QA_ACCURACY.md](research/QA_ACCURACY.md) separates retrieval from reader ability.
Each intervention is token-budgeted:

- **Guards** - a pattern distilled from a past mistake, checked against the edit before your agent writes
  it; one line fires on a match, at **zero context tokens until it does**. The
  [guard study](research/GUARD_BENCH.md) records the generic-versus-project-specific trade-off
  and false alarms; its historical results are not a new measurement of this repaired tree.
  Advisory until corroborated, self-retiring on false positives, always overridable: memory proposes, reality disposes.
- **Anticipation** - predicts the failure the current plan is heading toward by resemblance to past
  ones, and surfaces *one* precise warning. Spend is proportional to risk, not paid per turn.
- **Counterfactual** - *"what breaks if I change X?"*, answered from an induced causal graph
  instead of by recalling every note that mentions the entity.

Guard provenance is inspectable in the ledger, and warnings can be overridden. All three
mechanisms are on the Python API **and** the MCP server. Automatic capture and delivery vary
by client; use the actual integration recipe ([INTEGRATIONS.md](docs/INTEGRATIONS.md)).

## The evidence

The [2026-12 held-out confirmatory study](docs/confirmatory-2026-12/README.md) evaluated untouched
LongMemEval-S, LoCoMo, MemoryArena Physics, and executable coding splits with DeepSeek Flash and
stock bge-m3. **General superiority is not established.** Zero-LLM-write episodic hybrid retrieval
(with `xrerank` ON in the primary confirmatory arm) outperformed the matched synthetic `MEMORY.md`
baseline on LongMemEval-S and LoCoMo under equal
reader caps; Physics and coding pass rates remained unresolved, single-task coding token usage was
**inferior**, cross-encoder reranking was inconclusive, and non-admitted external tools are recorded
as runtime or persistence blocks rather than defeats.
[2026-12 confirmatory results](docs/confirmatory-2026-12/README.md) ·
[Earlier 2026-10-30 matrix](docs/remeasurement-2026-10-30/README.md) ·
[Repair and audit history](docs/REMEASUREMENT.md).

<img src="docs/remeasurement-2026-10-30/paired-contrasts.web.png" alt="Paired score differences from the earlier 2026-10-30 matrix, with simultaneous cluster-bootstrap intervals and sample sizes; negative and uncertain effects are visible." width="880">

The earlier [development pilot](research/v3/REPORT-V3-STAGE-D-RU.md) predates the
evidence-integrity fixes and reused development cases. Its counts and results remain
in that historical report; the [release review](docs/RELEASE_REVIEW.md) explains the limits.

**Audit history.** The 2026-07 head-to-head was **Withdrawn 2026-08**: its corpus could not be
identified after the fact. The second campaign's acting row was withdrawn on 2026-09-26: stage D changed the simulation's writer, so the token ratio no longer describes this code; the rest of that campaign's rows went the day before, for the same reason. Each withdrawn claim
names its commit, its blocking gate and its restore command in `research/evidence_manifest.json`;
[CLAIM_HALFLIFE.md](research/CLAIM_HALFLIFE.md) explains how long a claim lives and why engine
claims die first.

<!-- claims:head-to-head -->
> **Withdrawn 2026-08.** historical: the unpinned head_to_head stand's first-generation rows, recorded by a bare command with no --save that writes nothing; the same arms on the pinned corpus are the live h2h_pinned.* claims (D-O2, campaign v2 at fe6ddff)
>
> The claim is kept in `research/evidence_manifest.json` marked `stale`, with the command that would restore it. `python tools/check_freshness.py --list-stale` prints every withdrawn number and why; `python research/head_to_head.py` is what re-measures this one.
<!-- /claims:head-to-head -->

One caveat neither run touches: the payoff scales with the agent's own capability, because memory
removes the *knowledge* bottleneck and not the reasoning one. The baseline gates a headline has to
clear and the results we deleted rather than shipped: [BENCHMARKS.md](docs/BENCHMARKS.md) ·
[BASELINES.md](research/BASELINES.md) · [WEAKNESSES.md](docs/WEAKNESSES.md) ·
[the research lab](research/).

## How it works

<p align="center"><img src="docs/architecture.svg" alt="Write time: capture an agent session, distil project lessons and store them as Markdown under Git. Read time: hybrid search retrieves relevant evidence within a context budget; guards check later edits and warn on a match. Storage is local. Extraction uses the configured cloud or local backend; extraction, embeddings and recall have their own costs." width="880"></p>

Your agent's memory is a folder of Markdown notes in a git repo, and you own every byte: open it
in Obsidian, grep it, diff it, `git pull` it to another machine, delete a note you disagree with.
Recall is hybrid - semantic over local embeddings, fused with lexical, behind a calibrated
abstention gate that can withhold weak matches. A newer lesson that contradicts an older one
can retire it at write time.
Details: [ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Privacy

Embeddings run locally on Ollama by default, so nothing leaves the machine;
`NEVERTWICE_EMBED_PROVIDER` points at a cloud embedder if you would rather not run a local model,
and with none at all recall falls back to lexical search rather than going dark. Extraction tries a cloud backend FIRST whenever one of the four supported keys is in your environment (`NEVERTWICE_CLOUD=auto`) and local Ollama otherwise or on failure; `NEVERTWICE_CLOUD=none` keeps every session on the machine. Secrets are redacted before anything is written or sent. There is **no telemetry** - no account, no usage pings, no phone-home; the only
network calls are the ones you configured, and `NEVERTWICE_LOCAL_ONLY` pins projects local for good.

## Any agent

Claude Code has native hooks: `install.py` wires capture, recall and guards; automatic extraction
needs a configured backend. Agents that write sessions to disk (Codex, Cline, Roo, Aider,
Gemini CLI) are covered by the `nevertwice-watch` daemon; any MCP client - Cursor, Claude Desktop,
Zed - talks to `nevertwice-mcp`. From Python, wrap your client with `auto_capture(client)` or let
the agent write its own lessons through `remember_lessons`, with no extraction model at all.
LangChain and LlamaIndex get drop-in adapters, and `nevertwice-import` moves in the memory Claude
Code, ChatGPT or Cursor already built for you. Recipes: [INTEGRATIONS.md](docs/INTEGRATIONS.md).

## Install

```bash
pip install nevertwice                 # library + nevertwice-* commands + MCP server
git clone https://github.com/DonPlaton/nevertwice && cd nevertwice
python install.py                      # idempotent; backs up ~/.claude/settings.json first
python install.py --ollama             # also pull the local models (bge-m3 + an extractor)
python install.py --profile research   # turn on the opt-in Brain layer (research/general)
python install.py --print              # dry run: shows what it would do, writes nothing
python install.py --uninstall          # BEFORE removing the package or clone (QUICKSTART §5)
```

With no backend at all, extraction pauses loudly (sessions are kept and retried, never dropped) and
recall runs on lexical search until an embedder shows up. The five-minute walkthrough is in
[QUICKSTART.md](QUICKSTART.md); every environment variable is in [CONFIG.md](docs/CONFIG.md).

Contributing: `pip install -e ".[dev]"`, then `python -m pytest -q`. Five hundred three hermetic suites -
LLMs, embedders, the optional reranker, network and GPU execution are disabled or mocked, and a lint
fails the build if a script reaches a memory store without declaring which store it means. CI runs
them on Linux, Windows and macOS across four Python versions. One is a golden store - same sessions
in, same bytes out, with a canary proving the check can fail and [a signed list of what it misses](tests/UNPROVEN.md).

## Docs, and who wrote this

[Start here](docs/README.md) · [Quickstart](QUICKSTART.md) · [What ships today](docs/FEATURES.md) ·
[Architecture](docs/ARCHITECTURE.md) · [Integrations](docs/INTEGRATIONS.md) ·
[Configuration](docs/CONFIG.md) · [Brain layer (opt-in)](docs/BRAIN_LAYER_DESIGN.md) ·
[Benchmarks](docs/BENCHMARKS.md) · [Baseline gates](research/BASELINES.md) ·
[Comparison](docs/COMPARISON.md) · [Known weaknesses](docs/WEAKNESSES.md) ·
[Research lab](research/) · [Security](SECURITY.md) · [Threat model](docs/THREAT_MODEL.md) · [Contributing](CONTRIBUTING.md)

Built by **Platon Chernov**; formerly *Anamnesis*, renamed 2026-07 (same project, same store, the
old environment variables still work). A ⭐ is genuinely appreciated and a citation is welcome - a
`CITATION.cff` ships with the repo. MIT, see [LICENSE](LICENSE). Use it, fork it, build on it.
