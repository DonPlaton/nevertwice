# Release review — 2026-10-26 / 27

This record describes the earlier audited snapshot. Subsequent R1/R4/R5 repairs,
the new concurrency findings and the now-completed Q8.1 comparison are tracked in
[the follow-up record](REMEASUREMENT.md); its verification status takes precedence
for those changes.

The project has a working distribution and substantial regression coverage. The
review also reproduced fact-invention defects that the existing suites did not
catch. They are repaired in this working tree. The recorded development pilot
does not establish general superiority, and has not been repeated on the repaired
engine. The [launch plan](LAUNCH.md) uses that distinction throughout.

## Scope and method

Baseline: `4ccae3a7c131c77a0016878b0238a4ace991e38a`, matching public `master` when
inspected. The tracked tree contains 1,142 files, including 738 Python files and
257,934 Python source lines. All tracked Python files were parsed successfully.
The 69 shipped Python files account for 30,793 lines; the remainder includes the
research lab, tools, examples, tests and test fixtures.

Static checks covered the shipped modules and research/tools/examples. The eight
engine parts were also checked as their actual combined namespace: treating each
slice as an independent module produces false undefined-name diagnostics. Manual
review traced configuration, API/MCP boundaries, session ingestion, extraction,
episodic indexing, note persistence, recall, guards and installation. This is a
repository-wide audit with focused source review, not a claim that every line was
manually inspected or every possible bug was found. Untracked downloaded source
and old models were not treated as this project's implementation.

The existing [architecture](ARCHITECTURE.md) describes the principal flow:
agent/hook/watch/MCP → session processing → typed notes and episodic Markdown
→ derived indexes → hybrid recall → budgeted agent context or guard warning. Markdown/Git
owns durable notes; embedding and SQLite indexes are derived. Optional model
backends are HTTP boundaries, with local extraction and lexical fallback paths.
The maintainer conditionally approved the episodic durability repair described below.
It adds canonical episode storage without changing the external API signature.

## Findings

**F1 — Public checks pass on the baseline.** The
[tests workflow](https://github.com/DonPlaton/nevertwice/actions/runs/40382907738)
passed its core matrix, research and packaging jobs. The core matrix covers Linux,
Windows and macOS with Python 3.10, 3.12, 3.13 and 3.14. CodeQL and Scorecard also
completed successfully on that revision. The
[PyPI smoke run](https://github.com/DonPlaton/nevertwice/actions/runs/40387746391)
installed **3.0.0** from PyPI and exercised first use on all three operating systems.
These results belong to that baseline, not automatically to later local edits.

**F2 — The new comparison is a small development pilot.** The
[report](../research/v3/REPORT-V3-STAGE-D-RU.md) has five LongMemEval questions,
reused at B/K/V, and 25 LoCoMo questions from `conv-26`. Those are not 15 independent
LongMemEval observations or 25 independent conversation-level replications.
The report explicitly describes A6 development followed by reruns on the same
cases. The results are useful for debugging and regression; fresh cases are needed
for confirmation. A shared reader/judge adds another source of correlated error.

**F3 — Development reuse and incomplete public provenance.** A6 was developed and
rerun on the same cases, as the report itself records. The v3 report is explicitly exempt from
the evidence register's claim coverage and points to artifacts in a machine-local
polygon. The original badge claiming every number was traced to its commit was
stronger than this path supports. Inspection confirmed the local A6.7 summary has
the reported S1 and S4 verdicts; it did not reproduce the model calls or independently
validate the judge. A portable bundle of configs, pins, question IDs, answers,
verdicts and usage rows is still needed for third-party reproduction.

**F4 — QA and embedding results need their own interpretation.** Judge correctness,
token F1, writer prompt tokens, total calls and end-to-end cost are different metrics.
The scoreboard now separates them. The embedding work is promising, but the external
held-out evaluation is reused across rank/weight choices, so the selection procedure
needs a fresh confirmation set. The bridge supervision in `train_v2.py` also closely
mirrors S1/S4 scenarios; those cases cannot validate that model's generalization.
The memory-system pilot uses stock `bge-m3`, not the adapted embedder.

## Reproduced defects and repairs

**B1 — Recall introduced unsupported countries.** `memory_search._query_tokens`
added `sweden` to origin/moving questions without evidence. The result formatter
also took the first `home country, <country>` anywhere in its candidates and
inserted it into other entries. A Morgan/Norway plus Riley/unknown fixture returned
Norway as Riley's country. Removed the country-specific expansion and cross-entry
backfill; explicit country words remain searchable and descriptions retain their
own source text. Covered by `tests/_test_recall_evidence_integrity.py`.

**B2 — Episodic chunks invented speaker facts.** Statements such as "I chose a
school" became an assertion that the other speaker had not considered an agency,
even when that person said "I did too". Single parenthood and a past breakup also
became a current `single` relationship status, including counterexamples saying
the speaker was dating or remarried. Removed these inferences while retaining date,
speaker and question framing. The evidence-integrity suite failed nine assertions
on the original code and passes sixteen checks after repair.

**B3 — Extraction behavior depended on a function's source filename.** The engine
inspected `generate_json.__code__.co_filename`. Changing only that filename changed
an imported coding transcript from code to all-domain mode and overrode an off-topic
verdict. The maintainer selected content-based auto mode during this review.
Removed the identity branch; built-in and wrapped extractors now share the same
selection and relevance policy. `tests/_test_extraction_mode_parity.py` failed four
of sixteen assertions before repair and passes all sixteen after it.
The additional transport-parity suite found the engine's own working-directory
frame forced a personal file transcript into code mode. Both raw and file paths
now classify the dialogue body, as the maintainer's content-based contract requires.
Its four cases failed once before repair and pass after it. This mode decision can
change which rubric/tier applies; B6's unchanged-call claim compares like-for-like
all-domain captures, not a coding capture with a newly classified personal one.
The maintainer separately approved pinning the coding golden-store proof to `code`:
its opaque synthetic `GS-* step` messages do not express a domain. The golden fixture,
every assertion and all five negative canaries remain unchanged. That explicitly
configured coding proof passes all 13 checks; automatic selection has separate tests.

**B4 — The documented QA runner could crash before evaluation.** `qa_eval.run`
used `os.environ` without importing `os`. A synthetic oracle question reproduced
the `NameError`; the new `tests/research/_test_qa_run.py` drives the real evaluation
and reporting path with only dataset/storage/model boundaries isolated. Added the
missing import. This is a runner repair, not a new benchmark result.

**B6 — Episodic evidence was lost on rebuild and session growth.** The all-domain
pipeline wrote chunks directly to a Git-ignored cache. Session Markdown contained
only a summary; a successful embedding rebuild restored typed notes and discarded
the original dialogue evidence. Appended session tails also reused episode ordinals,
overwriting earlier chunks. A sandbox reproduction demonstrated both failures.

Episodes now have canonical Markdown under `Episodes/`, published through the existing
atomic writer before cache updates and session acknowledgment. First-capture stems,
text and embedding inputs stay unchanged. Retries reuse identities, growing sessions
retain earlier text, and full session/project ownership separates suffix collisions.
Rebuilds validate sources, export legacy cache-only episodes before replacing the
cache, and retain the prior generation on invalid input or the existing embedding
failure threshold. Canonical source deletion is not reversed by stale cache.
Deleting the last episode uses the cache's existing explicit-deletion API, so
the empty-cache safety guard stays active and a restart still sees the deletion.

The new durability suite failed 21 of 40 assertions on the old engine, then passed
all 40. A separate storage/privacy suite caught an unnecessary vector request during
incremental legacy migration; the repair reuses the valid vector and passes all 11
checks. The fixtures verify Markdown-only restoration, exact body bytes, roles/dates,
confidence/recurrence, lexical results/order/scores, redaction, collision safety and
write-failure retry. A normal fixture retains one extraction and three embedding calls
(including the existing dedup query), with no extra context text. These invariants
do not establish dataset-wide accuracy parity; no model benchmark was repeated.
An additional regression reproduced stale evidence after deleting the last source;
both full and incremental indexing now preserve that deletion after state reload.
A real Git clone exposed Windows `autocrlf` rewriting the new source format. A local
`Episodes/.gitattributes` rule now preserves evidence bytes; the reader also accepts
CRLF frontmatter without normalizing the body. A regression commits and clones a
disposable store with `autocrlf` enabled and verifies byte equality and exact recovery.
A repeated-chunk regression also prevents retry matching from coalescing distinct
equal chunks in the same capture; both original identities and embedding inputs survive.
Cold captures also consult canonical ownership when the disposable cache is absent
or wrong. Three additional cases cover a Markdown-only restore, a misleading cache
and a renamed source: a new session cannot reuse an existing source's identity,
and both episodes survive a real index rebuild. Normal captures index filenames in
one directory scan and read foreign bodies only when identities collide; no model
request is added by this ownership check.

This fits Markdown/Git ownership, at the cost of additional disk/Git writes. A full
rebuild now re-embeds retained episodes and may use more cloud embedding quota than
the old rebuild that lost them. Historical annotations are migrated verbatim, not
silently repaired or declared factual. No real user store was migrated.

**B7 — The minimum header could exceed the context cap.** A zero budget still
performed retrieval and emitted a header; very small positive budgets also leaked
past the cap. The new regression failed 18 of 30 checks on the original behavior.
Zero/nonpositive budgets now return before retrieval, and a budget unable to hold
the minimum project framing abstains before note/index/model work. Normal budgets
keep the existing assembly and limits. This reduces work; it does not add context.

**D1 — The public visuals now distinguish behavior and costs.** The cover, four-frame
demo, architecture and historical scoreboard share a restrained editorial style.
The architecture no longer marks model extraction as unconditionally local or
implies every memory stage is free. It shows canonical episodic Markdown, derived
indexes, configured model backends, budgeted recall and the separate regex-guard path.
The scoreboard preserves the recorded rows, labels the sample and pending remeasurement,
and reads its values from the original report rather than a second handwritten table.

## Verification

Windows / Python 3.14.4 verification:

- `python -m pytest -q -r fEs` passed all **374 collected suites** in **1,031.30 seconds**,
  with no failures, errors or skips. JUnit execution IDs match the complete suite inventory.
  The run used an exact copy of all 1,157 tracked files, with a fixture-only commit
  in a separate ignored checkout: Git-history positive controls need the new module
  committed, while the main repository's history remains unchanged. The six B6 suites
  include 57 earlier checks plus three cold-source ownership scenarios. The final
  affected regression selection also passed all 22 suites.
- All 750 tracked Python files parse. The new evidence-integrity, mode-parity and
  QA-run checks pass after demonstrating their expected original failures.
- `check_sandbox.py --list`, `check_version.py --dist`, `check_freshness.py`,
  `render_claims.py`, `make_diagrams.py` and `comparison_snapshot.py` all pass.
- Wheel and sdist build successfully with the installed build backend
  (`python -m build --no-isolation`). This is not a claim of an independently
  reproduced build environment. A new virtual environment installed the wheel
  with `--no-index --no-deps`; isolated imports verified the installed package,
  all 26 console targets resolved, and a fresh disposable store passed normal API
  writing, lexical fallback and stdio MCP initialization/discovery/recall.
  The installed B6 wheel also passed real API capture, a local Git commit/clone
  without cache files, evidence reindexing and episodic recall from a fresh process.
  Extraction/embedding responses in that durability probe were deterministic fixtures,
  not real-model accuracy measurements.

Machine-local raw logs are retained in the ignored audit workspace and are not
publication artifacts. The initial sandbox run failed before assertions because its temporary
directory was not writable. A second sandbox run was interrupted after network
isolation turned closed-loopback-port refusals into timeouts. The same offline
environment suite passed all 24 checks outside that sandbox. Neither attempt was
counted as a passing product regression run. Fake stores must use normal system Temp
outside the checkout, while the source checkout itself must stay outside OS-excluded
Temp paths. A completed run with its checkout under Temp passed 372 suites and failed
that explicit source-location precondition; it was not counted as a full pass. The
final run used a source copy under the project's ignored audit workspace and normal
system Temp for fake stores, satisfying both isolation requirements. A local embedding
evaluation JSON used CRLF despite its declared LF attributes; its normalized bytes
matched Git exactly, and the committed LF bytes were restored without changing data.

**B5 — A test scanned downloaded corpora as project implementation.** Downloaded Flask
files contain valid `typing.overload` signatures that the duplicate-definition scan
treated as duplicate implementations. The maintainer explicitly approved a separate
collection-contract revision: inspect every Git-tracked Python file in `research/`,
`nevertwice/` and the root. Duplicate detection remains unchanged, with an added
assertion that the launch contract, engine entrypoint and sandbox are included.
All preexisting test files outside this B5 revision and the separately approved B3
golden-mode pin remain byte-identical. The golden fixture was not regenerated. No benchmark metric,
tolerance or expected result was changed. Expensive GPU/API comparisons and
private-store experiments were not run.
The generated dependency closures were refreshed to include `episodic_store.py` in
the affected historical claims. Values, raw-result references, dates, versions and
withdrawal status remain unchanged; this metadata update does not refresh a result.
The conserved memory and its backups were not accessed or reactivated.

## Remaining limits

**R1 — Existing stores:** deleting an incorrect annotation rule does not repair
entries already generated by it. Rebuild affected episodic indexes from original
transcripts in a disposable copy and review the result before switching a real
store. No user store was migrated by this audit.

**R2 — Confirmation:** freeze the repaired engine, use unseen conversations and
coding repositories, retain simple text/BM25/linter baselines, predefine outcomes
and analysis, and publish the reproduction bundle. No claim of general leadership
is warranted before that experiment. The [original LongMemEval](https://github.com/xiaowu0162/LongMemEval)
and [LoCoMo](https://github.com/snap-research/locomo) repositories document the datasets;
this pilot is a subset, not their complete benchmark.

**R3 — Product evidence:** guards and editable local memory are a credible developer
workflow. Their real value should be measured as fewer repeated project mistakes
with acceptable false alarms and context cost. QA accuracy alone cannot demonstrate
that benefit. A linter may remain the better solution for generic mistakes.

The project is worth a focused developer preview after the release gates pass.
Its strongest pitch is inspectable project experience that changes the next action.
"Best memory system" is a hypothesis to test, not the launch promise.

**R4 — Explicit embedding opt-out:** a fresh wheel probe using `remember(embed=False)`
wrote the note but did not immediately retrieve it. The default write path with an
unavailable embedder registered a text-only entry and passed lexical and MCP recall.
The opt-out currently skips that cache-registration path as well as model work;
callers using it need an index rebuild before expecting recall. This existing API
limitation was observed and preserved, not hidden by changing its regression contract.

**R5 — Automatic episodic formatting:** the hook's fact-line formatter reads snippets
from typed-note folders. An episode selected there can therefore contribute only its
title, while on-demand `memory_search` / API recall returns the cached evidence body.
The golden diagnostic exposed this difference after content-based auto selected
all-domain mode. The durable-source repair preserves the current formatting contract;
it does not establish complete episode delivery through every automatic hook. That
path needs a separate requirement-derived regression and a context-budget decision.
An offline paired prototype kept ranking and the existing cap but increased payload
size. It also served an old cached value after the canonical Markdown had been edited.
The maintainer requested very high confidence about both cost and behavior; this
simple cache-passthrough proposal failed that source-freshness condition and remains
unshipped. Restoring automatic episode bodies needs authoritative-source handling,
explicit cost acceptance and real-agent evaluation, rather than silently filling
the available context budget. API/MCP episode retrieval remains the current path.
