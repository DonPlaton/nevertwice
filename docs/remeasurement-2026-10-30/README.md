# Repaired-engine comparison — 2026-10-30

**Result: INCONCLUSIVE for general superiority. The entire approved Q8.1 matrix is complete.**

This is one pass over 25 whole LongMemEval-S histories, all 10 LoCoMo dialogues (1,986 QA), and all 20 MemoryArena Physics chains (86 tasks). There are 55 completed jobs and 2,097 answers/tasks per system: 275 jobs and 10,485 answers/tasks altogether. This is neither all 500 LongMemEval-S histories nor all MemoryArena environments.

| System | LongMemEval-S: strict judge | LoCoMo: official mean | Physics: mean chain progress |
|---|---:|---:|---:|
| Never Twice 3.0.0 (repaired) | 64.00% | 57.65% | 50.67% |
| Mem0 2.2.0 | 52.00% | 59.23% | 40.17% |
| LangMem 0.0.30 | 64.00% | 48.51% | 50.01% |
| Graphifyy 0.9.93 | 24.00% | 24.21% | 46.21% |
| Claude Code memory 2.1.304 | 76.00% | 52.54% | 51.33% |

The three columns measure different outcomes and are not a composite score. LoCoMo uses official per-question F1 for categories 1–4 and abstention credit for category 5; it is not binary accuracy. Physics weights whole chains equally.

Never Twice clears the fixed superiority rule only against LangMem, Graphifyy and Claude on the primary LoCoMo metric. All nine other primary contrasts are INCONCLUSIVE. There is no demonstrated equivalence or universal winner. The rule requires full valid coverage, at least 10 paired units, a difference of at least 2 percentage points and a simultaneous lower confidence bound above zero.

![All twelve paired contrasts for the completed matrix, with simultaneous cluster-bootstrap intervals and sample sizes; negative differences and intervals crossing zero remain visible.](paired-contrasts.web.png)

Intervals: paired cluster bootstrap, 20,000 resamples, nominal simultaneous 95% coverage with Bonferroni over 12 contrasts. Resampling units are histories, dialogues and chains; question-weighted LME/LoCoMo scores and equal-chain Physics weights are preserved. These intervals do not estimate repeated-model-run uncertainty.

**Secondary metrics can change the ordering.** On LoCoMo categories 1–4, semantic judge accuracy is 85.42% for Claude versus 77.14% for Never Twice (1,536 versus 1,540 valid judgments out of 1,540 answerable questions). Never Twice’s known-answer F1 is 49.87%; Claude’s is 42.49%. Primary F1 and secondary semantic correctness answer different questions; neither ordering is hidden.

## Configuration and scope

All LLM operations use official `deepseek-flash`, thinking disabled and temperature 0. Every retained provider reply has fingerprint `bc19ba97cbe016479903222bb1578db6`. The provider exposes an alias; an immutable snapshot ID for 1017 was not independently confirmed. Vector systems use the same stock bge-m3, 1,024 dimensions, F16; model digest `7907646426070047a77226ac3e684fbbe8410524f7b4a74d02837e43f2146bab`.

Native writers and search mechanisms are used. The common API reader receives up to 4,096 Flash tokens of retrieved context and up to 1,024 output tokens. Native Claude uses its file-search agent through a metered Anthropic-to-OpenAI bridge, the official Flash 1M context configuration and a 32K output cap. The native budgets therefore differ. Graphifyy uses native query-only retrieval; Never Twice uses top-10 descriptions including episode evidence. This stand does not activate NT guards, hook formatting, reranking or relation expansion. LangMem uses its native InMemoryStore, not a production persistence service. These are comparisons of recorded configurations, not every product’s maximum capability.

Each run has a private disposable store/profile. User hooks and unrelated MCP services are disabled. The real conserved memory was not accessed. A scan of recorded native file-tool targets found no proposed paths outside the assigned profile; that is not a full OS file trace.

## Cost and failures

All prior pilots, failed attempts, invalidated partial runs and the final continuation are included. Usage-derived cost: **$18.727684692**; unknown-charge reserves: **$0.6495228**; separate preflight reserve: **$0.001**. Total accounted: **$19.378207492 / $25**. The account was also used by other programs, so its balance movement is not attributed to this experiment.

| System | Retained 55-job usage, USD | Unknown reserve, USD | Input tokens | Output tokens |
|---|---:|---:|---:|---:|
| Never Twice 3.0.0 (repaired) | 3.155824 | 0.0560592 | 11746935 | 2443221 |
| Mem0 2.2.0 | 2.344825 | 0.0391953 | 20314774 | 1702109 |
| LangMem 0.0.30 | 3.780128 | 0.0317622 | 17341405 | 2157380 |
| Graphifyy 0.9.93 | 2.714795 | 0.1136850 | 10422010 | 2284837 |
| Claude Code memory 2.1.304 | 5.194276 | 0.0575028 | 174193537 | 3153010 |

Retained-job costs exclude superseded technical attempts; the campaign total above includes them. API prompt counts include cached input. Local GPU, electricity, setup and maintenance costs were not measured; no speed ranking is supported.

Earlier collection stopped on embedding/runtime, metadata publication, SDK-timeout and provider transport failures. Every attempt and error was retained. Q11 reused 140 complete jobs irrespective of score and restarted four transport-interrupted partial jobs in fresh stores. Its 8,942 new API attempts had no new transport failures.

**Q10 was amended after observing a native timeout:** the CLI read retains 900 seconds; a timed-out QA receives 0 without a formatting retry and later questions continue. Three retained Claude/LoCoMo timeouts remain 0; they were not rerun for a better answer. API exhaustion, fingerprint drift and bank mutation remain terminal. This amendment prevents calling the study fully preregistered confirmation.

## Verification and limits

All 10,485 scores were replayed offline using the pinned official arithmetic/parsers and preserved judge decisions. Independent rational arithmetic reproduced all 15 primary means and 12 paired point estimates, and independently checked the decision rule. Raw-reply identity/cost and freeze hashes were audited. Replay verifies computation; it does not prove the semantic truth of every LLM judgment.

The labelled post-hoc [sensitivity check](posthoc-robustness.json) reports every leave-one-unit-out contrast and the largest cluster weight. It does not replace the frozen primary analysis or recompute its intervals.

Limits: public data (including one previously used LoCoMo development dialogue), only 25/10/20 independent units, one LME abstention example, one model pass, same-model judging, no blind human audit, native budget/transport differences, uncontrolled provider cache/network and shared GPU scheduling. A direct native-endpoint A/B was not performed. These QA/Physics tasks do not measure repeated programming mistakes prevented in real projects.

The appropriate next product test is a separately frozen two-session coding trial against a project instruction/text-search baseline and a linter: repeated mistakes, false warnings, harmful interventions and total context cost.

## Inspect and reproduce

- [Figure source values, original intervals and hashes](source-data.json)
- [All 275 normalized unit scores with source hashes](cluster-scores.json)
- [SVG](paired-contrasts.svg), [300-dpi PNG](paired-contrasts.png), [PDF](paired-contrasts.pdf)
- [Renderer](../../tools/plot_remeasurement.py), which does not call a model or rescore answers
- [Repair/history record](../REMEASUREMENT.md) and [release review](../RELEASE_REVIEW.md)

```powershell
python -B tools/plot_remeasurement.py --analysis docs/remeasurement-2026-10-30/source-data.json --output-dir figure-replay
```

The full machine-local audit bundle retains frozen inputs and dependencies, raw JSON/SSE, answers, references, SDK commands, disposable stores, all failures, the ledger and zero-API replay scripts. These raw artifacts have not been published as a portable public bundle; the linked JSON files above are aggregate exports. Independent review of individual answers still requires publication of the raw bundle; hashes alone do not provide that evidence.
