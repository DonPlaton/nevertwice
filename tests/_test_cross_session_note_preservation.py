"""Independent typed-note payloads stay active across implicit write collisions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: E402,F401 - isolate before engine import
from _sandbox import make_sandbox  # noqa: E402

EXTERNAL_ATTEMPTS = []


def deny_external_effects(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system", "os.startfile"}:
        EXTERNAL_ATTEMPTS.append(event)
        raise AssertionError(f"Offline payload test attempted {event}")


sys.addaudithook(deny_external_effects)
os.environ.update({
    "NEVERTWICE_PROJECT_ROOTS": str(ROOT),
    "NEVERTWICE_INJECT": "1",
    "NEVERTWICE_INJECT_BUDGET_CHARS": "2200",
    "NEVERTWICE_PROMPT_RECALL": "1",
    "NEVERTWICE_PROMPT_RECALL_MODE": "smart",
    "NEVERTWICE_PROMPT_RECALL_MIN_CHARS": "16",
    "NEVERTWICE_PROMPT_RECALL_K": "3",
    "NEVERTWICE_CROSS_PROJECT": "off",
    "NEVERTWICE_TELEMETRY_READONLY": "1",
    "NEVERTWICE_WRITE_DEDUP_SIM": "0",
    "NEVERTWICE_QUARANTINE": "0",
})
from nevertwice import api, index_sqlite, memory_hook as m  # noqa: E402


PROJECT = "nevertwice"
PROJECT_DIR = ROOT / PROJECT
TITLE = "Gateway retry safeguards"
DESCRIPTION = "Transient gateway failures require controlled retries."
FIRST_DAY = "2026-11-14"
SECOND_DAY = "2026-11-15"
FIRST = "2026-11-14-1000-nevertwice-session-11111111"
SECOND = "2026-11-14-1100-nevertwice-session-22222222"
OMITTED = object()


@dataclass(frozen=True)
class Payload:
    description: str
    prevention: str
    query: str
    hook_text: str


PAYMENT = Payload(DESCRIPTION, "Check the dedupeledger before retrying a payment.",
                  "dedupeledger", "dedupeledger")
READS = Payload(DESCRIPTION, "Use the jittertimer to randomize backoff when retrying upstream reads.",
                "jittertimer", "jittertimer")
FIRST_LINE = "Record the retryledger before the second attempt."
PAYMENT_MULTILINE = Payload(DESCRIPTION, f"{FIRST_LINE}\n\n{PAYMENT.prevention}",
                            PAYMENT.query, FIRST_LINE)
READS_MULTILINE = Payload(DESCRIPTION, f"{FIRST_LINE}\n\n{READS.prevention}",
                          READS.query, FIRST_LINE)
TIMEOUT = Payload("The HTTP read timeout is 30 seconds.  [facts] 30 seconds",
                  "", "timeout", "The HTTP read timeout is 30 seconds.")
CACHE = Payload("The cache TTL is 30 seconds.  [facts] 30 seconds",
                "", "ttl", "The cache TTL is 30 seconds.")


class PayloadFixture:
    """Share an isolated real vault, write/publication path and readback assertions."""

    def setUp(self):
        self.vault = make_sandbox(m, "nw-q25-payload-")
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(m, "embedder_available", return_value=False))
        self.embed = stack.enter_context(patch.object(m, "embed_text", return_value=None))
        self.generate = stack.enter_context(
            patch.object(m, "generate_json", side_effect=AssertionError("Unexpected model call"))
        )
        self.assertIs(index_sqlite.m, m)
        self.assertTrue(m.is_tracked_project(str(PROJECT_DIR)))
        self.assertEqual(m.derive_project_from_cwd(str(PROJECT_DIR)), PROJECT)

    def tearDown(self):
        self.assertEqual(EXTERNAL_ATTEMPTS, [])
        self.generate.assert_not_called()
        self.assertFalse(m._lock_file().exists())

    def write(self, payload, date, session, *, title=TITLE, prevention=None, **fields):
        item = {"title": title, "description": payload.description, **fields}
        if prevention is not OMITTED:
            item["prevention"] = payload.prevention if prevention is None else prevention
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            stem = m.write_typed_note("Mistakes", item, PROJECT, date, [], "mistake",
                                      session_stem_=session)
            self.assertTrue(stem)
            self.assertTrue(m.update_embeddings([
                (stem, "mistake", PROJECT, title, item["description"], item.get("prevention", ""))
            ]))
        finally:
            m.release_lock()
        return stem

    def active(self):
        return {p.stem: p.read_text(encoding="utf-8") for p in (self.vault / "Mistakes").glob("*.md")}

    def records(self):
        m._forget_memo()
        self.assertTrue(m.scale_index_ready())
        return (
            {stem: rec for stem, rec in m.load_embed_cache().items() if rec["project"] == PROJECT},
            dict(index_sqlite.iter_candidates(PROJECT)),
        )

    def hook(self, query, stage):
        prompt = {"hook_event_name": "UserPromptSubmit", "cwd": str(PROJECT_DIR),
                  "session_id": f"q25-{stage}-{query}", "prompt": f"{query} operational checklist"}
        out, err = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, "stdin", io.StringIO(json.dumps(prompt))),
            patch.object(index_sqlite, "read_packed_scope", wraps=index_sqlite.read_packed_scope) as scan,
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            m.main()
        self.assertGreater(scan.call_count, 0, "Real hook must reach ready SQLite")
        if not out.getvalue():
            return ""
        payload = json.loads(out.getvalue())["hookSpecificOutput"]
        self.assertEqual(payload["hookEventName"], "UserPromptSubmit")
        context = payload["additionalContext"]
        self.assertLessEqual(len(context), 2200)
        return context

    def assert_active_payload(self, payload, stage, *, allow_prior=False, allow_earlier=False):
        def has_description(text):
            return text == payload.description or (
                allow_prior and text.startswith(payload.description + "\n[Prior ")
            )

        def has_markdown(text):
            body = text.split("\n\n", 2)[2]
            start = payload.description
            if allow_prior:
                # Explicit replacement may keep the prior value after the new description.
                body = "\n".join(line for line in body.split("\n") if not line.startswith("[Prior "))
            if payload.prevention:
                return body.startswith(f"{start}\n\n**Prevention:** {payload.prevention}\n\n")
            return body.startswith(start + "\n\n") and "**Prevention:**" not in body

        active = self.active()
        cache, sqlite_rows = self.records()
        with self.subTest(stage=stage, query=payload.query, surface="Markdown"):
            self.assertTrue(any(has_markdown(text) for text in active.values()), list(active))
        for surface, records in (("cache", cache), ("SQLite", sqlite_rows)):
            with self.subTest(stage=stage, query=payload.query, surface=surface):
                self.assertTrue(any(has_description(rec["desc"]) and rec.get("prevention", "") == payload.prevention
                                    for rec in records.values()), records)
        hits, mode = index_sqlite.search(payload.query, PROJECT)
        self.assertEqual(mode, "lexical(fts)")
        for surface, results in (("FTS5", hits), ("API", api.recall(payload.query, PROJECT, xrerank=False))):
            def current_description(hit):
                text = hit["description"]
                earlier_text = hit.get("earlier_text")
                if surface == "API" and allow_earlier and hit.get("earlier") and earlier_text:
                    return text.removesuffix(f" | earlier: {earlier_text}")
                return text

            with self.subTest(stage=stage, query=payload.query, surface=surface):
                self.assertTrue(any(has_description(current_description(hit))
                                    and hit["prevention"] == payload.prevention for hit in results), results)
        with self.subTest(stage=stage, query=payload.query, surface="UserPromptSubmit"):
            # The bounded hook snippet need only serve this note's known visible fragment.
            self.assertIn(payload.hook_text, self.hook(payload.query, stage))


class CrossSessionPreservation(PayloadFixture, unittest.TestCase):
    def independent(self, old, new, date, first=FIRST, second=SECOND):
        self.write(old, FIRST_DAY, first)
        self.assert_active_payload(old, "before")
        self.write(new, date, second)
        self.assert_active_payload(new, "after", allow_prior=True)
        self.assert_active_payload(old, "after")
        with self.subTest(stage="after", surface="live count"):
            self.assertEqual(len(self.active()), 2)

    def test_different_prevention_same_day(self):
        self.independent(PAYMENT, READS, FIRST_DAY)

    def test_different_prevention_later_day(self):
        self.independent(PAYMENT, READS, SECOND_DAY)

    def test_different_descriptions_same_day(self):
        self.independent(TIMEOUT, CACHE, FIRST_DAY)

    def test_different_descriptions_later_day(self):
        self.independent(TIMEOUT, CACHE, SECOND_DAY)

    def test_unknown_old_owner(self):
        self.independent(PAYMENT, READS, FIRST_DAY, first=None)

    def test_unknown_new_owner(self):
        self.independent(PAYMENT, READS, SECOND_DAY, second=None)

    def test_multiline_prevention_same_first_line(self):
        self.independent(PAYMENT_MULTILINE, READS_MULTILINE, FIRST_DAY)

    def test_distinct_multiline_descriptions(self):
        shared = "Gateway operations share guardrails."
        old = Payload(shared + "\n\nRecord the timeoutledger before restoring the connection.",
                      "", "timeoutledger", shared)
        new = Payload(shared + "\n\nCheck the cacheledger before invalidating keys.",
                      "", "cacheledger", shared)
        self.independent(old, new, FIRST_DAY)

    def test_omitted_prevention_same_day_keeps_full_old_rule(self):
        self.write(PAYMENT_MULTILINE, FIRST_DAY, FIRST)
        self.assert_active_payload(PAYMENT_MULTILINE, "before")
        self.write(PAYMENT_MULTILINE, FIRST_DAY, SECOND, prevention=OMITTED)
        self.assert_active_payload(PAYMENT_MULTILINE, "after")

    def test_omitted_prevention_later_day_keeps_full_old_rule(self):
        self.write(PAYMENT, FIRST_DAY, FIRST)
        self.assert_active_payload(PAYMENT, "before")
        self.write(PAYMENT, SECOND_DAY, SECOND, prevention=OMITTED)
        self.assert_active_payload(PAYMENT, "after")

    def test_empty_prevention_later_day_keeps_full_old_rule(self):
        self.write(PAYMENT, FIRST_DAY, FIRST)
        self.assert_active_payload(PAYMENT, "before")
        self.write(PAYMENT, SECOND_DAY, SECOND, prevention="")
        self.assert_active_payload(PAYMENT, "after")

    def test_empty_prevention_same_day_keeps_single_line_rule(self):
        self.write(PAYMENT, FIRST_DAY, FIRST)
        self.write(PAYMENT, FIRST_DAY, SECOND, prevention="")
        self.assert_active_payload(PAYMENT, "after")

    def test_exact_cross_session_repeat_same_day(self):
        first = self.write(PAYMENT_MULTILINE, FIRST_DAY, FIRST)
        self.assertEqual(self.write(PAYMENT_MULTILINE, FIRST_DAY, SECOND), first)
        self.assertEqual(list(self.active()), [first])
        self.assert_active_payload(PAYMENT_MULTILINE, "after")

    def test_exact_cross_session_repeat_later_day(self):
        self.write(PAYMENT_MULTILINE, FIRST_DAY, FIRST)
        latest = self.write(PAYMENT_MULTILINE, SECOND_DAY, SECOND)
        self.assertEqual(list(self.active()), [latest])
        self.assert_active_payload(PAYMENT_MULTILINE, "after")

    def manual_tail(self, retry_session, suffix):
        stem = self.write(PAYMENT, FIRST_DAY, FIRST)
        self.assert_active_payload(PAYMENT, "before")
        path = self.vault / "Mistakes" / f"{stem}.md"
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            m.write_atomic(path, path.read_text(encoding="utf-8").rstrip("\n") + "\n\n" + suffix + "\n")
        finally:
            m.release_lock()
        self.assertTrue(any(suffix in content for content in self.active().values()))
        self.write(PAYMENT, FIRST_DAY, retry_session)
        self.assert_active_payload(PAYMENT, "after", allow_earlier=True)
        self.assertTrue(any(suffix in content for content in self.active().values()))

    def test_cross_session_repeat_preserves_manual_paragraph_after_footer(self):
        self.manual_tail(SECOND, "Manually added: record the copperledger before routing a retry.")

    def test_same_session_retry_preserves_manual_section_after_footer(self):
        self.manual_tail(FIRST, "## Manual rollback checklist\n\nVerify the copperledger before reversal.")

    def explicit(self, date, key, expect_archive):
        original = self.write(PAYMENT, FIRST_DAY, FIRST)
        latest = self.write(READS, date, SECOND, **{key: TITLE})
        self.assertEqual(list(self.active()), [latest])
        self.assert_active_payload(READS, "after", allow_prior=True)
        _, index = self.records()
        self.assertEqual(set(index), {latest})
        self.assertFalse(any(hit["prevention"] == PAYMENT.prevention
                             for hit in api.recall(PAYMENT.query, PROJECT, xrerank=False)))
        archive = self.vault / "Mistakes" / "Superseded" / f"{original}.md"
        self.assertEqual(archive.exists(), expect_archive)
        if expect_archive:
            self.assertIn("superseded_via: explicit", archive.read_text(encoding="utf-8"))

    def test_explicit_same_day_supersedes(self):
        self.explicit(FIRST_DAY, "supersedes", False)

    def test_explicit_later_day_contradicts(self):
        self.explicit(SECOND_DAY, "contradicts", True)

    def test_two_writers_keep_both_payloads(self):
        gate = Barrier(2)

        def write(payload, session):
            gate.wait(timeout=3)
            return self.write(payload, FIRST_DAY, session)

        with ThreadPoolExecutor(max_workers=2) as writers:
            first = writers.submit(write, PAYMENT, FIRST)
            second = writers.submit(write, READS, SECOND)
            stems = {first.result(timeout=8), second.result(timeout=8)}
        with self.subTest(surface="concurrent identities"):
            self.assertEqual(len(stems), 2)
        self.assert_active_payload(PAYMENT, "after")
        self.assert_active_payload(READS, "after")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CrossSessionPreservation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 19 and not result.skipped else 1)
