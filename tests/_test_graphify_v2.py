"""TDD tests for upgraded nevertwice/graphify.py (AST + symbol + call + test graph,
TS/JS/Go/Rust extraction, SHA-256 incremental cache, deterministic query(hops, max_chars)).
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402

from nevertwice import graphify  # noqa: E402


class GraphifyV2Tests(unittest.TestCase):
    def _make_python_repo(self, root: Path) -> None:
        (root / "src").mkdir(parents=True, exist_ok=True)
        (root / "tests").mkdir(parents=True, exist_ok=True)
        (root / "src" / "__init__.py").write_text("", encoding="utf-8")
        (root / "src" / "config.py").write_text(
            "DEFAULT_TZ = 'UTC'\n\n"
            "def get_tz(name: str = 'UTC') -> str:\n"
            "    return name or DEFAULT_TZ\n",
            encoding="utf-8",
        )
        (root / "src" / "clock.py").write_text(
            "from datetime import datetime\n"
            "from src.config import get_tz\n\n"
            "class Clock:\n"
            "    def now_label(self, zone: str = '') -> str:\n"
            "        resolved = get_tz(zone)\n"
            "        return f'{resolved}:{datetime.utcnow().isoformat()}'\n\n"
            "def parse_deadline(raw: str, tz: str = 'UTC') -> str:\n"
            "    clk = Clock()\n"
            "    return f'{raw}|{clk.now_label(tz)}'\n",
            encoding="utf-8",
        )
        (root / "src" / "scheduler.py").write_text(
            "from src.clock import parse_deadline\n\n"
            "def schedule_job(due: str) -> str:\n"
            "    return parse_deadline(due)\n",
            encoding="utf-8",
        )
        (root / "tests" / "__init__.py").write_text("", encoding="utf-8")
        (root / "tests" / "test_clock.py").write_text(
            "from src.clock import parse_deadline\n\n"
            "def test_parse_deadline_formats():\n"
            "    assert '|' in parse_deadline('2026-01-01')\n",
            encoding="utf-8",
        )

    # ── 1. Python AST signatures, line numbers, imports, calls, callers, tests ──

    def test_python_ast_signatures_calls_callers_and_tests(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            g = graphify.build(root)

            by_path = {f["path"]: f for f in g["files"]}
            self.assertIn("src/clock.py", by_path)
            clock = by_path["src/clock.py"]

            # Backward-compatible fields preserved
            self.assertIn("path", clock)
            self.assertIn("imports", clock)
            self.assertIn("exports", clock)
            self.assertIn("summary", clock)
            self.assertIn("lines", clock)
            self.assertIn("Clock", clock["exports"])
            self.assertIn("parse_deadline", clock["exports"])
            self.assertIn("src.config", clock["imports"])

            # Rich AST fields
            self.assertIn("sha256", clock)
            self.assertEqual(len(clock["sha256"]), 64)
            syms = {s["name"]: s for s in clock["symbols"]}
            self.assertIn("parse_deadline", syms)
            self.assertIn("Clock", syms)
            self.assertIn("Clock.now_label", syms)

            pd_sym = syms["parse_deadline"]
            self.assertEqual(pd_sym["line"], 9)
            self.assertIn("raw: str", pd_sym["signature"])
            self.assertIn("-> str", pd_sym["signature"])
            self.assertTrue(any("now_label" in c or "Clock" in c for c in pd_sym["calls"]))

            nl_sym = syms["Clock.now_label"]
            self.assertEqual(nl_sym["line"], 5)
            self.assertIn("get_tz", nl_sym["calls"])

            # Reverse callers link scheduler.py -> clock.py:parse_deadline
            callers = clock.get("callers", [])
            self.assertTrue(
                any(c["file"] == "src/scheduler.py" and c["symbol"] == "schedule_job" for c in callers),
                f"Expected scheduler.schedule_job caller in {callers}",
            )

            # Linked tests include tests/test_clock.py and test_parse_deadline_formats
            tests = clock.get("tests", [])
            self.assertTrue(
                any(t["file"] == "tests/test_clock.py" and "test_parse_deadline_formats" in t["functions"] for t in tests),
                f"Expected test_clock.py linked in {tests}",
            )

            # config.py sees clock.py as reverse caller / importer
            cfg = by_path["src/config.py"]
            self.assertIn("src/clock.py", cfg.get("imported_by", []))

    # ── 2. Multi-language extraction: TS/JS, Go, Rust ───────────────────────────

    def test_ts_js_go_rust_extraction_and_test_linking(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "web").mkdir()
            (root / "svc").mkdir()
            (root / "crates").mkdir()

            (root / "web" / "math.ts").write_text(
                "import { clamp } from './util';\n"
                "export function normalizeScore(x: number): number {\n"
                "  return clamp(x, 0, 1);\n"
                "}\n"
                "export class Scorer {\n"
                "  score(v: number): number { return normalizeScore(v); }\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "web" / "util.js").write_text(
                "export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));\n",
                encoding="utf-8",
            )
            (root / "web" / "math.test.ts").write_text(
                "import { normalizeScore } from './math';\n"
                "test('clamps high', () => {\n"
                "  expect(normalizeScore(5)).toBe(1);\n"
                "});\n",
                encoding="utf-8",
            )

            (root / "svc" / "handler.go").write_text(
                "package svc\n"
                "import (\n"
                "    \"fmt\"\n"
                ")\n"
                "type Handler struct{}\n"
                "func (h *Handler) FormatID(id int) string {\n"
                "    return fmt.Sprintf(\"%d\", id)\n"
                "}\n"
                "func BuildKey(id int) string {\n"
                "    var h Handler\n"
                "    return h.FormatID(id)\n"
                "}\n",
                encoding="utf-8",
            )
            (root / "svc" / "handler_test.go").write_text(
                "package svc\n"
                "import \"testing\"\n"
                "func TestBuildKey(t *testing.T) {\n"
                "    _ = BuildKey(7)\n"
                "}\n",
                encoding="utf-8",
            )

            (root / "crates" / "ledger.rs").write_text(
                "use std::fmt;\n"
                "pub struct Ledger { total: i64 }\n"
                "pub fn add_entry(a: i64, b: i64) -> i64 {\n"
                "    checked_sum(a, b)\n"
                "}\n"
                "fn checked_sum(a: i64, b: i64) -> i64 { a + b }\n"
                "#[test]\n"
                "fn test_add_entry() {\n"
                "    assert_eq!(add_entry(1, 2), 3);\n"
                "}\n",
                encoding="utf-8",
            )

            g = graphify.build(root)
            by_path = {f["path"]: f for f in g["files"]}

            # TS/JS
            ts_node = by_path["web/math.ts"]
            ts_syms = {s["name"]: s for s in ts_node["symbols"]}
            self.assertIn("normalizeScore", ts_syms)
            self.assertIn("Scorer", ts_syms)
            self.assertEqual(ts_syms["normalizeScore"]["line"], 2)
            self.assertIn("clamp", ts_syms["normalizeScore"]["calls"])
            self.assertIn("./util", ts_node["imports"])
            self.assertTrue(any(t["file"] == "web/math.test.ts" for t in ts_node["tests"]))

            js_node = by_path["web/util.js"]
            self.assertTrue(any(s["name"] == "clamp" for s in js_node["symbols"]))

            # Go
            go_node = by_path["svc/handler.go"]
            go_syms = {s["name"]: s for s in go_node["symbols"]}
            self.assertIn("Handler", go_syms)
            self.assertIn("FormatID", go_syms)
            self.assertIn("BuildKey", go_syms)
            self.assertIn("fmt", go_node["imports"])
            self.assertTrue(any(t["file"] == "svc/handler_test.go" and "TestBuildKey" in t["functions"] for t in go_node["tests"]))

            # Rust
            rs_node = by_path["crates/ledger.rs"]
            rs_syms = {s["name"]: s for s in rs_node["symbols"]}
            self.assertIn("Ledger", rs_syms)
            self.assertIn("add_entry", rs_syms)
            self.assertIn("checked_sum", rs_syms)
            self.assertIn("checked_sum", rs_syms["add_entry"]["calls"])
            self.assertTrue(rs_syms["test_add_entry"]["is_test"])
            self.assertIn("std::fmt", rs_node["imports"])

    # ── 3. SHA-256 incremental cache hit & invalidation on edit ─────────────────

    def test_sha256_incremental_cache_hit_and_invalidation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            cache_fp = root / ".graphify_cache.json"

            # First build: all misses
            g1 = graphify.build(root, cache_path=cache_fp)
            self.assertTrue(cache_fp.is_file())
            self.assertEqual(g1["stats"]["cache_hits"], 0)
            self.assertGreater(g1["stats"]["cache_misses"], 0)
            total_files = g1["stats"]["total_files"]

            # Second build with no edits: 100% cache hits, _parse_source NOT called
            with mock.patch.object(graphify, "_parse_source", side_effect=AssertionError("should not reparse")):
                g2 = graphify.build(root, cache_path=cache_fp)
            self.assertEqual(g2["stats"]["cache_hits"], total_files)
            self.assertEqual(g2["stats"]["cache_misses"], 0)

            # Edit exactly one file -> exactly 1 miss, rest hits, reverse edges refreshed
            cfg = root / "src" / "config.py"
            cfg.write_text(
                "DEFAULT_TZ = 'UTC'\n\n"
                "def get_tz(name: str = 'UTC') -> str:\n"
                "    return name or DEFAULT_TZ\n\n"
                "def get_offset(name: str) -> int:\n"
                "    return 0\n",
                encoding="utf-8",
            )
            g3 = graphify.build(root, cache_path=cache_fp)
            self.assertEqual(g3["stats"]["cache_misses"], 1)
            self.assertEqual(g3["stats"]["cache_hits"], total_files - 1)
            cfg_node = next(f for f in g3["files"] if f["path"] == "src/config.py")
            self.assertTrue(any(s["name"] == "get_offset" for s in cfg_node["symbols"]))

            # Delete a file -> removed from graph and reverse callers updated
            (root / "src" / "scheduler.py").unlink()
            g4 = graphify.build(root, cache_path=cache_fp)
            paths4 = {f["path"] for f in g4["files"]}
            self.assertNotIn("src/scheduler.py", paths4)
            clock4 = next(f for f in g4["files"] if f["path"] == "src/clock.py")
            self.assertFalse(any(c["file"] == "src/scheduler.py" for c in clock4.get("callers", [])))

    # ── 4. query(symbol_or_file, hops=2, max_chars=...) ─────────────────────────

    def test_query_neighborhood_hops_budget_and_determinism(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            g = graphify.build(root)

            out_1 = graphify.query("parse_deadline", hops=2, max_chars=1200, graph=g)
            out_2 = graphify.query("parse_deadline", hops=2, max_chars=1200, graph=g)

            # Strictly deterministic (byte-identical)
            self.assertEqual(out_1, out_2)
            # Contains signatures, line numbers, callers, callees, imports, related tests
            self.assertIn("src/clock.py", out_1)
            self.assertIn("def parse_deadline", out_1)
            self.assertIn("L9", out_1)
            self.assertIn("schedule_job", out_1)
            self.assertIn("test_clock.py", out_1)
            self.assertIn("src/config.py", out_1)  # 2-hop reach via clock -> config
            self.assertLessEqual(len(out_1), 1200)

            # File-based query works too
            out_file = graphify.query("src/clock.py", hops=2, max_chars=1200, graph=g)
            self.assertIn("parse_deadline", out_file)
            self.assertIn("Clock", out_file)
            self.assertLessEqual(len(out_file), 1200)

            # Tight budget cap strictly honored across sizes
            for cap in (40, 100, 250, 500):
                capped = graphify.query("parse_deadline", hops=2, max_chars=cap, graph=g)
                self.assertLessEqual(len(capped), cap, f"Exceeded max_chars={cap}: len={len(capped)}")

            # Hop 0 is strictly narrower than Hop 2
            h0 = graphify.query("parse_deadline", hops=0, max_chars=1200, graph=g)
            self.assertIn("parse_deadline", h0)
            self.assertNotIn("get_tz", h0)

            # Unknown query returns bounded empty string (not hallucinated nodes)
            miss = graphify.query("nonexistent_symbol_xyz", hops=2, max_chars=500, graph=g)
            self.assertEqual(miss, "")

            # Zero cap returns empty
            self.assertEqual(graphify.query("parse_deadline", hops=2, max_chars=0, graph=g), "")

    def test_query_from_root_without_writing_graph_json(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            out = graphify.query("schedule_job", hops=2, max_chars=800, root=root)
            self.assertIn("src/scheduler.py", out)
            self.assertIn("parse_deadline", out)
            self.assertLessEqual(len(out), 800)
            self.assertFalse((root / "graph.json").exists())

    # ── 5. Byte-identical even after rebuild with different timestamp ───────────

    def test_query_byte_identical_across_rebuilds(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            g1 = graphify.build(root)
            g2 = graphify.build(root)
            g2["generated"] = "2099-01-01T00:00:00"
            q1 = graphify.query("src/clock.py", hops=2, max_chars=1200, graph=g1)
            q2 = graphify.query("src/clock.py", hops=2, max_chars=1200, graph=g2)
            self.assertEqual(q1, q2)

    def test_main_incremental_reuses_cached_graph_sha256(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._make_python_repo(root)
            with mock.patch.object(sys, "argv", ["graphify.py", str(root)]):
                graphify.main()
            self.assertTrue((root / "graph.json").is_file())
            data = json.loads((root / "graph.json").read_text(encoding="utf-8"))
            self.assertIn("files", data)
            self.assertTrue(all("sha256" in f for f in data["files"] if f["ext"] in graphify.TEXT_EXTS))


if __name__ == "__main__":
    _res = unittest.main(exit=False)
    sys.exit(0 if _res.result.wasSuccessful() else 1)
