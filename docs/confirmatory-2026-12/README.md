# Held-out confirmatory evaluation — 2026-12

**Verdict: publishable with bounded claims.** On untouched held-out conversational QA splits (LongMemEval-S and LoCoMo), zero-LLM-write episodic hybrid retrieval outperformed the matched synthetic `MEMORY.md` baseline under the same reader, judge, and character cap. **General superiority, coding token efficiency, parity/equivalence, and cross-encoder reranker superiority are NOT established.**

- **Tested commit:** `f844a31114a4805a735fa7b1f68a39f9976caf20` (`never_twice_memory_cleanup`, clean working tree during all M3 runs).
- **Model & hardware:** `opencode-go/deepseek-v4.1-flash`, `temperature=0`, thinking disabled (`reasoning_tokens=0` across all recorded calls); stock `bge-m3` via local Ollama and CUDA `BAAI/bge-reranker-v2-m3` on RTX 5090. Local GPU compute is unbilled in API USD; `NeverTwice-episodic-lexical` uses zero LLM write calls and zero GPU.
- **Aggregate data export:** [summary.json](summary.json) (committed, sanitized; no question text, gold answers, secrets, or machine-local paths).

---

## 1. Statistically supported claims (F1–F3)

Primary conversational-QA arm: `NeverTwice-episodic-hybrid` (`bge-m3` hybrid **with cross-encoder reranking enabled**, `k=10`, 6,000-character context cap). Deltas and 95% paired-cluster bootstrap confidence intervals are in percentage points (`pp`). Holm correction is applied per corpus/comparison family.

| ID | Benchmark & contrast | NT | Comparator | Δ [95% CI], pp | Holm p (boot / exact) | Verdict |
|---|---|---:|---:|---:|---:|---|
| F1 | LongMemEval-S answerable (`n=94`, v3.1.5) vs `ClaudeCode-memory-matched` | 59/94 (62.77%) | 36/94 (38.30%) | **+24.47 [14.89, 35.11]** | .0002 / — | **SUPERIOR** (`>= 5 pp`) |
| F2 | LoCoMo Judge (`310` judged, `K=8` dialogues, v3.1.4) vs `ClaudeCode-memory-matched` | 66.43% | 37.65% | **+28.78 [24.13, 33.37]** | .0002 / .015625 | **SUPERIOR** (`>= 5 pp`) |
| F3 | LoCoMo Judge (`310` judged, `K=8` dialogues, v3.1.4) vs `NeverTwice-episodic-lexical` | 66.43% | 61.92% | **+4.51 [2.25, 6.77]** | .0002 / .03125 | **SUPERIOR**, below `+5 pp` threshold |

- **F1 (LongMemEval-S, `PREREG-M3-v3.1.5`):** Item-level `rep_idx=0` outcome was 26 wins / 65 ties / 3 losses. Secondary overall endpoint across 98 base-ID clusters (`100` items including 6 abstentions): 64.29% vs 41.84%, Δ +22.45 pp [13.27, 32.14], `holm_boot_p = .0002`. Descriptive `_abs` items (`n=6`): `6/6` (100.00%) for `NT-hybrid`, `NT-noxrerank`, and `CC-matched`; `5/6` (83.33%) for `NT-lexical`.
- **F2 (LoCoMo, `PREREG-M3-v3.1.4`):** Item-level `rep_idx=0` outcome was 107 wins / 185 ties / 18 losses, winning all 8 dialogues. Secondary `token_f1`: `0.3693` vs `0.1907`, Δ `+0.1786 [0.1428, 0.2154]`, `holm_boot_p = .0002`, `holm_exact_p = .015625`. Category-5 abstention (`n=90`): `CC-matched 90/90` (100.00%), `NT-lexical 89/90` (98.89%), `NT-hybrid` and `NT-noxrerank 87/90` (96.67%). **Power caveat:** LoCoMo has `K=8` independent dialogue clusters, giving exploratory-strength power despite exact sign-flip significance.
- **F3 (LoCoMo hybrid vs lexical):** Statistically significant (6 dialogue wins, 2 ties, 0 losses), **but below the preregistered `+5 pp` meaningful-effect threshold**, and secondary `token_f1` showed no gain (`0.3693` vs `0.3698`, Δ `-0.0005 [-0.0195, +0.0198]`, `holm_boot_p = .9630`, `holm_exact_p = .9766`).

### LongMemEval-S `r0` breakdown by `question_type` (`n=94` answerable)

| Question type | `n` | `NT-hybrid` | `NT-noxrerank` | `NT-lexical` | `CC-matched` |
|---|---:|---:|---:|---:|---:|
| `knowledge-update` | 14 | 14/14 (100.00%) | 14/14 (100.00%) | 13/14 (92.86%) | 7/14 (50.00%) |
| `single-session-user` | 13 | 12/13 (92.31%) | 13/13 (100.00%) | 13/13 (100.00%) | 10/13 (76.92%) |
| `temporal-reasoning` | 26 | 18/26 (69.23%) | 17/26 (65.38%) | 17/26 (65.38%) | 13/26 (50.00%) |
| `multi-session` | 24 | 10/24 (41.67%) | 11/24 (45.83%) | 8/24 (33.33%) | 5/24 (20.83%) |
| `single-session-assistant` | 11 | 5/11 (45.45%) | 4/11 (36.36%) | 6/11 (54.55%) | 1/11 (9.09%) |
| `single-session-preference` | 6 | 0/6 (0.00%) | 0/6 (0.00%) | 0/6 (0.00%) | 0/6 (0.00%) |

### LoCoMo per-dialogue deltas (all 8 untouched dialogues)

| Dialogue | `NT-hybrid` vs `CC-matched` (pp) | `NT-hybrid` vs `NT-lexical` (pp) | `NT-hybrid` vs `NT-noxrerank` (pp) |
|---|---:|---:|---:|
| `conv-26` | +34.21 | +0.00 | +5.26 |
| `conv-42` | +15.79 | +5.26 | +0.00 |
| `conv-43` | +40.54 | +5.41 | +2.70 |
| `conv-44` | +30.77 | +10.26 | +0.00 |
| `conv-47` | +28.21 | +0.00 | +0.00 |
| `conv-48` | +25.00 | +7.50 | +0.00 |
| `conv-49` | +27.50 | +2.50 | +7.50 |
| `conv-50` | +28.21 | +5.13 | +5.13 |

---

## 2. Unresolved, exploratory, and negative results (F4–F10)

No equivalence or parity claim is made for any contrast whose interval crosses zero. Exploratory `xrerank` ON vs OFF ablations are separate `m=1` families.

| ID | Comparison | Δ [95% CI], pp | Holm p (boot / exact) | Conclusion |
|---|---|---:|---:|---|
| F4 | LME-S (`n=94`) `NT-hybrid` vs `NT-lexical` | +2.13 [-5.32, +9.57] | .6872 / — | `NO_SIGNIFICANT_DIFF` |
| F5 | LoCoMo (`K=8`) `xrerank` ON vs OFF | +2.57 [+0.66, +4.55] | .0099 / .1250 | **`INCONCLUSIVE`** |
| F6 | LME-S (`n=94`) `xrerank` ON vs OFF | 0.00 [-5.32, +5.32] | 1.0 / — | `NO_SIGNIFICANT_DIFF` (4W/86T/4L) |
| F7 | Physics (`20` chains / `86` subtasks) `xrerank` ON vs OFF | -8.24 [-19.63, +1.81] | .1355 / — | Negative estimate, `NO_SIGNIFICANT_DIFF` |
| F8 | Physics vs `CC-matched` | -8.44 [-21.25, +3.11] | .3496 / — | `NO_SIGNIFICANT_DIFF` |
| F9 | Physics vs `NT-lexical` | -4.32 [-17.50, +8.64] | .5247 / — | `NO_SIGNIFICANT_DIFF` |

- **MemoryArena Physics (`PREREG-M3-v3.1.4`, 20 chains / 86 subtasks):** Mean chain progress scores were `NT-hybrid` 52.24%, `NT-noxrerank` 60.47%, `NT-lexical` 56.56%, and `CC-matched` 60.68%. **Noise attribution on F7:** 3 chains (`chain 3`, `chain 10`, `chain 19`) flipped at empty-context `subtask_idx == 0` under byte-identical prompts (`0` vs `1`), accounting for `-0.0792` of the `-0.0824` deficit (96.12%). Across the 17 chains matching at `subtask_idx == 0`, the mean chain delta was `-0.38 pp` (and cumulative `subtask_idx >= 1` scores were 26 vs 24 out of 59). Cross-arm identical `si==0` prompt flips occurred in 22/120 pairs (18.33%).

### F10 — 24-repository executable coding (`PREREG-M3-v3.1.1`): negative token result

| Arm | `pass_2a` | `pass_2b` | `repeated_mistake_2a` | `fp_guard_2b` (95% 1-sided ub) | Mean turns (`2a` / `2b`) | Mean `total_tokens_2a` |
|---|---:|---:|---:|---:|---:|---:|
| `NeverTwice-memory-with-guards` | 21/24 (87.50%) | 21/24 (87.50%) | 0/24 | 2/24 (23.98%) | 4.33 / 4.33 | 4,946.96 |
| `NeverTwice-memory-no-guards` | 21/24 (87.50%) | 21/24 (87.50%) | 0/24 | 0/24 (11.73%) | 4.42 / 4.79 | 5,092.12 |
| `NeverTwice-static-guards-only` | 17/24 (70.83%) | 22/24 (91.67%) | 1/24 | 0/24 (11.73%) | 6.25 / 5.54 | 2,269.17 |
| `Stateless-reopen` | 17/24 (70.83%) | 22/24 (91.67%) | 1/24 | 0/24 (11.73%) | 6.29 / 5.67 | 2,320.75 |

- **`pass_2a` (unresolved):** `NT-mem+g` vs `Stateless-reopen` `+16.67 pp [-4.17, +37.50]`, `holm_boot_p = .5648` (`NO_SIGNIFICANT_DIFF`, underpowered). Unguarded memory also passed 21/24. Combined `2a+2b` turns dropped from `5.90`–`5.98` to `4.33`–`4.60`.
- **`tokens_2a` (REFUTED — `INFERIOR`):** `NT-mem+g` used `4,946.96` vs `2,320.75` mean tokens against `Stateless-reopen` (`+2,626.21 [+1,932.71, +3,286.00]`, `+113.16%`, `holm_boot_p = .0003`) and `+118.01%` vs `static` (`holm_boot_p = .0003`). The benchmark charged the full uncached Session-1 write (`48,498` tokens in `2a`) to one small task and re-sent the injected memory pack each turn. With prompt caching, `r0` loop-only allowance USD was nearly flat (`$0.013698` vs `$0.013248`).
- **`2B` false-positive harm:** 2/24 (8.33%, one-sided 95% upper bound 23.98%) advisory false positives (`C03_2b` and `C20_2b`, both passed) vs 0/24 unguarded (`holm_boot_p = .2601`). No guard benefit or safety guarantee was demonstrated.
- **Harness defect:** All 19/19 unsubmitted `r0` coding runs contained JSON parse failures (missing `json_mode=True` in the coding harness).

---

## 3. End-to-end token and API cost accounting (R3)

All recorded calls used `opencode-go/deepseek-v4.1-flash` with `reasoning_tokens = 0`. Totals below are taken directly from raw API receipts in [summary.json](summary.json).

| Corpus / Run | HTTP 200 / Calls | Prompt tokens | Completion tokens | Cached tokens | Go allowance USD | API list USD |
|---|---:|---:|---:|---:|---:|---:|
| LME-S (`v3.1.5`, `r0` + `rep`) | 7,775 / 7,776 | 10,665,315 | 437,549 | 2,818,418 | $0.868814 | $1.448019 |
| LoCoMo (`v3.1.4`, `r0` + `rep`) | 4,655 / 4,655 | 4,750,000 | 188,179 | 1,513,856 | $0.361718 | $0.602873 |
| Physics (`v3.1.4`, `r0` + `rep`) | 992 / 992 | 1,162,855 | 341,616 | 132,352 | $0.215965 | $0.359943 |
| Coding (`v3.1.1`, `r0` + `rep`) | 1,420 / 1,420 | 674,654 | 82,833 | 487,833 | $0.095023 | $0.158374 |

- **Zero-LLM-write ratio (`r0`, `write + read + judge` vs `read + judge`):** All three NeverTwice episodic arms made **0 LLM write calls ($0.00 write USD)** on all three D2 corpora (local RTX 5090 embedding/reranking compute is unbilled in API USD; `NT-lexical` uses zero LLM writes and zero GPU).
  - **LME-S `r0`:** `CC-matched` spent `$0.758009` total (97.80% on 4,746 write calls, 7,075,578 write prompt tokens + 292,294 completion tokens) vs `NT-hybrid` `$0.012478` (**60.75x** allowance USD, **60.74x** list USD). Excluding judge (`write+read` vs `read`): `$0.757141` vs `$0.011641` (**65.04x**).
  - **LoCoMo `r0`:** `CC-matched` spent `$0.086456` total (24.11% on 221 write calls) vs `NT-hybrid` `$0.070982` (**1.22x** `r0`, **1.66x** across `r0–r2` with judge; **1.23x** / **1.72x** excluding judge).
- **One transient transport retry:** LME-S recorded 7,775/7,776 HTTP 200 due to a single retried TLS handshake timeout during `CC-matched` ingestion; all scored rows completed.

---

## 4. Competitor admission boundary

**No SOTA or competitive-leadership claim is made.** Only `ClaudeCode-memory-matched` (a matched-LLM synthetic `MEMORY.md` baseline compressing the first 8,000 characters per session into `<= 60`-word bullets) was scored in the D2 matrix. Non-admitted systems represent runtime, persistence, or scoping blocks, **not** scored defeats.

| System | Version | Status | Notes |
|---|---|---|---|
| `NeverTwice-episodic` | `3.0.0` (`f844a31`) | `admitted` | Offline write → restart → recall verified; zero LLM write calls. |
| `ClaudeCode-memory-matched` | synthetic baseline | `admitted` | Matched-LLM `MEMORY.md` baseline; equal reader cap, different ingestion cost. |
| `ClaudeCode-native` | `2.1.304` | `admitted_binary_verified` | Separate native table only (see [2026-10-30 matrix](../remeasurement-2026-10-30/README.md)); never blended with matched arms. |
| `Mem0` | `2.2.0` | `runtime_failed` | `write_rc=0`, `read_rc=1`: Windows `portalocker`/`qdrant_local` close bug (`msvcrt` import halted). |
| `MemPalace` | `3.12.0` | `runtime_failed` | `mine_rc=1`, `search_rc=1`: `tokenizers.Tokenizer` missing `enable_truncation`. |
| `LangMem` | `0.0.30` | `blocked_no_persistent_store` | `InMemoryStore` only; cannot satisfy the restart-persistence gate without a DB service. |
| `Graphiti` | `0.30.2` / `1.0.1` | `not_admitted` | Missing `kuzu` dependency (no FalkorDB Docker daemon without VM/Docker). |
| `Graphifyy` | `0.9.93` | `scoped_coding_only` | AST/knowledge-graph CLI; not a conversational QA memory store. |

---

## 5. Development ablation (F11: M2 Dense A1) & deterministic guard stand (M4.2)

- **M2 Dense A1 (exposed dev split only: 25 LME-S + 60 LoCoMo `conv-30`/`conv-41`, 0 held-out leakage):** `1,757/1,757` HTTP 200, `reasoning_tokens=0`, Go allowance `$0.122796`, list `$0.204666`. Experimental `plan_direct` arms (`B`, `D`) were **pruned**; `rel_sess` was **retained**. At tight budget (`k=5`, 2,200 chars), `C_xrerank_k5_2200` lifted LoCoMo Judge from `27/47` to `35/47` and LME-S from `10/25` to `13/25` (while LME delivered recall fell from 87.50% to 79.17%). **M2 F4 caveat:** disabling reranking at `k <= 5` also activates per-session diversification, so this delta measures a combined policy change rather than pure cross-encoder precision. The `NC3` dense-pool structural failure disclosure (`assistant_carryover_trap` failed `Struct Pass`, `forbidden_sid_absent: False`, on dense arms `C`, `C_xrerank`, and `D`) is retained in the local unpublished archive.
- **M4.2 deterministic `guard_bench_v1` at `f844a31` (pure CPU, no Ollama):**
  - `guards_deterministic` (`27` guards): recall 57.61% [47.41%, 67.20%], precision 89.83%, FPR 4.32% (`<= 5%`), hard-negative FPR 7.04%, generic recall 97.50%, project recall 26.92%, 3.46 tokens/call, 0.0331 ms/call.
  - `universal_pack` (`11` guards): recall 21.74%, precision 90.91%, FPR 1.43%, hard-negative FPR 0.00%, generic recall 50.00%, project recall 0.00%, 1.15 tokens/call, 0.0131 ms/call.
  - `linter_or_test` (table-backed, generous): recall 45.65%, precision 100.00%, FPR 0.00%, generic recall 85.00%, project recall 15.38%.
  - **Caveat:** single-author synthetic stand; it does **not** override the live coding `2B` false-positive rate (2/24).

---

## 6. Mandatory disclosures (R1–R4) and product defaults (D1–D3)

- **R1 — Reproducibility:** D1 coding ran under `PREREG-M3-v3.1.1`, Physics and LoCoMo under `v3.1.4`, and LongMemEval-S under `v3.1.5` (carrying over 17 zero-duplicate items / 68 rows from `v3.1.4` with zero mismatches). Three operational deltas were amended in `v3.1.5` (exact duplicate-session handling for 2 byte-identical LME-S sessions, one-pass `embed_index` backfill on partial Ollama blip, and Windows read-only `.git` cleanup). Current harness scripts in the local unpublished audit archive match `v3.1.5`; exact SHA-256 hashes of historical `v3.1.1`/`v3.1.4` scripts are recorded in [summary.json](summary.json).
- **R2 — Measurement noise:** Identical-prompt outcome flips at `temperature=0` occurred in Physics (`8/48` pairs, 16.67%), LoCoMo (`30/576`, 5.21%), and LME-S (`2/180`, 1.11%). Identical-judge-prompt outcomes flipped in **`0/972` pairs (116 repeated non-abstention prompts; `0/1,024` including abstention) on LME-S** and **`0/2,618` pairs (309 repeated prompts) on LoCoMo**, localizing stochasticity to the reader/solver endpoint. Same-model reader/judge and subset replication limit generalization.
- **R3 — Comparator fairness:** Equal reader character caps do not equalize ingestion or total cost. `ClaudeCode-memory-matched` compresses the first 8,000 characters per session into `<= 60`-word notes, losing exact details needed by multi-session and update questions; avoid efficiency claims without full phase accounting.
- **R4 — Scope limits:** LME-S evaluates 94 answerable items plus 6 descriptive abstentions; LoCoMo Category-5 abstention was 87/90 vs `CC-matched` 90/90; Coding covers 8 generic and 16 project-specific guard families and charges the full Session-1 write to `2a`. Do not extrapolate single-task coding tokens to amortized multi-task workloads.

### Product defaults (no `nevertwice/` code changes in M4.3)

| ID | Recommendation |
|---|---|
| D1 | **Recommend `NEVERTWICE_XRERANK=0` (OFF) by default** pending an independent factorial ablation; keep opt-in for tight budgets (`+17–19 ms` p50 in M2). **Crucially, an OFF default cannot inherit the ON arm's confirmatory superiority claims.** |
| D2 | Keep `bge-m3` hybrid + `rel_sess` renderer as the engineering default, with BM25 lexical fallback. Keep `plan_direct` (`B`/`D`) pruned; renderer superiority itself remains unconfirmed. |
| D3 | Defer `reranker_ce.py` default change, `guards.py` precision improvements, compact relevance-gated coding injection, and coding-harness `json_mode=True` to **v3.2** with fresh validation. |

---

## 7. Verification & independent review

Independent verification completed before publication:
- Programmatic audit of all 3 D2 analyses (`Physics`, `LoCoMo`, `LME-S`) and D1 Coding (`0` discrepancies against saved JSON analyses).
- Independent `openai/gpt-6.3-astra#xhigh` claims review reproducing all 28 aggregate contrast summaries and all 5 LoCoMo exact sign-flip tests (`publishable with bounded claims`).
- Raw per-item answers, receipts, and immutable protocol manifests remain in the unpublished machine-local audit archive (not committed to Git).

---

## 8. v3.2.0 Update — V1.3 Coding Breakthrough, V2 Ablation, V3 Onboarding/Profiling & V4 Held-Out H2H

Generated strictly from [summary.json](summary.json) (verify offline with `python tools/verify_confirmatory_bundle.py`; regenerate charts with `python tools/plot_confirmatory.py`). Zero manual training, zero fine-tuning, zero LLM writes in Never Twice `episodic` / `code-episodic` modes.

![Data-driven v3.2 confirmatory chart generated from summary.json showing V4 Docker head-to-head QA accuracy, separate GPU and native CLI rows, and V1.3 coding token savings with Graphify addendum](hero-confirmatory.svg)

### Table 1 — V4 Stage 4B Docker Linux Matched Head-to-Head (`nevertwice-v4-h2h:py312-offline`)

Identical host offline `BAAI/bge-m3` (`fp16`, `max_length=2048`), identical 6,000-character reader cap, `deepseek-v4.1-flash` (`temperature=0`, `thinking=disabled`, `reasoning_tokens=0` across all `6,865` calls; `6,864` HTTP 200, `1` retried status-0, `0` 429s; exact Go allowance **$0.962531**, list **$1.604224**). Two-container restart-persistence verified offline.

| Arm | Type | LoCoMo V4 (`K=8`, QA-held-out) | LME-S V4 (`N=50` untouched, ALL NS) | Physics V4 (`noise_control_repeat_r3`) | LLM write USD |
|---|---|---:|---:|---:|---:|
| `NeverTwice-v3.2-xr0_dv1` | CPU parity (`0`-LLM) | **57.81%** (74/128) | 22.00% (11/50) | **53.91%** | **$0.00** |
| `Mem0-v2.2-raw` | Qdrant+BM25 (`infer=False`) | 54.69% (70/128) | 28.00% (14/50) | — | $0.00 |
| `ClaudeCode-memory-matched` | Synthetic `MEMORY.md` | 42.97% (55/128) | 34.00% (17/50) | 51.50% | **$0.4153** (`$0.3953` LME-S, 92.6% of bill; `$0.0200` LoCoMo) |
| `LangMem-Persistent` | Native `SqliteStore` | 37.50% (48/128) | 24.00% (12/50) | — | $0.00 |
| `NeverTwice-v3.2-xr1_dv1`† | Separate GPU-CE row | **66.41%** (85/128) | 30.00% (15/50) | 49.81% | **$0.00** |

- **Primary parity verdict (`xr0_dv1`):** **Only ONE contrast is `SUPERIOR`**: LoCoMo `xr0_dv1` vs `LangMem-Persistent` (**+20.31 pp** `[+13.28, +27.34]`, `8W/0T/0L`, Holm boot `p=0.0006`, Holm exact `p=0.0234`). `xr0_dv1` vs `ClaudeCode-memory-matched` is **`INCONCLUSIVE`** (+14.84 pp, Holm exact `p=0.0938`); vs `Mem0-v2.2-raw` is `NO_SIGNIFICANT_DIFF` (+3.12 pp).
- **†Separate GPU-CE row (`xr1_dv1`):** 5.7×–8.9× slower query latency (`543.5` vs `95.2 ms` on LoCoMo; `7,812` vs `874 ms` on LME-S). Do not substitute into parity comparisons. On LoCoMo, `xr1_dv1` beat all three matched arms (`+11.72` to `+28.91 pp`, Holm exact `p<=0.0313`) and was `INCONCLUSIVE` vs `xr0_dv1` (+8.59 pp, exact `p=0.0625`).
- **LME-S granularity confound:** `NeverTwice` episodic notes filled `59–61%` of the 6,000-char cap (truncating long assistant replies: `single-session-assistant` `0/6` vs `6/6` for unchunked `Mem0`/`LangMem`), whereas unchunked sessions crowded out `multi-session` questions (`NeverTwice`/`CC` `4/13` vs `Mem0`/`LangMem` `0/13`). `N=50` has low power (`MDE ~+-15 pp`); **all LME-S contrasts are `NO_SIGNIFICANT_DIFF`**.
- **Physics `noise_control_repeat_r3`:** Same `20` chains (`86` subtasks, **not** unseen). Half of the `xr0` vs `xr1` `-4.11 pp` NS dip came from identical empty-context `si==0` LLM non-determinism (`39/60` vs `35/60`); `si>0` subtasks were tied (`80/198` vs `76/198` vs `81/198`).
- **Judge audit scope:** Flip-check `40/40` (`100.0%`, κ=`1.0`); `openai/gpt-6.3-astra#xhigh` cross-family audit `19/20` (κ=`0.8936`). Both graded `xr0_dv1` outputs only (`Astra` slice covered `4/8` dialogues).
- **Non-admitted competitors (integration outcomes, not benchmark losses):** `Mem0-v2.2-infer` (`HTTP 403` prior to UA header update), `MemPalace 3.12.0` (`TimeoutExpired 120s` offline), `Graphiti 1.0.1` (`api_incompatible`: removed `kuzu_driver`, replaced `OpenAIClient` with `LLMRuntime`). `Mem0-v2.2-raw` ran `infer=False` without spaCy; `LangMem-Persistent` stored unchunked full sessions in native `SqliteStore`.

### Table 2 — Separate Native CLI Table (Harness-Level on DeepSeek Proxy)

Unmodified `claude 2.1.287` and `codex 0.172.0` binaries in isolated profiles (live user configs untouched), routed via local pure-stdlib proxy to `opencode-go/deepseek-v4.1-flash` (`temperature=0`, `thinking=disabled`, `reasoning_tokens=0`). **NOT proprietary Claude or GPT models; never blend with Table 1.**

| Native CLI | Admission Status | LoCoMo V4 (`160/160`, `K=8`) | Cat-5 Abstention | LME-S V4 | Total Go USD |
|---|---|---:|---:|---:|---:|
| `ClaudeCode-native-2.1.287` | `admitted_with_memory` (`14.5–44.0 kB` `MEMORY.md`+topics) | **68.75%** (88/128) | 29/32 | `3/7` partial (stopped at `$1.00` soft cap) | $1.118133 |
| `codex 0.172.0` | `admitted_stateless_default` (`0/1` cross-process recall) | — | — | — | $0.003002 (adm.) |

- Full-haystack native Auto Memory ingestion cost `$0.1434` on LoCoMo (`+$0.1777` read; `token_f1=0.3116` vs `xr1_dv1` `0.4126`) and exact mean `$0.0952/item` write (`$0.1001/item` w+r Go allowance; `7/20` completed) on LME-S vs `$0.00` write USD for Never Twice. Grand total native receipts `$1.118133` split into `$1.022149` completed proxy + `$0.002799` judge + **`$0.093184` aborted** (`conv-47` timeout `$0.018478` + `LME #8` budget stop `$0.074706`). Descriptive dialogue-level gap vs `xr1_dv1` on LoCoMo: `+2.34 pp [-3.13, +8.59]`, exact `p=0.6719` (`4W/1T/3L`).

### Table 3 — V1.3 Executable Coding (`N=60` Track A, `M=20x4` Track B) + Graphify `0.9.132` Addendum

All coding arms used `json_mode=True` (`0` `BAD_JSON`), `0` `reasoning_tokens`, and `0` LLM write calls (`code-episodic` for Never Twice; `--code-only` tree-sitter AST for Graphify, `prose_local_admitted=false`, capped at `<=1,200` chars).

| Arm | Track A `pass_2a` / `pass_2b` | Track A `tokens_2a` | Track A `2a+2b` total | Track A `2a+2b` uncached | Track B (`M=20x4`) pass / total tok |
|---|---:|---:|---:|---:|---:|
| `NeverTwice-memory-no-guards` | **60/60** / **60/60** | **1,233.2** | **2,340.6** | 2,140.1 | 78/80 / 6,284.4 |
| `NeverTwice-memory-with-guards` | **60/60** / 58/60 | 1,312.3 | 2,504.2 (**-35.91%** vs Stateless) | 2,243.9 | 78/80 / 6,061.4 (`break_even_K=1`) |
| `Graphify-code-only` (`0.9.132`) | **60/60** / **60/60** | 1,337.3 | 2,619.5 | **1,949.6** | **80/80** / **5,961.9** |
| `Stateless-reopen` | 59/60 / **60/60** | 2,182.0 | 3,907.2 | 3,519.0 | 75/80 / 7,707.8 |

- **V1.3 & Graphify caveats:** In the frozen V1.3 run, `33/60` learned guards inverted to `Fix:` synthesis (fixed post-run in `e65065c`); `NT-mem+g` showed no gain over `NT-mem-nog`; savings came from skipping `list_files`/`read_file` turns (no irrelevant-memory control); Track B cumulative uncached tokens lost significance at `K=3` (`p=0.1182`) and `K=4` (`p=0.1360`); `exercises_guarded_construct` is small (`n=18`, CP95 upper `0.1533`). `NeverTwice-no-guards` beat `Graphify` on Track A total tokens (`-278.9`, `p=0.0034`), while `Graphify` showed lower uncached tokens (`-190.4` to `-294.3`, `p=0.0`) — **confounded by prompt-cache regime across non-contemporaneous runs** (`28.4%` cache hits for sequential `Graphify` vs `9.6%–11.6%` in earlier interleaved V1.3; do not interpret uncached/cost diffs causally). `Graphify` also logged `2` self-corrected `repeated_mistake` events in Track A (`C27/2a`, `C52/2a`) and `2` in Track B (`C25/T3`, `C27/2a`) while still passing all tests. Track B differences between Never Twice and Graphify were NS (`p=0.35`/`0.81`).

### V2 2×2 Ablation & V3 Isolated Onboarding / Profiling Summary

- **V2 (`xrerank x diversify`, RTX 5090 offline, 0 fallbacks):** `_resolve_diversify("auto") -> True` enabled across budgets (`coding_dev` `N=30` projects: `xr1_dv1 - xr1_dv0` MRR `+0.0028 [+0.0008, +0.0053]`; `LoCoMo dev` `K=2` caveat; `physics_dev` ceiling `1.000`); `NEVERTWICE_XRERANK="auto"` unchanged.
- **V3 onboarding & airplane-mode:** Real binaries detected (`claude 2.1.287`, `codex-cli 0.172.0`, `opencode v2.4.5`; `cursor NOT_INSTALLED`). Cold-start hooks: `SessionStart` p50/p95 `54.73 / 58.12 ms`, `PreToolUse` `61.55 / 65.75 ms`. FTS5 scaling delta (`100 -> 4,000` notes): `+11.4 ms` (`2.0 s` floor caused by Windows loopback refusal on dead `OLLAMA_HOST`). Offline RTX 5090 `xr1_dv1`: recall p50/p95 **`30.83 / 41.17 ms`**, peak CUDA VRAM **`2,190 MiB`**. Socket-blocked Airplane-Mode: **`0` external network attempts** (`captured=True, recall_hits=1, doctor_ok=True`; `peak_rss_mib` returned `0.0` due to missing ctypes `argtypes`).

---

## 9. V5 Confirmatory Evaluation (`e32c1a1` — Zero Manual Training, Zero LLM Writes)

Generated strictly from [summary.json](summary.json) (verify offline with `python tools/verify_confirmatory_bundle.py`; regenerate charts with `python tools/plot_confirmatory.py`). **No SOTA claims.** Separate tables keep 0-LLM-write CPU parity, GPU/LLM-write, Native CLI, and executable coding strictly apart.

- **Benchmarked HEADs:** `e32c1a112d31a76c8778ed15ad960c5cb5a60816` (H2H `NeverTwice-v4-CPU` / `NeverTwice-v4-CE` and BEAM 128k); frozen pre-A3 date-fixed baseline `NeverTwice-B0-A1-d1m1` at `c75e7516f0a22c1092889c2e96ec99507ee3336b`; **A6 interleaved coding (`Table 4`)** pinned to **`c83549f3511f7f24bd21cb5e486571e1b6eabb0c`** (`PREREG-V5-CODING.json`, completed before `e32c1a1`).
- **Post-benchmark bugfix (`2bc5b4e`, disclosed):** All V5 H2H (`LME-S N=250 + 14 _abs`) and BEAM 128k (`20` clusters) numbers below were measured on frozen `e32c1a1` (A6 coding on `c83549f`). Post-benchmark commit `2bc5b4e` fixes 4 defects in `nevertwice/memory_search.py` surfaced by full `pytest`: (a) `_apply_temporal_boost_and_endpoints` re-sorted by pre-CE/pre-diversify hybrid `score` even on non-temporal queries (so `e32c1a1`'s `v4-CPU 80.40%` ran non-temporal queries in score order rather than session-diversified order, and `v4-CE 73.20%` had a pre-CE `RERANK_POOL=15` cut followed by `_apply_temporal_boost_and_endpoints` overwriting CE's primary ranking with hybrid `score` on non-temporal queries), (b) `KeyError: 'score'` on scoreless reranked hits, (c) `_guarded_rare_bridge` re-injecting already-folded `earlier` siblings, and (d) `use_two_pool` omitting `assistant_candidates` from hybrid `_low_confidence`. Paid V5 H2H has **not** been re-run on `2bc5b4e`; neither corrected arm inherits frozen `e32c1a1` percentages.
- **Frozen protocol:** `PREREG-V5-H2H.json` SHA-256 `fb8b0c898d7e89bca67ee0a7585517c4eadec5c51ec4498db6064de7dc13bf06`; split manifest SHA-256 `9f392c31a77a02d7f81c3173a2a88c0c836dc6251bce7e20cf69078955025c7a`.
- **Model, embedder & spend:** `opencode-go/deepseek-v4.1-flash` (`temperature=0`, `thinking=disabled`, `max_reasoning_tokens=0` across all `24,923` logged calls: `16,448/16,451` LME, `4,000/4,002` BEAM, `4,155/4,470` proxy incl. retried `429`s; `0` empty completions). Shared offline `BAAI/bge-m3` (`1024d`, `max_length=2048`). Reconciled OpenCode Go allowance USD: **`$4.704248`** (`LME $2.380688` + `BEAM $0.285712` + `Proxy $2.037848`; **NeverTwice write USD = `$0.00`**). Local RTX 5090 compute is unbilled in API USD.
- **Hardware & fallback clarification:** `"CPU parity"` in Table 1 means **cross-encoder-disabled (`CE=0`)** retrieval sharing local **CUDA FP16 `BAAI/bge-m3`** embeddings (not CPU-only embedding inference). On LME-S, `NeverTwice-v4-CPU` hit `4` lexical fallbacks and `NeverTwice-B0-A1-d1m1` hit `2` lexical fallbacks.
- **Exposure disclosure:** LongMemEval-S is **Tier-2 cleaned-campaign-held-out** (`N=250` answerable + `14 _abs`), with **all `264/264` selected question IDs overlapping the historical uncleaned `longmemeval_s.json` benchmark** (`research/results/head_to_head_s.json`, 2026-09). **BEAM 128k** (`20` conversations) is untouched **secondary external evaluation** (see protocol deviations below).

![Data-driven V5 confirmatory chart generated from summary.json showing LongMemEval-S Tier-2 N=250, BEAM 128k 20-cluster accuracy, and A6 interleaved executable coding tokens](v5-confirmatory-hero.svg)

### V5 Table 1 — LongMemEval-S Tier-2 (`N=250 + 14 _abs`, Primary 0-LLM-write CPU Parity)

| Arm | Class | Answerable (`N=250`) | `_abs` (`N=14`) [CP95%] | `p50` ret ms | Med chars | Write USD |
|---|---|---:|---:|---:|---:|---:|
| `NeverTwice-v4-CPU` | Primary (`0`-LLM, `0`-CE) | **201/250 (80.40%)** | 13/14 (92.86%) `[66.13, 99.82]` | 233.36 | 3,507 | **$0.00** |
| `NeverTwice-B0-A1-d1m1` | Frozen `c75e751` (`0`-LLM) | 149/250 (59.60%) | **14/14 (100.00%)** `[76.84, 100.0]` | 223.38 | 3,801 | **$0.00** |
| `Mem0-v2.2-raw` | Qdrant+BM25 (`infer=False`) | 91/250 (36.40%) | 13/14 (92.86%) `[66.13, 99.82]` | 151.66 | 6,000 | $0.00 |
| `LangMem-Persistent` | Native `SqliteStore` | 87/250 (34.80%) | 12/14 (85.71%) `[57.19, 98.22]` | 60.67 | 6,000 | $0.00 |
| `MemPalace-3.12.0`* | Descriptive 384d ONNX | 157/250 (62.80%) | 13/14 (92.86%) `[66.13, 99.82]` | 1,268.05 | 6,000 | $0.00 |

- **Primary Holm `m=3` family (`NeverTwice-v4-CPU`):**
  - vs `NeverTwice-B0-A1-d1m1`: **`+20.80 pp` `[+15.20, +26.80]`**, `59W / 7L`, exact `p=2.383e-11`, **Holm `p=2.383e-11`** (`SUPERIOR`)
  - vs `Mem0-v2.2-raw`: **`+44.00 pp` `[+36.80, +51.60]`**, `123W / 13L`, exact `p=1.239e-23`, **Holm `p=3.718e-23`** (`SUPERIOR`)
  - vs `LangMem-Persistent`: **`+45.60 pp` `[+38.00, +53.20]`**, `130W / 16L`, exact `p=2.215e-23`, **Holm `p=4.430e-23`** (`SUPERIOR`)
- **Descriptive non-parity contrasts:** vs `MemPalace-3.12.0`* `+17.60 pp` `[+11.60, +24.00]` (`58W/14L`, exact `p=1.646e-07`); vs `NeverTwice-v4-CE` `+7.20 pp` `[+3.60, +10.80]` (`21W/3L`, exact `p=2.772e-04`).
- **By `question_type` (`NeverTwice-v4-CPU`):** `knowledge-update` 37/38, `single-session-user` 33/35, `temporal-reasoning` 56/67, `multi-session` 44/64, `single-session-preference` 11/16, `single-session-assistant` 20/30 (vs `B0` 2/30).
- **D11 `_abs` guard (HONEST CAVEAT):** **`NeverTwice-v4-CPU` FAILED D11** with **1** `1->0` regression vs `B0` (`a96c20ee_abs`, answered `'Harvard University'` instead of abstaining); **`NeverTwice-v4-CE` PASSED D11 (`14/14`, `0` regressions)**.

### V5 Table 2 — Separate GPU / LLM-Write Class (`m=1` full `N=250` + Nested Descriptive Slices)

| Arm | Class | Slice | Accuracy | `_abs` | `p50` ret ms | Write USD (Go) | End-to-End USD (Go) |
|---|---|---:|---:|---:|---:|---:|---:|
| `NeverTwice-v4-CE`† | GPU `ResidentReranker` (`0`-LLM) | `N=250` | **183/250 (73.20%)** | **14/14 (100.00%)** | 191.54 | **$0.00** | **$0.023315** |
| `ClaudeCode-memory-matched` | Synthetic `MEMORY.md` (LLM-write) | `N=250` | 107/250 (42.80%) | 13/14 (92.86%) | 0.62 | **$2.111927** | $2.157244 |
| `Mem0-v2.2-infer` | LLM-write (`4`/type nested) | `N=24` | 21/24 (87.50%) | — | 172.71 | **$0.644238** | $0.646870 |
| `Graphiti-1.0.1` | FalkorDB+LLM (capped at `$1.50`) | `N=3` | 2/3 (66.67%) | — | 151.86 | **$1.393610*** | $1.393914 |

- **Inferential `m=1` (`N=250`):** `NeverTwice-v4-CE` vs `ClaudeCode-memory-matched`: **`+30.40 pp` `[+23.60, +37.20]`**, `89W / 13L`, exact `p=4.302e-15` (`SUPERIOR`).
- **End-to-end Table 2 accounting (write + reader + judge, Go allowance USD):** `NeverTwice-v4-CE` `$0.00 + $0.019314 + $0.004001 = $0.023315`; `ClaudeCode-memory-matched` `$2.111927 + $0.041354 + $0.003963 = $2.157244`; `Mem0-v2.2-infer` `$0.644238 + $0.002239 + $0.000393 = $0.646870`; `Graphiti-1.0.1` `$1.393610 + $0.000252 + $0.000052 = $1.393914`.
- **Nested descriptive slices (never extrapolated to `N=250`):**
  - `Mem0-v2.2-infer` (`N=24`): `21/24 (87.50%)` vs `NeverTwice-v4-CE` `18/24 (75.00%)` (`-12.50 pp [-29.17, +4.17]`, `1W/4L`, exact `p=0.375`, NS) and vs `NeverTwice-v4-CPU` `22/24 (91.67%)` (`+4.17 pp [0.0, +12.50]`, `1W/0L`, exact `p=1.0`, NS).
  - `Graphiti-1.0.1` (`N=3`, `*`): total write USD **`$1.393610`** comprises **`$1.121480` on the 3 scored units** plus **`$0.272130` of aborted unit-4 writes** before the pre-call HTTP `402` `$1.50` arm cap triggered. `2/3 (66.67%)`, `0W/0L` tie vs both `NeverTwice-v4-CE` and `NeverTwice-v4-CPU`.

### V5 Secondary External Evaluation — BEAM 128k (`20` independent clusters, equal weight)

> **Protocol deviations (confirmatory-success wording withdrawn):** BEAM 128k used a **custom binary rubric judge** rather than the preregistered official scorer, and **failed** the preregistered zero-abstention-regression criterion (`6` abstention regressions vs `Mem0-v2.2-raw`, `6` vs `LangMem-Persistent`, and `1` regression + `1` gain vs `B0`). Treat BEAM 128k strictly as a secondary external evaluation.

| Arm | Cluster mean | Micro (`400` q) | Abstention (`40` q) | Contrast vs `NT-v4-CPU` (Holm `m=3`) |
|---|---:|---:|---:|---|
| `NeverTwice-v4-CPU` | **37.75%** | 151/400 | 34/40 | reference |
| `NeverTwice-v4-CE`† | 36.25% | 145/400 | 33/40 | separate GPU row |
| `NeverTwice-B0-A1-d1m1` | 35.50% | 142/400 | 34/40 | `+2.25 pp [-1.50, +6.25]`, sign-flip `p=0.3379`, Holm `p=0.3379` (NS) |
| `Mem0-v2.2-raw` | 17.75% | 71/400 | **40/40** | **`+20.00 pp [+15.50, +24.50]`**, sign-flip `p=7.629e-06`, Holm `p=2.289e-05` |
| `LangMem-Persistent` | 17.75% | 71/400 | **40/40** | **`+20.00 pp [+15.25, +24.75]`**, sign-flip `p=7.629e-06`, Holm `p=2.289e-05` |

### V5 Dual Judge Audit (Blind Cross-Family `openai/gpt-6.3-astra#xhigh` + DeepSeek Order-Flip)

Diagnostic audit only (`primary_scores_altered = false`). All arm labels and DeepSeek verdicts were stripped before sending to `openai/gpt-6.3-astra#xhigh`. `"Balanced"` applies to **`question_type` only**: the `48` answerable responses cover **`44` distinct questions** with **`0` `B0` responses**; the `28` discordant `_abs` responses cover **`4` distinct questions**; and the DeepSeek order-flip check also varied rubric wording.
- **Overall (`n=76`: `48` balanced answerable + all `28` discordant `_abs`):** DeepSeek vs blind Astra **`97.37%` (`74/76`, `κ=0.9435`)**; DeepSeek orig vs order-flip **`96.05%` (`73/76`, `κ=0.9145`)**. Zero disagreements on any NeverTwice item (`v4-CPU`, `v4-CE`, `B0`).
- **Answerable balanced (`n=48`):** DeepSeek vs Astra **`97.92%` (`κ=0.9579`)**; orig vs flip **`97.92%` (`κ=0.9579`)**.
- **Discordant `_abs` (`n=28`):** DeepSeek vs Astra **`96.43%` (`κ=0.9000`)**; orig vs flip **`92.86%` (`κ=0.7879`)**.

### V5 Table 3 (Native CLI Reference) & Table 4 (A6 Interleaved Executable Coding + A4 Resident CE)

- **Table 3:** Reuses frozen V4 Native CLI receipts (`ClaudeCode-native-2.1.287` on DeepSeek proxy, Section 8 Table 2 above; separate harness-level table).
- **Table 4 (A6 interleaved 5-arm + irrelevant controls, pinned to `c83549f`, `680` rows, `2,595/2,596` HTTP 200, `0` `BAD_JSON`, `0` write tokens, `$0.081228` Go USD):**
  - `static-AST-only`: `60/60` & `60/60`, **`2,060.6`** total tok (`1,589.1` uncached), graph build **`22.44 ms`** (`66.7×` faster than `Graphify 0.9.132` `1,496.45 ms`; `3,566` vs `10,362` B).
  - `combined+fixed_guards`: `59/60` & `60/60`, **`0` `repeated_mistake_2a`** (vs `3` `Graphify`), **`2/60 fp_2b (3.33% > 2% target — disclosed)`**, **`2,333.6`** total (`-277.2` vs `Graphify`, Holm `p=0.0014`; `-1,631.7` vs `Stateless`, Holm `p=0.0008`), `1,516.5` uncached (`+57.8` vs `Graphify`, Holm `p=0.2892`, NS).
  - `Graphify-0.9.132-code-only`: `60/60` & `60/60`, `3` `repeated_mistake_2a`, `2,610.7` total (`1,458.7` uncached).
  - `episodic-only`: `59/60` & `59/60`, `2,994.5` total (`1,889.4` uncached).
  - `Stateless`: `58/60` & `60/60`, `3,965.2` total (`2,393.0` uncached).
  - Irrelevant controls (`n=20`): `control-irrelevant-code-only` lowered Stateless turns (`6.17 -> 3.25`, `2,875.8` tok); `control-irrelevant-mixed` inflated to `4,740.2` tok.
  - **B3 default-promotion gate note (resolved for `3.3.0`):** Individual A5 components did not reach standalone statistical significance, and A6 missed both the `fp_2b <= 2%` target (`3.33%`) and uncached-token improvement vs `Graphify` (`+57.8`, Holm `p=0.2892`). Per owner decision, `NEVERTWICE_TEMPORAL_PARSE` and `NEVERTWICE_RARE_BRIDGE` default to `0` (experimental opt-in) in `3.3.0` pending standalone `4.0.0` confirmation; `NEVERTWICE_TWO_POOL` remains `1`.
- **A4 Resident GPU CE (`BAAI/bge-reranker-v2-m3`, CUDA RTX 5090, `0` API):** Cold subprocess `p50/p95` `11,842.29 / 27,442.63 ms` → warm `rerank_scores` **`54.45 / 63.74 ms` (`217.5×`)**, warm `reorder` **`49.98 / 60.23 ms` (`237.0×`)**, `max |Δ| = 0.0` across `400` pairs, `0` fallbacks, peak VRAM `1,172.09 MiB`. CPU ONNX INT8 mini-CE remains deferred (none cached locally).
