"""Render preserved paired contrasts without recalculating or selecting statistics."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
from pathlib import Path

import matplotlib

matplotlib.use('Agg')
import matplotlib.pyplot as plt

CORPORA = ('lme', 'locomo', 'arena')
RIVALS = ('mem0', 'langmem', 'graphify', 'claude')
NAMES = {'mem0': 'Mem0', 'langmem': 'LangMem', 'graphify': 'Graphifyy', 'claude': 'Claude Code memory'}
TITLES = {'lme': 'LongMemEval-S', 'locomo': 'LoCoMo', 'arena': 'MemoryArena Physics'}
UNITS = {'lme': 'histories', 'locomo': 'dialogues', 'arena': 'chains'}
METRICS = {'lme': 'Strict judge accuracy', 'locomo': 'Official mean: F1 (1–4) + abstention (5)',
           'arena': 'Official mean progress per complete chain'}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--allow-partial', action='store_true', help='Preview only; visibly label incomplete data')
    args = parser.parse_args()
    raw = args.analysis.read_bytes()
    data = json.loads(raw)
    contrasts = {(r['corpus'], r['competitor']): r for r in data['contrasts']}
    if len(contrasts) != 12 or set(contrasts) != {(c, a) for c in CORPORA for a in RIVALS}:
        raise ValueError('All twelve original contrasts are required')
    complete = all(r['full_planned_coverage'] for r in contrasts.values())
    if not complete and not args.allow_partial:
        raise ValueError('Full collection required; use --allow-partial for a labelled preview')
    values = []
    for row in contrasts.values():
        lo, hi = row['ci_simultaneous']
        mean = row['difference']
        if not all(math.isfinite(x) for x in (lo, hi, mean)) or lo > hi:
            raise ValueError('Invalid preserved estimate/interval')
        if row['resamples'] != 20000 or row['simultaneous_family_size'] != 12:
            raise ValueError('Unexpected original interval contract')
        values.extend((100 * lo, 100 * hi, 100 * mean))
    bound = max(10, 10 * math.ceil(max(abs(x) for x in values) / 10))
    limits = (-bound - 5, bound + 5)
    args.output_dir.mkdir(parents=True, exist_ok=False)
    cream, ink, muted, orange = '#FAF8F2', '#242521', '#65665F', '#B54E20'
    style = {'font.family': 'DejaVu Sans', 'font.size': 13, 'text.color': ink,
             'axes.labelcolor': ink, 'xtick.color': muted, 'ytick.color': ink,
             'svg.fonttype': 'none', 'pdf.fonttype': 42, 'figure.facecolor': cream,
             'axes.facecolor': cream, 'savefig.facecolor': cream}
    with plt.rc_context(style):
        fig, axes = plt.subplots(3, 1, figsize=(12, 10.2), sharex=True)
        fig.subplots_adjust(left=.24, right=.70, top=.78, bottom=.17, hspace=.75)
        fig.text(.06, .948, 'NEVERTWICE / THE EVIDENCE', fontsize=11, fontfamily='DejaVu Sans Mono', color=muted)
        fig.text(.06, .895, 'How do the scores compare?', fontsize=25, fontfamily='DejaVu Serif')
        subtitle = 'Never Twice minus each rival. Different benchmarks stay separate.'
        fig.text(.06, .856, subtitle, fontsize=12, color=muted)
        stamp = 'COMPLETE MATRIX / ' + data['status'] if complete else 'PARTIAL SNAPSHOT / PREVIEW'
        fig.text(.94, .948, stamp, ha='right', fontsize=10, color=orange, fontfamily='DejaVu Sans Mono')
        for panel, (ax, corpus) in enumerate(zip(axes, CORPORA)):
            own = data['corpora'][corpus]['nevertwice']
            coverage = f"{own['complete_units']}/{own['planned_units']} {UNITS[corpus]}"
            ax.set_title(f'{chr(65 + panel)}   {TITLES[corpus]}', loc='left', fontsize=16, pad=27)
            ax.text(0, 1.13, METRICS[corpus], transform=ax.transAxes, fontsize=11, color=muted)
            ax.text(1, 1.13, coverage, ha='right', transform=ax.transAxes, fontsize=11, color=muted)
            ax.axvline(0, color=muted, lw=1, linestyle=(0, (3, 3)), zorder=0)
            for index, rival in enumerate(RIVALS):
                row = contrasts[(corpus, rival)]
                lo, hi = (100 * x for x in row['ci_simultaneous'])
                mean = 100 * row['difference']
                y = 3 - index
                ax.hlines(y, lo, hi, color=ink, lw=1.6)
                ax.vlines([lo, hi], y - .10, y + .10, color=ink, lw=1.2)
                ax.plot(mean, y, marker='o', color=orange, markersize=6, linestyle='none', zorder=3)
                label = f"{mean:+.1f}  [{lo:+.1f}, {hi:+.1f}] n={row['clusters']}"
                ax.text(1.04, y, label, transform=ax.get_yaxis_transform(), va='center',
                        fontfamily='DejaVu Sans Mono', fontsize=12, color=ink)
            ax.set_yticks(range(4), [NAMES[a] for a in reversed(RIVALS)])
            ax.tick_params(axis='y', length=0, pad=12)
            ax.tick_params(axis='x', labelbottom=True, length=3)
            ax.set_ylim(-.5, 3.5)
            ax.set_xlim(*limits)
            for spine in ax.spines.values():
                spine.set_visible(False)
            ax.set_axisbelow(True)
            ax.grid(axis='x', color='#DDDCD4', lw=.6)
        axes[-1].set_xlabel('Score difference (percentage points)\n← higher rival score                         higher Never Twice score →', labelpad=10)
        fig.text(.06, .065, 'Points: observed differences; n: paired units. Lines: nominal simultaneous 95% cluster-bootstrap intervals.', fontsize=11)
        fig.text(.06, .043, '20,000 resamples · 12 contrasts / Bonferroni · one pass · Q10 policy amended after observation.', fontsize=11, color=muted)
        fig.text(.06, .021, 'Shared Flash; bge-m3 for vectors. Model-repeat uncertainty not measured. Source values supplied.', fontsize=11, color=muted)
        for suffix in ('svg', 'png', 'pdf'):
            fig.savefig(args.output_dir / ('paired-contrasts.' + suffix), dpi=300)
        fig.savefig(args.output_dir / 'paired-contrasts.web.png', dpi=880/12)
        plt.close(fig)
    source = dict(analysis_sha256=hashlib.sha256(raw).hexdigest(),
                  presentation_only=True,scoring_or_inference_recomputed=False,
                  transform='Preserved differences and interval bounds multiplied by100 to show percentage points; no filtering',
                  common_axis_limits_pp=list(limits),complete_planned_matrix=complete,
                  contrast_count=12,contrasts=data['contrasts'],corpora=data['corpora'],
                  status=data['status'],global_superiority_supported=data['global_superiority_supported'],
                  matplotlib_version=matplotlib.__version__,python_version=platform.python_version(),
                  plot_script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (args.output_dir / 'source-data.json').write_text(json.dumps(source, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(dict(output=str(args.output_dir),complete=complete,contrasts=12,new_model_calls=0)))


if __name__ == '__main__':
    main()
