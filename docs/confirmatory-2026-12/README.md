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
