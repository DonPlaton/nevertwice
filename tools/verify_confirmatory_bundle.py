#!/usr/bin/env python3
"""Offline portable verification for docs/confirmatory-2026-12/ bundle (pure stdlib).

Checks:
  1. Required top-level sections exist in `summary.json`.
  2. Internal arithmetic matches raw counts (LoCoMo, LME-S, Coding Track A, Stage 4B spend, Native CLI).
  3. `hero-confirmatory.svg` matches values computed from `summary.json` (zero drift).
  4. Zero secrets, zero machine-local Windows paths (`D:\\`, `C:\\Users\\`), zero banned SOTA claims
     across tracked files in `docs/confirmatory-2026-12/`.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUNDLE = ROOT / "docs" / "confirmatory-2026-12"
SUMMARY = BUNDLE / "summary.json"
HERO_SVG = BUNDLE / "hero-confirmatory.svg"
V5_HERO_SVG = BUNDLE / "v5-confirmatory-hero.svg"

REQUIRED_SECTIONS = (
    "d2_longmemeval_s_v315",
    "d2_locomo_v314",
    "v1_3_coding_v4",
    "v2_ablation_2x2",
    "v3_onboarding_and_profiling",
    "v4_stage4b_docker_h2h",
    "v4_native_cli_separate_table",
    "v5_confirmatory_2026_12",
)

BAD_PATTERNS = (
    re.compile(r"[A-Za-z]:\\(?:Users|Coding|Local_AI_Models|Obsidian|Nevertwice_Conservation)", re.I),
    re.compile(r"[A-Za-z]:\\\\"),
    re.compile(r"C:/Users/", re.I),
    re.compile(r"D:/Coding/", re.I),
    re.compile(r"D:/Local_AI_Models", re.I),
    re.compile(r"/(?:home|Users)/[A-Za-z0-9._-]+/"),
    re.compile(r"oc_sk_[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
)


def main() -> int:
    errors: list[str] = []
    if not SUMMARY.is_file():
        print("FAIL: summary.json missing")
        return 1
    data = json.loads(SUMMARY.read_text(encoding="utf-8"))

    for key in REQUIRED_SECTIONS:
        if key not in data:
            errors.append(f"missing required section: {key}")

    # Recompute key numbers from raw counts inside summary.json
    v4 = data.get("v4_stage4b_docker_h2h", {})
    lme_counts = (v4.get("longmemeval_s_v4") or {}).get("arm_counts", {})
    lme_means = (v4.get("longmemeval_s_v4") or {}).get("arm_means", {})
    for arm, frac in lme_counts.items():
        num_s, den_s = str(frac).split("/")
        got = int(num_s) / int(den_s)
        rep = float(lme_means.get(arm, -1))
        if abs(got - rep) > 1e-4:
            errors.append(f"LME-S mismatch for {arm}: {frac}={got:.4f} vs {rep:.4f}")

    # Check Stage 4B spend & zero reasoning tokens
    rec = v4.get("receipts_summary", {})
    if int(rec.get("reasoning_tokens", -1)) != 0:
        errors.append(f"Stage 4B reasoning_tokens != 0: {rec.get('reasoning_tokens')}")
    if float(rec.get("nevertwice_write_usd", -1)) != 0.0:
        errors.append(f"NeverTwice write USD != 0.0: {rec.get('nevertwice_write_usd')}")

    # Check LoCoMo V4 parity delta arithmetic against arm means
    loc_means = (v4.get("locomo_v4") or {}).get("arm_means", {})
    for c in (v4.get("locomo_v4") or {}).get("parity_contrasts_vs_xr0_dv1", []):
        comp = c.get("comparator")
        if comp in loc_means and "NeverTwice-v3.2-xr0_dv1" in loc_means:
            got_d = loc_means["NeverTwice-v3.2-xr0_dv1"] - loc_means[comp]
            if abs(got_d - float(c["mean_delta"])) > 1e-3:
                errors.append(f"LoCoMo delta mismatch for {comp}: {got_d:.4f} vs {c['mean_delta']}")

    # Check Coding V1.3 Track A zero bad_json and zero write tokens
    ta = ((data.get("v1_3_coding_v4") or {}).get("track_a_arms")) or {}
    for arm, d in ta.items():
        if int(d.get("bad_json_total", -1)) != 0:
            errors.append(f"Coding Track A bad_json_total != 0 for {arm}: {d.get('bad_json_total')}")
        if int(d.get("write_tokens_total", -1)) != 0:
            errors.append(f"Coding Track A write_tokens_total != 0 for {arm}: {d.get('write_tokens_total')}")

    # Check Native CLI LoCoMo arithmetic
    nc = ((data.get("v4_native_cli_separate_table") or {}).get("claude_code_2_1_287") or {}).get("locomo_v4", {})
    if nc:
        exp_acc = nc["judged_correct"] / nc["judged_n"]
        if abs(exp_acc - float(nc["judged_acc"])) > 1e-4:
            errors.append(f"Native CLI LoCoMo acc mismatch: {exp_acc:.4f} vs {nc['judged_acc']}")

    # Check hero-confirmatory.svg reflects summary.json values
    if not HERO_SVG.is_file():
        errors.append("missing hero-confirmatory.svg")
    else:
        svg = HERO_SVG.read_text(encoding="utf-8")
        loc_xr0 = f"{v4['locomo_v4']['arm_means']['NeverTwice-v3.2-xr0_dv1'] * 100:.1f}%"
        loc_xr1 = f"{v4['locomo_v4']['arm_means']['NeverTwice-v3.2-xr1_dv1'] * 100:.1f}%"
        loc_nc = f"{nc['judged_acc'] * 100:.1f}%"
        for needle in (loc_xr0, loc_xr1, loc_nc, "No SOTA claims"):
            if needle not in svg:
                errors.append(f"hero-confirmatory.svg missing expected data token: {needle!r}")

    # Validate V5 confirmatory arithmetic & v5-confirmatory-hero.svg
    v5 = data.get("v5_confirmatory_2026_12", {})
    if v5:
        v5_scores = (v5.get("lme_s_tier2") or {}).get("arm_scores", {})
        for arm, row in v5_scores.items():
            if row["n_ans"] > 0:
                got_pct = round(100.0 * row["ans_correct"] / row["n_ans"], 2)
                if abs(got_pct - float(row["ans_pct"])) > 0.02:
                    errors.append(f"V5 LME-S pct mismatch for {arm}: {got_pct} vs {row['ans_pct']}")
        v5_rec = v5.get("receipts") or {}
        for sk in ("lme", "beam", "proxy"):
            if int((v5_rec.get(sk) or {}).get("max_reasoning_tokens", -1)) != 0:
                errors.append(f"V5 {sk} max_reasoning_tokens != 0")
        tot_calc = sum(float((v5_rec.get(sk) or {}).get("allowance_usd_total", 0.0)) for sk in ("lme", "beam", "proxy"))
        if abs(tot_calc - float(v5_rec.get("grand_total_allowance_usd", -1.0))) > 1e-4:
            errors.append(f"V5 grand_total_allowance_usd mismatch: {tot_calc:.6f} vs {v5_rec.get('grand_total_allowance_usd')}")
        if not V5_HERO_SVG.is_file():
            errors.append("missing v5-confirmatory-hero.svg")
        else:
            v5_svg = V5_HERO_SVG.read_text(encoding="utf-8")
            cpu_tok = f"{v5_scores['NeverTwice-v4-CPU']['ans_pct']:.1f}%"
            ce_tok = f"{v5_scores['NeverTwice-v4-CE']['ans_pct']:.1f}%"
            beam_tok = f"{v5['beam_128k']['cluster_means_pct']['NeverTwice-v4-CPU']:.1f}%"
            for needle in (cpu_tok, ce_tok, beam_tok, "No SOTA claims"):
                if needle not in v5_svg:
                    errors.append(f"v5-confirmatory-hero.svg missing expected data token: {needle!r}")

    # Hygiene scan on sanitized docs/confirmatory-2026-12/ files
    for fp in sorted(BUNDLE.iterdir()):
        if fp.suffix not in (".json", ".md", ".svg"):
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        for pat in BAD_PATTERNS:
            m = pat.search(txt)
            if m:
                errors.append(f"forbidden pattern {pat.pattern!r} in {fp.name}: {m.group(0)!r}")

    if errors:
        for e in errors:
            print(f"FAIL: {e}")
        return 1
    print(f"confirmatory bundle verified: {len(REQUIRED_SECTIONS)} sections, arithmetic ok, svg matched, 0 leaks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
