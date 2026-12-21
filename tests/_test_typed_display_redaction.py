"""Redact the complete typed display body before applying any snippet cap."""
import builtins
from contextlib import ExitStack, redirect_stdout
from datetime import date
import io
import json
from pathlib import Path
import sys
from unittest import TestCase, TestLoader, TextTestRunner
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(path for path in HERE.parents if (path / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import index_sqlite, memory_hook as engine  # noqa: E402


PROJECT = "boundary_redaction"
TODAY = date.today().isoformat()
TITLE = "Saffron rotation marker"
QUERY = "How should I handle the Saffron rotation marker during deployment?"
PEM_PAYLOAD = "U1lOVEhFVElDX0JPVU5EQVJZ"
FAKE_PEM = f"-----BEGIN PRIVATE KEY----- {PEM_PAYLOAD} -----END PRIVATE KEY-----"
FAKE_MULTILINE_PEM = f"-----BEGIN PRIVATE KEY-----\n{PEM_PAYLOAD}\n-----END PRIVATE KEY-----"
FAKE_SK = "sk-" + "FixtureNoAccount" * 3
SAFE_CLAUSE = " Retries remain enabled after deployment."
SAFE_SUFFIX = " Dispatchers validate the recovery marker before leaving maintenance mode."
LEGACY_HEAD = ("Document retry decisions where operators can see them. " * 4).rstrip()
LEGACY_FULL = LEGACY_HEAD + " Further observe worker status until the release concludes."


def filler(offset):
    base = "Track the archival rollback example in the recovery manual. "
    words, letters = divmod(offset - len(base) - 1, len("routine "))
    return base + "routine " * words + "x" * letters + " "


PEM_HEAD = filler(162)
PEM_BODY = PEM_HEAD + FAKE_PEM + SAFE_CLAUSE + SAFE_SUFFIX
SAFE_PEM_SHORT = PEM_HEAD + "[REDACTED]" + SAFE_CLAUSE
SAFE_PEM_FULL = SAFE_PEM_SHORT + SAFE_SUFFIX
SK_HEAD = filler(210)
SK_BODY = SK_HEAD + FAKE_SK + SAFE_CLAUSE
SAFE_SK_FULL = SK_HEAD + "[REDACTED]" + SAFE_CLAUSE


def blocked_socket(event, args):
    if event.startswith("socket."):
        raise AssertionError(f"Unexpected network access: {event}")


class TypedDisplayRedaction(TestCase):
    def setUp(self):
        self.vault = make_sandbox(engine, prefix="nwtest_typed_redaction_", offline=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.multiple(
            engine, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=2200, INJECT_CROSS_PROJECT=False,
            PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_K=1, PROMPT_RECALL_MODE="smart",
            PROMPT_RECALL_MIN_VALUE=0.0, PROMPT_RECALL_MAX_PER_SESSION=6,
            PROMPT_RECALL_MIN_CHARS=1, SERVE_FACTS_BLOCK=True, RELATION_EXPAND=0, GRAPH_HOPS=0,
        ))
        stack.enter_context(patch.object(engine, "is_tracked_project", return_value=True))
        stack.enter_context(patch.object(engine, "derive_project_from_cwd", return_value=PROJECT))
        self.embed = stack.enter_context(patch.object(
            engine, "embed_text", side_effect=AssertionError("Unexpected embedding")))
        self.generate = stack.enter_context(patch.object(
            engine, "generate_json", side_effect=AssertionError("Unexpected generation")))
        self.record = stack.enter_context(patch.object(engine, "_record_recall_saving"))
        self.stem = engine.typed_stem(TODAY, PROJECT, "decision", TITLE)
        folder = self.vault / engine.TYPE_FOLDER["decision"]
        folder.mkdir(exist_ok=True)
        self.source = folder / f"{self.stem}.md"

    def write_note(self, body):
        header = engine.fm_block({"type": "decision", "project": PROJECT, "date": TODAY})
        raw = f"{header}\n\n# {TITLE}\n\n{body}\n".encode("utf-8")
        self.source.write_bytes(raw)
        return raw

    def assert_source_opens(self, expected, *observers):
        paths = [Path(call.args[0]) for observer in observers for call in observer.call_args_list
                 if call.args and isinstance(call.args[0], (Path, str))]
        self.assertEqual(paths.count(self.source), expected)

    def check_snippet(self, original, expected, needle=None, cap=None):
        args = (self.stem, "decision") if cap is None else (self.stem, "decision", cap)
        with patch.object(io, "open", wraps=io.open) as io_open, \
                patch.object(builtins, "open", wraps=builtins.open) as builtin_open:
            actual = engine._note_snippet(*args)
        self.assert_source_opens(1, io_open, builtin_open)
        self.embed.assert_not_called()
        self.generate.assert_not_called()
        self.assertEqual(self.source.read_bytes(), original)
        if needle is not None:
            self.assertNotIn(needle, actual)
        self.assertEqual(actual, expected)

    def test_pem_crossing_default_cap_is_redacted_at_both_caps(self):
        original = self.write_note(PEM_BODY)
        self.assertLess(len(PEM_HEAD), 220)
        self.assertGreater(len(PEM_HEAD + FAKE_PEM), 220)
        self.assertLess(len(SAFE_PEM_SHORT), 220)
        self.assertGreater(len(SAFE_PEM_SHORT + " Dispatchers"), 220)
        self.assertLess(len(SAFE_PEM_FULL), 300)
        for cap, expected in ((None, SAFE_PEM_SHORT), (300, SAFE_PEM_FULL)):
            with self.subTest(max_chars=cap):
                self.check_snippet(original, expected, PEM_PAYLOAD, cap)
        with self.subTest(shape="multiline"):
            multiline = self.write_note(FAKE_MULTILINE_PEM)
            self.check_snippet(multiline, "[REDACTED]", PEM_PAYLOAD)

    def test_contiguous_token_keeps_word_boundary_at_default_and_masks_at_300(self):
        original = self.write_note(SK_BODY)
        self.assertLess(len(SK_HEAD), 220)
        self.assertGreater(len(SK_HEAD + FAKE_SK), 220)
        self.assertLess(len(SK_HEAD + FAKE_SK), 300)
        self.assertEqual(len(SK_HEAD + "[REDACTED]"), 220)
        for cap, expected in ((None, SK_HEAD.rstrip()), (300, SAFE_SK_FULL)):
            with self.subTest(max_chars=cap):
                self.check_snippet(original, expected, "sk-Fixture", cap)

    def test_secret_free_body_keeps_existing_caps(self):
        original = self.write_note(LEGACY_FULL)
        self.assertEqual(len(LEGACY_HEAD), 219)
        self.check_snippet(original, LEGACY_HEAD)
        self.check_snippet(original, LEGACY_FULL, cap=300)

    def test_prompt_submit_redacts_manual_pem_with_sanitized_sqlite_generation(self):
        self.write_note(SAFE_PEM_FULL)
        record = {"project": PROJECT, "ntype": "decision", "title": TITLE,
                  "desc": SAFE_PEM_FULL, "prevention": "", "recurrence": 1, "vec": []}
        self.assertTrue(engine.acquire_lock(timeout_s=5))
        try:
            self.assertTrue(engine.save_embed_cache({self.stem: record}))
            self.assertTrue(engine.save_embed_meta({"model": engine.embed_signature(), "prefixed": False}))
            self.assertEqual(index_sqlite.build(), 1)
        finally:
            engine.release_lock()

        self.assertTrue(engine.scale_index_ready())
        indexed = dict(index_sqlite.iter_candidates(PROJECT))
        self.assertEqual(list(indexed), [self.stem])
        self.assertEqual(indexed[self.stem]["desc"], SAFE_PEM_FULL)
        self.write_note(PEM_BODY)
        snapshots = {p: p.read_bytes() for p in self.vault.iterdir() if p.is_file()}
        snapshots[self.source] = self.source.read_bytes()
        self.assertIn(engine.EMBED_CACHE, snapshots)
        self.assertIn(engine.EMBED_META, snapshots)
        self.assertIn(self.vault / ".index.sqlite", snapshots)

        output = io.StringIO()
        with patch.object(io, "open", wraps=io.open) as io_open, \
                patch.object(builtins, "open", wraps=builtins.open) as builtin_open, \
                patch.object(index_sqlite, "read_packed_scope", wraps=index_sqlite.read_packed_scope) as sql, \
                patch.object(engine, "_read_frontmatter_file", wraps=engine._read_frontmatter_file) as header, \
                redirect_stdout(output):
            engine.emit_prompt_recall(str(self.vault), QUERY, "edited-source")

        self.assertEqual(sql.call_count, 1)
        self.assertEqual(sql.call_args.args[0], PROJECT)
        # Pairing already reads the header before the formatter reads the body.
        header.assert_called_once_with(self.source)
        self.assert_source_opens(2, io_open, builtin_open)
        self.embed.assert_not_called()
        self.generate.assert_not_called()
        self.assertEqual({p: p.read_bytes() for p in snapshots}, snapshots)
        state = engine._load_prompt_recall_state("edited-source")
        self.assertEqual((state["injected"], state["count"]), ([self.stem], 1))
        self.assertEqual(len(output.getvalue().splitlines()), 1)
        hook = json.loads(output.getvalue())["hookSpecificOutput"]
        self.assertEqual(hook["hookEventName"], "UserPromptSubmit")
        context = hook["additionalContext"]
        self.assertLessEqual(len(context), engine.INJECT_BUDGET_CHARS)
        self.record.assert_called_once_with(context)
        self.assertNotIn(PEM_PAYLOAD, context)
        self.assertIn(f"- **{TITLE}** - {SAFE_PEM_SHORT}", context)


if __name__ == "__main__":
    sys.addaudithook(blocked_socket)
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(TypedDisplayRedaction))
    raise SystemExit(0 if result.testsRun == 4 and result.wasSuccessful() and not result.skipped else 1)
