#!/usr/bin/env python3
"""The published diagrams, generated rather than drawn.

A hand-drawn diagram is a claim nobody can re-check. This one is emitted from the description
below, so the file in `docs/` and the description here cannot disagree, and CI fails if they
drift - the same rule the published tables live under.

What it has to show, and what the previous ASCII sketch did not:

* **two lanes.** Write-time and read-time are different pipelines with different costs, and
  drawing them as one chain is what makes people assume memory taxes every turn.
* **where the tokens go.** An idle guard adds no agent context. Model work and recall have
  their own costs, stated separately rather than hidden behind a zero-token badge.
* **what stays local.** Every stage that never leaves the machine carries the same mark, so
  "local-first" is checkable against the picture instead of asserted beside it.
* **the intervention point.** One stage, marked once, where memory stops being a document and
  starts changing what the agent does.

Accessibility is part of the artifact, not a review step: `<title>` and `<desc>` carry the
whole diagram in words, every status is shape **and** label rather than colour alone, and the
editorial palette uses dark text on light surfaces and a labelled orange intervention.

Three of them: the architecture, the four-frame sequence the project is named after, and the v3
scoreboard that preserves the scope and limitations of the historical pilot.

    python tools/make_diagrams.py            # check all three match, exit 1 if any is stale
    python tools/make_diagrams.py --write    # regenerate them
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARCH = ROOT / "docs" / "architecture.svg"
SEQ = ROOT / "docs" / "never-twice.svg"
SCOREBOARD = ROOT / "docs" / "v3-scoreboard.svg"

# Editorial palette shared with the cover and historical scoreboard. Meaning is
# carried by the labels and shapes; one dark orange marks an intervention.
BLUE = "#202421"
ORANGE = "#AD4022"
GREEN = "#202421"
PURPLE = "#AD4022"
INK = "#202421"
MUTED = "#555B56"
RULE = "#7B8178"
PAPER = "#FFFFFF"
LANE_BG = "#F3F1E8"

W, H = 960, 620
FONT = ("ui-sans-serif, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif")

# (x, label, sub, accent, marks). Only storage/file capture is unconditionally local;
# model backends are described explicitly below instead of carrying a privacy badge.
WRITE = [
    (36, "your session", "any coding agent", MUTED, ()),
    (264, "capture", "hook · MCP · watch · ingest", BLUE, ("local",)),
    (492, "distil", "notes + role-tagged chunks", BLUE, ()),
    (720, "store", "notes + Episodes/ · Git", GREEN, ("local",)),
]
READ = [
    (36, "store", "your canonical evidence", GREEN, ("local",)),
    (264, "retrieve", "semantic + lexical search", BLUE, ()),
    (492, "decide", "rank · budget · abstain", BLUE, ()),
    (720, "act", "inject context or warn", PURPLE, ()),
]

NODE_W, NODE_H = 204, 86

DESC = (
    "Two lanes connect project experience to a later action. Write time: capture a session "
    "from hooks, MCP, watch or ingestion; extract typed notes and create redacted dated, "
    "role-tagged episodes; persist them as canonical Markdown under Git. Extraction uses "
    "the configured cloud or local model. Embedding and SQLite indexes are derived. Read "
    "time: retrieve relevant evidence with semantic and lexical search, rank it against a "
    "context budget, abstain on weak matches or surface selected evidence to the agent. "
    "The act stage is the intervention point. Separately, an idle regex guard adds zero "
    "agent-context tokens; on a match it warns before the edit. Embeddings run locally by "
    "default, with an optional cloud backend. Model work and recall have their own costs."
)


def esc(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def node(x: int, y: int, label: str, sub: str, accent: str, marks: tuple) -> list:
    out = [
        f'<rect x="{x}" y="{y}" width="{NODE_W}" height="{NODE_H}" rx="10" '
        f'fill="{PAPER}" stroke="{accent}" stroke-width="2"/>',
        f'<rect x="{x}" y="{y}" width="6" height="{NODE_H}" rx="3" fill="{accent}"/>',
        f'<text x="{x + 20}" y="{y + 32}" font-size="17" font-weight="600" '
        f'fill="{INK}">{esc(label)}</text>',
        f'<text x="{x + 20}" y="{y + 54}" font-size="12" fill="{MUTED}">{esc(sub)}</text>',
    ]
    tag_x = x + 20
    for mark in marks:
        text, fill = (("0 tokens", INK) if mark == "0" else ("local", INK))
        width = 62 if mark == "0" else 44
        out.append(
            f'<rect x="{tag_x}" y="{y + 63}" width="{width}" height="16" rx="8" '
            f'fill="{PAPER}" stroke="{RULE}" stroke-width="1"/>')
        if mark == "0":
            out.append(f'<circle cx="{tag_x + 9}" cy="{y + 71}" r="3.5" fill="none" '
                       f'stroke="{INK}" stroke-width="1.4"/>')
        else:
            out.append(f'<rect x="{tag_x + 6}" y="{y + 67.5}" width="7" height="7" rx="1.5" '
                       f'fill="none" stroke="{INK}" stroke-width="1.4"/>')
        out.append(f'<text x="{tag_x + 18}" y="{y + 75}" font-size="10" '
                   f'fill="{fill}">{text}</text>')
        tag_x += width + 8
    return out


def arrow(x: int, y: int) -> str:
    return (f'<path d="M {x} {y} L {x + 20} {y}" stroke="{RULE}" stroke-width="2" '
            f'marker-end="url(#tip)" fill="none"/>')


def lane(y: int, title: str, note: str, nodes: list) -> list:
    out = [f'<rect x="16" y="{y - 46}" width="{W - 32}" height="{NODE_H + 74}" rx="14" '
           f'fill="{LANE_BG}"/>',
           f'<text x="36" y="{y - 22}" font-size="13" font-weight="700" letter-spacing="1.2" '
           f'fill="{INK}">{esc(title)}</text>',
           f'<text x="160" y="{y - 22}" font-size="12" '
           f'fill="{MUTED}">{esc(note)}</text>']
    for x, label, sub, accent, marks in nodes:
        out += node(x, y, label, sub, accent, marks)
        if x != nodes[-1][0]:
            out.append(arrow(x + NODE_W + 2, y + NODE_H // 2))
    return out


def build() -> str:
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" '
        f'height="{H}" role="img" aria-labelledby="ttl dsc" font-family="{FONT}">',
        '<title id="ttl">Nevertwice architecture: durable evidence, budgeted recall, and '
        'the point where project experience changes an action</title>',
        f'<desc id="dsc">{esc(DESC)}</desc>',
        '<defs><marker id="tip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        f'markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="{RULE}"/>'
        '</marker></defs>',
        f'<rect width="{W}" height="{H}" fill="{PAPER}"/>',
        f'<text x="36" y="42" font-size="22" font-weight="700" fill="{INK}">'
        'Experience changes the next action.</text>',
        f'<text x="36" y="64" font-size="13" fill="{MUTED}">Keep the evidence. Retrieve within a budget. '
        'Warn where a past mistake can repeat.</text>',
    ]
    parts += lane(148, "WRITE TIME", "  when a finished session is captured", WRITE)
    parts += lane(370, "READ TIME", "  at session start, on a prompt, or on request", READ)

    # Storage ownership and model costs are separate from agent-context cost.
    ix = READ[-1][0] + NODE_W // 2
    parts += [
        f'<text x="36" y="286" font-size="12" fill="{MUTED}">'
        'Model work: extraction uses the configured cloud/local backend; embeddings are local by default.</text>',
        f'<path d="M {ix} {370 + NODE_H + 6} L {ix} 496" stroke="{PURPLE}" '
        f'stroke-width="2" stroke-dasharray="4 3" fill="none"/>',
        f'<rect x="16" y="496" width="{W - 32}" height="54" rx="8" fill="{LANE_BG}"/>',
        f'<rect x="16" y="496" width="6" height="54" rx="3" fill="{PURPLE}"/>',
        f'<text x="36" y="519" font-size="13" font-weight="700" letter-spacing="1" '
        f'fill="{INK}">THE INTERVENTION POINT</text>',
        f'<text x="36" y="538" font-size="12" fill="{MUTED}">'
        'Separate guard path: a regex checks the proposed edit against past lessons; a match surfaces a warning.</text>',
        f'<text x="36" y="570" font-size="12" fill="{MUTED}">'
        'Idle guard: 0 tokens of added agent context. Recall, extraction and embeddings have separate costs.</text>',
        f'<text x="36" y="586" font-size="12" fill="{MUTED}">'
        'Markdown + Git owns the evidence; JSON/vector and SQLite indexes can be rebuilt.</text>',
        f'<text x="36" y="606" font-size="11" fill="{MUTED}">'
        'Generated by tools/make_diagrams.py · source: nevertwice/_engine_cards.py and _engine_recall.py.</text>',
        '</svg>',
    ]
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------- the sequence

# The four beats the project is named after, and the four `examples/guard_demo.py --check`
# prints. Keeping them the same four is the point: the picture is the demo, so a reader who
# runs the command sees what the diagram promised rather than a marketing version of it.
FRAMES = [
    ("1", "session A", "the mistake is recorded",
     "mistake-sql-built-by-fstring", ORANGE,
     "one Markdown note, under Git"),
    ("2", "session A", "a guard is distilled",
     r"execute\s*\(\s*f[\"']", BLUE,
     "into a ledger, not your context"),
    ("3", "session B", "the repeat is flagged",
     "past mistake: never build SQL by f-string", PURPLE,
     "idle guard added no context"),
    ("4", "session B", "the correction runs clean",
     "execute(\"... WHERE name = ?\", (name,))", GREEN,
     "no guard fires for this edit"),
]

FW, FH = 960, 330
FRAME_W, FRAME_H = 204, 176

SEQ_DESC = (
    "Four frames. One: in session A the mistake is recorded as one Markdown note under git, "
    "named mistake-sql-built-by-fstring. Two: still in session A, a guard is distilled from it "
    "into a ledger rather than into your context. Three: in a later session B the repeat is "
    "flagged - the guard fires with a one-line warning, and the guard added no context until "
    "that line. Four: the corrected action, using a query parameter, runs clean; no guard "
    "fires, so this is a warning and not a blanket block. These are the same four beats that "
    "examples/guard_demo.py --check prints."
)


def frame(x: int, index: str, day: str, title: str, body: str, accent: str,
          note: str) -> list:
    y = 92
    out = [
        f'<rect x="{x}" y="{y}" width="{FRAME_W}" height="{FRAME_H}" rx="10" fill="{PAPER}" '
        f'stroke="{accent}" stroke-width="2"/>',
        f'<circle cx="{x + 24}" cy="{y + 26}" r="13" fill="{accent}"/>',
        f'<text x="{x + 24}" y="{y + 31}" font-size="13" font-weight="700" '
        f'text-anchor="middle" fill="{PAPER}">{index}</text>',
        f'<text x="{x + 46}" y="{y + 24}" font-size="11" font-weight="700" '
        f'letter-spacing="0.8" fill="{MUTED}">{esc(day.upper())}</text>',
        f'<text x="{x + 46}" y="{y + 39}" font-size="13" font-weight="600" '
        f'fill="{INK}">{esc(title)}</text>',
        f'<rect x="{x + 16}" y="{y + 56}" width="{FRAME_W - 32}" height="60" rx="6" '
        f'fill="{LANE_BG}"/>',
    ]
    # The payload, wrapped by hand: an SVG has no text flow, and a generated diagram must not
    # depend on a renderer's guess about where a line breaks.
    words, line, lines = esc(body).split(" "), "", []
    for word in words:
        if len(line) + len(word) + 1 > 24:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}".strip()
    lines.append(line)
    for i, chunk in enumerate(lines[:3]):
        out.append(f'<text x="{x + 26}" y="{y + 76 + i * 16}" font-size="11" '
                   f'font-family="ui-monospace, SFMono-Regular, Consolas, monospace" '
                   f'fill="{INK}">{chunk}</text>')
    out.append(f'<text x="{x + 16}" y="{y + 140}" font-size="11" '
               f'fill="{MUTED}">{esc(note)}</text>')
    return out


def build_sequence() -> str:
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {FW} {FH}" width="{FW}" '
        f'height="{FH}" role="img" aria-labelledby="sttl sdsc" font-family="{FONT}">',
        '<title id="sttl">Never twice: the same mistake, recorded on Monday and flagged on '
        'Thursday, in four frames</title>',
        f'<desc id="sdsc">{esc(SEQ_DESC)}</desc>',
        '<defs><marker id="stip" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
        f'markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" fill="{RULE}"/>'
        '</marker></defs>',
        f'<rect width="{FW}" height="{FH}" fill="{PAPER}"/>',
        f'<text x="36" y="42" font-size="22" font-weight="700" fill="{INK}">Never twice</text>',
        f'<text x="36" y="64" font-size="13" fill="{MUTED}">The four beats '
        '<tspan font-family="ui-monospace, SFMono-Regular, Consolas, monospace" font-size="12">'
        'python examples/guard_demo.py --check</tspan> prints, with no model and no key.</text>',
    ]
    for i, (index, day, title, body, accent, note) in enumerate(FRAMES):
        x = 36 + i * (FRAME_W + 20)
        parts += frame(x, index, day, title, body, accent, note)
        if i < len(FRAMES) - 1:
            parts.append(f'<path d="M {x + FRAME_W + 2} 180 L {x + FRAME_W + 16} 180" '
                         f'stroke="{RULE}" stroke-width="2" marker-end="url(#stip)" '
                         f'fill="none"/>')
    parts += [
        f'<text x="36" y="304" font-size="11" fill="{MUTED}">'
        'Generated by tools/make_diagrams.py - edit the frames there, not this file.</text>',
        '</svg>',
    ]
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------- the scoreboard

PILOT_REPORT = ROOT / "research" / "v3" / "REPORT-V3-STAGE-D-RU.md"


def pilot_rows() -> list[dict]:
    """Read the historical comparison table; never silently invent a missing cell."""
    import re

    report = PILOT_REPORT.read_text(encoding="utf-8")
    table = report.split("### Прогноз и фактический результат внедрения A6", 1)[1]
    table = table.split("## 7.", 1)[0]
    lines = [line for line in table.splitlines() if line.startswith("|")]

    def cells(needle: str) -> list[str]:
        matches = [line for line in lines if needle in re.sub(r"[`*]", "", line)]
        if len(matches) != 1:
            raise ValueError(f"pilot report: expected one row for {needle!r}")
        return [re.sub(r"[`*]", "", c).strip() for c in matches[0].split("|")[1:-1]]

    def percentage(cell: str, variant: int = 0) -> float:
        values = re.findall(r"(\d+(?:\.\d+)?)%", cell)
        value = float(values[variant]) if len(values) > variant else None
        if value is None or not 0 <= value <= 100:
            raise ValueError(f"pilot report: invalid percentage {cell!r}")
        return value

    def integer(cell: str) -> int:
        return int(re.sub(r"[^\d]", "", cell.split("(", 1)[0]))

    s1 = [cells(f"S1 Point {point}") for point in ("B", "K", "V")]
    s4, f1 = cells("S4 LoCoMo (Total"), cells("Токенный F1")
    tokens, calls = cells("Токены промпта записи"), cells("Вызовы LLM")
    specs = [("Nevertwice", "v3 / allmode A6.7", 3, 0),
             ("Mem0", "mem0ai 2.2.0", 4, 0),
             ("LangMem", "0.0.30", 5, 0),
             ("Graphify", "0.9.93 / graph-expand", 6, 1),
             ("Claude Code", "memory / 2.1.304", 7, 0)]
    rows = []
    for name, version, col, variant in specs:
        points = [None if "n/a" in row[col] else round(percentage(row[col], variant) * 5 / 100)
                  for row in s1]
        rows.append(dict(name=name, version=version, s1=points,
                         s4=round(percentage(s4[col], variant) * 25 / 100),
                         f1=percentage(f1[col], variant), tokens=integer(tokens[col]),
                         calls=integer(calls[col])))
    return rows


def build_scoreboard() -> str:
    """A readable historical pilot, with quality, cost and limitations kept explicit."""
    import hashlib

    rows = pilot_rows()
    digest = hashlib.sha256(PILOT_REPORT.read_bytes()).hexdigest()[:12]
    ink, muted, accent = "#20221F", "#555B55", "#A44225"
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 860" width="1200" '
        f'height="860" role="img" aria-labelledby="vttl vdsc" font-family="{FONT}">',
        '<title id="vttl">Nevertwice: historical memory-system pilot, before the evidence-integrity fix</title>',
        '<desc id="vdsc">Reported results from the development pilot: five LongMemEval questions '
        'at three retrieval settings and twenty-five LoCoMo questions from one conversation. '
        'The same cases were used during development. Counts, token F1 and writer prompt tokens '
        'are separate metrics. These results predate the evidence-integrity fix and have not '
        'been remeasured. They do not establish general superiority over competing systems.</desc>',
        '<rect width="1200" height="860" fill="#F5F2EA"/>',
        f'<path d="M48 52h40" stroke="{accent}" stroke-width="5"/>',
    ]

    def text(x, y, value, size=20, colour=ink, weight=400, anchor="start"):
        parts.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{colour}" '
                     f'font-weight="{weight}" text-anchor="{anchor}">{esc(str(value))}</text>')

    text(104, 59, "NEVERTWICE / RECORDED PILOT", 18, accent, 700)
    text(48, 114, "Small sample. Open methods.", 42, ink, 700)
    text(48, 153, "Historical results before the evidence-integrity fix. Remeasurement pending.", 20, muted)
    parts.append('<path d="M48 184H1152" stroke="#C8C9C1"/>')
    text(48, 220, "SYSTEM", 16, muted, 700)
    text(490, 220, "S1 / B · K · V", 16, muted, 700, "middle")
    text(740, 220, "S4 / J1", 16, muted, 700, "middle")
    text(884, 220, "S4 / F1", 16, muted, 700, "middle")
    text(1152, 220, "S4 / WRITER TOKENS", 16, muted, 700, "end")
    text(490, 245, "correct out of 5", 16, muted, anchor="middle")
    text(740, 245, "out of 25", 16, muted, anchor="middle")
    text(884, 245, "answerable only", 16, muted, anchor="middle")
    text(1152, 245, "prompt tokens only", 16, muted, anchor="end")
    for i, row in enumerate(rows):
        top = 266 + i * 72
        if i == 0:
            parts.append(f'<rect x="32" y="{top - 7}" width="1136" height="70" rx="6" fill="#E9E6DC"/>')
        text(48, top + 21, row["name"], 24, ink, 700 if i == 0 else 500)
        text(48, top + 46, row["version"], 16, muted)
        text(490, top + 28, " / ".join("—" if v is None else str(v) for v in row["s1"]),
             26, ink, anchor="middle")
        text(740, top + 28, f'{row["s4"]}/25', 26, ink, anchor="middle")
        text(884, top + 28, f'{row["f1"]:.1f}%', 23, ink, anchor="middle")
        text(1152, top + 28, f'{row["tokens"]:,}', 26, ink, anchor="end")
        parts.append(f'<path d="M48 {top + 64}H1152" stroke="#D6D7CF"/>')
    text(48, 660, "READ THE SCOPE BEFORE THE SCORE", 17, accent, 700)
    text(48, 693, "S1: 5 questions, reused at B / K / V. S4: 25 questions from one conversation.", 20)
    text(48, 724, "Same cases used during development; one shared deepseek-flash reader / judge.", 20)
    text(48, 755, "J1 is judge correctness. F1 is token overlap. Neither measures real coding mistakes prevented.", 20)
    text(48, 793, "Source: research/v3/REPORT-V3-STAGE-D-RU.md", 16, muted)
    text(48, 821, f"Reproduce: python tools/make_diagrams.py --write / report SHA-256 {digest}", 16, muted)
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


DIAGRAMS = ((ARCH, build, "the architecture diagram"),
            (SEQ, build_sequence, "the four-frame sequence"),
            (SCOREBOARD, build_scoreboard, "the v3 head-to-head scoreboard"))


def main(argv: list) -> int:
    stale = []
    for path, builder, label in DIAGRAMS:
        svg = builder()
        if "--write" in argv:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(svg, encoding="utf-8", newline="")
            print(f"wrote {path.relative_to(ROOT).as_posix()} ({len(svg)} bytes)")
            continue
        rel = path.relative_to(ROOT).as_posix()
        if not path.is_file():
            print(f"  ERROR: {rel} does not exist; run with --write")
            stale.append(rel)
        elif path.read_text(encoding="utf-8") != svg:
            print(f"  STALE: {rel} does not match {label} described in "
                  f"{Path(__file__).name}; run with --write")
            stale.append(rel)
    if "--write" in argv:
        return 0
    if stale:
        return 1
    print(f"{len(DIAGRAMS)} diagrams match their descriptions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
