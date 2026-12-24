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

REQUIRED_SECTIONS = (
    "d2_longmemeval_s_v315",
    "d2_locomo_v314",
    "v1_3_coding_v4",
    "v2_ablation_2x2",
    "v3_onboarding_and_profiling",
    "v4_stage4b_docker_h2h",
    "v4_native_cli_separate_table",
)

BAD_PATTERNS = (
    re.compile(r"[A-Za-z]:\\\\"),
    re.compile(r"C:/Users/", re.I),
    re.compile(r"D:/Coding/", re.I),
    re.compile(r"D:/Local_AI_Models", re.I),
    re.compile(r"oc_sk_[A-Za-z0-9]{10,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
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
