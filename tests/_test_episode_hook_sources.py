"""R5: automatic formatters serve canonical episode evidence, never stale cache text."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    print(("  ok   " if condition else "  FAIL ") + label)
    passed += bool(condition)
    failed += not condition


vault = make_sandbox(m, offline=True)
stem = "episode-2026-10-01-source-0"
body = "[Date: 2026-10-01 | Speaker: user] The fixture marker is amber-cypress-431."
rec = (stem, "pattern", "audit", "Source fixture", body, "", 0.9)
saved = episodic_store.persist(vault, "source-session", "audit", [rec], {})
entry = episodic_store.load(vault)[stem]
hit = dict(m._hit(stem, entry), project="audit")
source = vault / saved[0][7]["episode_source"]

with patch.object(m, "embed_text", side_effect=AssertionError("formatter called embedding")), \
        patch.object(m, "generate_json", side_effect=AssertionError("formatter called extraction")), \
        patch.object(m, "load_embed_cache", side_effect=AssertionError("formatter reread the cache")), \
        patch.object(episodic_store, "load", side_effect=AssertionError("formatter loaded every episode body")):
    for formatter in (m._fact_line, m._cross_line):
        check(f"{formatter.__name__}: episode text is delivered", "amber-cypress-431" in formatter(hit))
    source.write_bytes(source.read_bytes().replace(b"amber-cypress-431", b"violet-cypress-952"))
    for formatter in (m._fact_line, m._cross_line):
        line = formatter(hit)
        check(f"{formatter.__name__}: Markdown edit is immediately authoritative",
              "violet-cypress-952" in line and "amber-cypress-431" not in line)
    source.write_bytes(source.read_bytes().replace(b"Source fixture", b"Reviewed fixture"))
    check("canonical title edit is visible", "Reviewed fixture" in m._fact_line(hit))
    renamed = source.with_name("readable-fixture.md")
    source.rename(renamed)
    check("renamed source remains readable", "violet-cypress-952" in m._fact_line(hit))
    duplicate = renamed.with_name("duplicate-fixture.md")
    duplicate.write_bytes(renamed.read_bytes())
    check("duplicate canonical identities abstain", m._fact_line(hit) == "")
    duplicate.unlink()
    renamed.write_bytes(renamed.read_bytes().replace(b'"project": "audit"', b'"project": "different"'))
    check("changed ownership scope abstains", m._fact_line(hit) == "")
    renamed.write_bytes(renamed.read_bytes().replace(b'"project": "different"', b'"project": "audit"'))
    renamed.write_bytes(renamed.read_bytes().replace(b"violet-cypress-952", ("sk-" + "b" * 40).encode()))
    check("manual source edits cannot inject an unredacted fixture secret", "sk-" + "b" * 40 not in m._fact_line(hit))
    renamed.write_bytes(b"not valid canonical frontmatter")
    check("malformed canonical source abstains", m._fact_line(hit) == "")
    renamed.unlink()
    for formatter in (m._fact_line, m._cross_line):
        check(f"{formatter.__name__}: deleted source does not leave a phantom heading", formatter(hit) == "")

# Real SQLite candidate conversion drops extra JSON provenance fields; lookup must
# still locate the canonical evidence using the stable identity.
saved = episodic_store.persist(vault, "source-session", "audit", [rec], {})
entry = episodic_store.load(vault)[stem]
m.save_embed_cache({stem: entry})
idx = m._sibling("index_sqlite")
idx.build()
rows = idx.iter_candidates("audit")
check("fixture reaches the actual SQLite candidate path", any(s == stem for s, _ in rows))
for candidate_stem, candidate in rows:
    if candidate_stem == stem:
        sql_hit = m._hit(candidate_stem, candidate)
        check("SQLite hit delivers the same source evidence", "amber-cypress-431" in m._fact_line(sql_hit))

# Existing typed notes keep their formatting and direct Markdown freshness.
typed = m.write_typed_note("Patterns", {"title": "Typed fixture", "description": "Typed marker cedar-147."},
                           "audit", "2026-10-01", [], "pattern")
typed_hit = {"stem": typed, "ntype": "pattern", "title": "Typed fixture", "recurrence": 1}
expected = "- **Typed fixture** - " + m._note_snippet(typed, "pattern") + m._age_marker(typed, 1)
check("typed-note output is unchanged", m._fact_line(typed_hit) == expected)
fp = vault / "Patterns" / f"{typed}.md"
fp.write_bytes(fp.read_bytes().replace(b"cedar-147", b"cedar-258"))
check("typed-note Markdown freshness remains intact", "cedar-258" in m._fact_line(typed_hit))
print(f"\nR5 canonical sources: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
