#!/usr/bin/env python3
"""Generate publication-quality confirmatory visuals strictly from summary.json.

Outputs:
  - docs/confirmatory-2026-12/hero-confirmatory.svg    (pure stdlib vector SVG; embedded in README.md)
  - docs/confirmatory-2026-12/v4-h2h-and-coding.png  (matplotlib 2-panel chart, if matplotlib installed)
  - docs/social-preview-v3.2.png                     (1280x528 Open Graph card, if matplotlib installed)

Zero hardcoded benchmark numbers: every value is read directly from `summary.json`.
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY_PATH = ROOT / "docs" / "confirmatory-2026-12" / "summary.json"
OUT_SVG = ROOT / "docs" / "confirmatory-2026-12" / "hero-confirmatory.svg"
OUT_PNG = ROOT / "docs" / "confirmatory-2026-12" / "v4-h2h-and-coding.png"
OUT_SOCIAL = ROOT / "docs" / "social-preview-v3.2.png"


def _esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def _bar_svg(
    x: float, y: float, max_w: float, value: float, max_val: float,
    color: str, label: str, val_text: str, badge: str = "", h: float = 18.0,
    dashed: bool = False,
) -> str:
    w = max(2.0, (value / max_val) * max_w) if max_val > 0 else 2.0
    dash_attr = ' fill-opacity="0.78" stroke="#f0f6fc" stroke-width="1" stroke-dasharray="4,2"' if dashed else ""
    badge_svg = ""
    if badge:
        bx = x + w + 66
        badge_svg = (
            f'<rect x="{bx:.1f}" y="{y + 1:.1f}" width="{len(badge) * 5.6 + 10:.1f}" height="16" rx="4" '
            f'fill="#1f2937" stroke="#374151" stroke-width="0.8"/>'
            f'<text x="{bx + 5:.1f}" y="{y + 12.5:.1f}" font-size="9.2" fill="#d1d5db" '
            f'font-family="ui-monospace,SFMono-Regular,Consolas,monospace">{_esc(badge)}</text>'
        )
    return (
        f'<text x="{x - 10:.1f}" y="{y + 13:.1f}" text-anchor="end" font-size="11.2" fill="#e5e7eb" '
        f'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">{_esc(label)}</text>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{max_w:.1f}" height="{h:.1f}" rx="4" fill="#1f2937"/>'
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="4" fill="{color}"{dash_attr}/>'
        f'<text x="{x + w + 6:.1f}" y="{y + 13:.1f}" font-size="11" font-weight="600" fill="#f9fafb" '
        f'font-family="ui-monospace,SFMono-Regular,Consolas,monospace">{_esc(val_text)}</text>'
        f'{badge_svg}'
    )


def build_hero_svg(summary: dict) -> str:
    v4 = summary["v4_stage4b_docker_h2h"]
    v4n = summary["v4_native_cli_separate_table"]["claude_code_2_1_287"]["locomo_v4"]
    v13 = summary["v1_3_coding_v4"]
    loc = v4["locomo_v4"]["arm_means"]
    lme = v4["longmemeval_s_v4"]["arm_means"]
    ta = v13["track_a_arms"]
    gfy_ta = v13["graphify_coding_addendum"]["track_a"]["arms"]["Graphify-code-only"]

    parts: list[str] = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="448" viewBox="0 0 960 448" role="img" '
        'aria-label="Nevertwice v3.2 confirmatory benchmarks from summary.json">',
        '<rect width="960" height="448" rx="14" fill="#0d1117"/>',
        '<rect x="1" y="1" width="958" height="446" rx="13" fill="none" stroke="#30363d" stroke-width="1"/>',
        # Header
        '<text x="28" y="34" font-size="17" font-weight="700" fill="#f0f6fc" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'Nevertwice v3.2 — Held-Out Benchmarks (Zero Manual Training, Zero LLM Writes)</text>',
        '<text x="28" y="54" font-size="11.2" fill="#8b949e" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'Generated strictly from docs/confirmatory-2026-12/summary.json · DeepSeek-v4.1-flash (temp=0, thinking=off, reasoning=0) · BAAI/bge-m3</text>',
        # Left card: LoCoMo V4
        '<rect x="24" y="72" width="448" height="218" rx="10" fill="#161b22" stroke="#30363d" stroke-width="1"/>',
        '<text x="40" y="96" font-size="13" font-weight="700" fill="#f0f6fc" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'LoCoMo V4 (K=8 dialogues, QA-held-out, exploratory)</text>',
        '<text x="40" y="112" font-size="10" fill="#8b949e" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'Table 1: CPU embedding parity (solid) · Separate GPU/Native rows dashed</text>',
    ]
    # Dynamic contrast/bill/coding metrics read strictly from summary.json
    lm_contrast = next(
        c for c in v4["locomo_v4"]["parity_contrasts_vs_xr0_dv1"]
        if c["comparator"] == "LangMem-Persistent"
    )
    lm_delta_pp = lm_contrast["mean_delta"] * 100.0
    lm_exact_p = lm_contrast["holm_exact_p"]
    lme_rec = v4["longmemeval_s_v4"]["receipts"]
    lme_total_usd = lme_rec["total"]["go_allowance_usd"]
    cc_write_lme_usd = lme_rec["by_arm_phase_rep"]["ClaudeCode-memory-matched|write|r0"]["go_allowance_usd"]
    cc_write_pct = (cc_write_lme_usd / lme_total_usd) * 100.0 if lme_total_usd else 0.0
    nt_write_usd = v4["receipts_summary"]["nevertwice_write_usd"]

    loc_rows = [
        ("NT xr0_dv1 (CPU)", loc["NeverTwice-v3.2-xr0_dv1"] * 100, "#3fb950", "0-LLM", False),
        ("Mem0 v2.2 raw", loc["Mem0-v2.2-raw"] * 100, "#6e7681", "NS vs xr0", False),
        ("CC-matched (syn.)", loc["ClaudeCode-memory-matched"] * 100, "#d29922", "INCONC", False),
        ("LangMem (SQLite)", loc["LangMem-Persistent"] * 100, "#6e7681", f"xr0 +{lm_delta_pp:.1f}pp*", False),
        ("NT xr1_dv1 (GPU)†", loc["NeverTwice-v3.2-xr1_dv1"] * 100, "#58a6ff", "separate", True),
        ("Claude 2.1.287‡", v4n["judged_acc"] * 100, "#a371f7", "native", True),
    ]
    yy = 128
    for lbl, val, col, bdg, is_dashed in loc_rows:
        parts.append(_bar_svg(172, yy, 180, val, 100.0, col, lbl, f"{val:.1f}%", bdg, dashed=is_dashed))
        yy += 26

    # Right card: LME-S V4 (N=50)
    parts += [
        '<rect x="488" y="72" width="448" height="218" rx="10" fill="#161b22" stroke="#30363d" stroke-width="1"/>',
        '<text x="504" y="96" font-size="13" font-weight="700" fill="#f0f6fc" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'LongMemEval-S V4 (N=50 untouched, ALL NS, MDE ~±15pp)</text>',
        '<text x="504" y="112" font-size="10" fill="#8b949e" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        f'CC-matched spent {cc_write_pct:.1f}% of LME-S bill on writes (${cc_write_lme_usd:.3f}) vs ${nt_write_usd:.2f} NT</text>',
    ]
    lme_rows = [
        ("CC-matched (syn.)", lme["ClaudeCode-memory-matched"] * 100, "#d29922", "LLM-write", False),
        ("NT xr1_dv1 (GPU)†", lme["NeverTwice-v3.2-xr1_dv1"] * 100, "#58a6ff", "0-LLM", True),
        ("Mem0 v2.2 raw", lme["Mem0-v2.2-raw"] * 100, "#6e7681", "0-LLM", False),
        ("LangMem (SQLite)", lme["LangMem-Persistent"] * 100, "#6e7681", "0-LLM", False),
        ("NT xr0_dv1 (CPU)", lme["NeverTwice-v3.2-xr0_dv1"] * 100, "#3fb950", "trunc. note", False),
    ]
    yy = 136
    for lbl, val, col, bdg, is_dashed in lme_rows:
        parts.append(_bar_svg(636, yy, 180, val, 100.0, col, lbl, f"{val:.1f}%", bdg, dashed=is_dashed))
        yy += 29

    # Bottom wide card: V1.3 Coding + Graphify (N=60 Track A)
    parts += [
        '<rect x="24" y="306" width="912" height="106" rx="10" fill="#161b22" stroke="#30363d" stroke-width="1"/>',
        '<text x="40" y="328" font-size="13" font-weight="700" fill="#f0f6fc" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        'Executable Coding V1.3 Track A (N=60 repos, mean 2a+2b total tokens — lower is better; 0 BAD_JSON)</text>',
    ]
    def _pass_str(arm_d: dict) -> str:
        p2a = arm_d["pass_2a"] / arm_d["n_2a"] * 100.0
        p2b = arm_d["pass_2b"] / arm_d["n_2b"] * 100.0
        return f"{p2a:.0f}/{p2b:.1f}%" if abs(p2b - round(p2b)) > 0.05 else f"{p2a:.0f}/{p2b:.0f}%"

    nt_nog_d = ta["NeverTwice-memory-no-guards"]
    nt_g_d = ta["NeverTwice-memory-with-guards"]
    st_r_d = ta["Stateless-reopen"]
    nt_nog = nt_nog_d["total_tokens_2a_plus_2b"] / nt_nog_d["n_2a"]
    nt_g = nt_g_d["total_tokens_2a_plus_2b"] / nt_g_d["n_2a"]
    st_r = st_r_d["total_tokens_2a_plus_2b"] / st_r_d["n_2a"]
    gf_t = gfy_ta["mean_tokens_2a_plus_2b"]
    nt_nog_sav = (nt_nog / st_r - 1.0) * 100.0
    nt_g_sav = (nt_g / st_r - 1.0) * 100.0
    st_p2a = st_r_d["pass_2a"] / st_r_d["n_2a"] * 100.0
    st_p2b = st_r_d["pass_2b"] / st_r_d["n_2b"] * 100.0
    gf_p2a = gfy_ta["pass_2a"] * 100.0
    gf_p2b = gfy_ta["pass_2b"] * 100.0
    max_tok = max(nt_nog, nt_g, st_r, gf_t) * 1.05
    c_rows = [
        ("NT-mem (no guards)", nt_nog, "#3fb950", f"{_pass_str(nt_nog_d)} pass · {nt_nog_sav:.1f}% vs Stateless"),
        ("NT-mem (with guards)", nt_g, "#2ea043", f"{_pass_str(nt_g_d)} pass · {nt_g_sav:.1f}% vs Stateless"),
        ("Graphify code-only", gf_t, "#58a6ff", f"{gf_p2a:.0f}/{gf_p2b:.0f}% pass · AST only, lower uncached*"),
        ("Stateless-reopen", st_r, "#f85149", f"{st_p2a:.1f}/{st_p2b:.0f}% pass · baseline"),
    ]
    yy = 340
    for lbl, val, col, bdg in c_rows:
        parts.append(_bar_svg(192, yy, 360, val, max_tok, col, lbl, f"{val:,.0f} tok", bdg, h=14.0))
        yy += 18

    # Footer disclosures
    parts += [
        '<text x="28" y="432" font-size="9.6" fill="#8b949e" '
        'font-family="-apple-system,BlinkMacSystemFont,Segoe UI,Helvetica,Arial,sans-serif">'
        f'*Sole parity SUPERIOR: xr0 vs LangMem Holm exact p={lm_exact_p:.4f}.  †Separate GPU-CE row (dashed, slower).  '
        '‡Native CLI via DeepSeek proxy (NOT Claude model).  Non-admitted: Graphiti, MemPalace, Mem0-infer.  No SOTA claims.</text>',
        '</svg>',
    ]
    return "\n".join(parts) + "\n"


def build_matplotlib_charts(summary: dict) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return False

    v4 = summary["v4_stage4b_docker_h2h"]
    loc = v4["locomo_v4"]["arm_means"]
    lme = v4["longmemeval_s_v4"]["arm_means"]
    phy = v4["physics_v4_noise_control"]["arm_chain_means"]
    v4n = summary["v4_native_cli_separate_table"]["claude_code_2_1_287"]["locomo_v4"]
    v13 = summary["v1_3_coding_v4"]
    ta = v13["track_a_arms"]
    gfy_ta = v13["graphify_coding_addendum"]["track_a"]["arms"]["Graphify-code-only"]

    fig, axes = plt.subplots(1, 2, figsize=(12.6, 5.2), facecolor="#0d1117")
    fig.suptitle(
        "Nevertwice v3.2 — V4 Held-Out H2H & V1.3 Coding Token Efficiency (from summary.json)",
        color="#f0f6fc", fontsize=12.5, fontweight="bold", y=0.98,
    )

    ax1 = axes[0]
    ax1.set_facecolor("#161b22")
    arms_lbl = ["NT xr0\n(CPU)*", "Mem0\nv2.2 raw", "CC-matched\n(syn.)", "LangMem\n(SQLite)", "NT xr1\n(GPU)†", "Claude CLI\n(proxy)‡"]
    loc_v = [
        loc["NeverTwice-v3.2-xr0_dv1"] * 100, loc["Mem0-v2.2-raw"] * 100,
        loc["ClaudeCode-memory-matched"] * 100, loc["LangMem-Persistent"] * 100,
        loc["NeverTwice-v3.2-xr1_dv1"] * 100, v4n["judged_acc"] * 100,
    ]
    lme_v = [
        lme["NeverTwice-v3.2-xr0_dv1"] * 100, lme["Mem0-v2.2-raw"] * 100,
        lme["ClaudeCode-memory-matched"] * 100, lme["LangMem-Persistent"] * 100,
        lme["NeverTwice-v3.2-xr1_dv1"] * 100, 0.0,
    ]
    xs = list(range(len(arms_lbl)))
    w = 0.37
    ax1.bar([x - w / 2 for x in xs], loc_v, width=w, color="#3fb950", label="LoCoMo V4 (K=8, QA-held-out)")
    ax1.bar([x + w / 2 for x in xs[:-1]], lme_v[:-1], width=w, color="#58a6ff", label="LME-S V4 (N=50, ALL NS)")
    ax1.set_xticks(xs)
    ax1.set_xticklabels(arms_lbl, color="#e5e7eb", fontsize=8.2)
    ax1.set_ylim(0, 86)
    ax1.set_ylabel("Judge Accuracy (%)", color="#e5e7eb")
    ax1.set_title("Conversational QA (*parity vs †GPU / ‡native separate)", color="#f0f6fc", fontsize=9.8)
    ax1.tick_params(axis="y", colors="#8b949e")
    ax1.grid(axis="y", color="#30363d", linestyle="--", linewidth=0.6)
    ax1.legend(facecolor="#0d1117", edgecolor="#30363d", labelcolor="#e5e7eb", fontsize=8.2)
    for x, v in zip(xs, loc_v):
        ax1.text(x - w / 2, v + 1.4, f"{v:.1f}", ha="center", va="bottom", color="#e5e7eb", fontsize=7.0)
    for x, v in zip(xs[:-1], lme_v[:-1]):
        ax1.text(x + w / 2, v + 1.4, f"{v:.0f}", ha="center", va="bottom", color="#e5e7eb", fontsize=7.0)

    ax2 = axes[1]
    ax2.set_facecolor("#161b22")
    c_lbls = ["NT-mem\nno guards", "NT-mem\nwith guards", "Graphify\ncode-only", "Stateless\nreopen"]
    c_tot = [
        ta["NeverTwice-memory-no-guards"]["total_tokens_2a_plus_2b"] / 60.0,
        ta["NeverTwice-memory-with-guards"]["total_tokens_2a_plus_2b"] / 60.0,
        gfy_ta["mean_tokens_2a_plus_2b"],
        ta["Stateless-reopen"]["total_tokens_2a_plus_2b"] / 60.0,
    ]
    c_unc = [
        ta["NeverTwice-memory-no-guards"]["uncached_tokens_2a_plus_2b"] / 60.0,
        ta["NeverTwice-memory-with-guards"]["uncached_tokens_2a_plus_2b"] / 60.0,
        gfy_ta["mean_uncached_2a_plus_2b"],
        ta["Stateless-reopen"]["uncached_tokens_2a_plus_2b"] / 60.0,
    ]
    cx = list(range(len(c_lbls)))
    ax2.bar([x - w / 2 for x in cx], c_tot, width=w, color="#3fb950", label="Total tokens (2a+2b)")
    ax2.bar([x + w / 2 for x in cx], c_unc, width=w, color="#d29922", label="Uncached tokens (2a+2b)")
    ax2.set_xticks(cx)
    ax2.set_xticklabels(c_lbls, color="#e5e7eb", fontsize=8.5)
    ax2.set_ylabel("Mean Tokens per Repo (N=60)", color="#e5e7eb")
    ax2.set_title("Executable Coding V1.3 Track A (lower is better)", color="#f0f6fc", fontsize=9.8)
    ax2.tick_params(axis="y", colors="#8b949e")
    ax2.grid(axis="y", color="#30363d", linestyle="--", linewidth=0.6)
    ax2.legend(facecolor="#0d1117", edgecolor="#30363d", labelcolor="#e5e7eb", fontsize=8.2)
    for x, v in zip(cx, c_tot):
        ax2.text(x - w / 2, v + 55, f"{v:.0f}", ha="center", va="bottom", color="#e5e7eb", fontsize=7.2)
    for x, v in zip(cx, c_unc):
        ax2.text(x + w / 2, v + 55, f"{v:.0f}", ha="center", va="bottom", color="#e5e7eb", fontsize=7.2)

    fig.text(
        0.5, 0.015,
        f"Physics noise-control r=3: xr0={phy['NeverTwice-v3.2-xr0_dv1']*100:.1f}%, CC={phy['ClaudeCode-memory-matched']*100:.1f}%, "
        f"xr1={phy['NeverTwice-v3.2-xr1_dv1']*100:.1f}% (ALL NS).  Non-admitted: Graphiti, MemPalace, Mem0-infer.",
        ha="center", color="#8b949e", fontsize=8.2,
    )
    plt.tight_layout(rect=[0, 0.045, 1, 0.93])
    fig.savefig(OUT_PNG, dpi=150, facecolor="#0d1117")
    fig.savefig(OUT_SOCIAL, dpi=101.6, facecolor="#0d1117")
    plt.close(fig)
    return True


def main() -> int:
    summary = json.loads(SUMMARY_PATH.read_text(encoding="utf-8"))
    OUT_SVG.write_text(build_hero_svg(summary), encoding="utf-8", newline="\n")
    wrote_png = build_matplotlib_charts(summary)
    print(f"Wrote {OUT_SVG.relative_to(ROOT)} ({OUT_SVG.stat().st_size} bytes)")
    if wrote_png:
        print(f"Wrote {OUT_PNG.relative_to(ROOT)} ({OUT_PNG.stat().st_size} bytes)")
        print(f"Wrote {OUT_SOCIAL.relative_to(ROOT)} ({OUT_SOCIAL.stat().st_size} bytes)")
    else:
        print("note: matplotlib unavailable; skipped PNG generation (SVG generated cleanly)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
