"""One session may contribute several independent rules under a shared title."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nevertwice"))
import memory_hook as m  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402


class SameSessionPreservation(unittest.TestCase):
    def setUp(self):
        make_sandbox(m, "same_session_rules_", offline=True)
        self.gate = patch.object(m, "WRITE_DEDUP_SIM", 0)
        self.gate.start()
        self.addCleanup(self.gate.stop)

    def write(self, description, prevention="", **extra):
        item = {"title": "HTTP retry policy", "description": description, "prevention": prevention, **extra}
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            stem = m.write_typed_note("Patterns", item, "fixture", "2026-11-15", ["test"],
                                      "pattern", session_stem_="same_session")
            self.assertTrue(stem)
            self.assertTrue(m.register_note_text([(stem, "pattern", "fixture", item["title"],
                                                   item["description"], item["prevention"])]))
            return stem
        finally:
            m.release_lock()

    def chain(self, field):
        rules = ["Retry only idempotent requests.", "Add randomized jitter.", "Stop immediately when cancelled."]
        def put(rule):
            return self.write(rule) if field == "desc" else self.write("Retries need safeguards.", rule)
        stems = [put(rule) for rule in rules]
        retry = put(rules[1])
        self.assertEqual(len(set(stems)), 3)
        self.assertEqual(retry, stems[1], "An identical retry must reuse its own note")
        paths = list((m.VAULT / "Patterns").glob("*.md"))
        self.assertEqual(len(paths), 3)
        values = []
        for path in paths:
            _, description, prevention = m._parse_note_body(path.read_text(encoding="utf8").split("\n"))
            values.append(description if field == "desc" else prevention)
        self.assertCountEqual(values, rules)
        cache = m.load_embed_cache()
        self.assertCountEqual([v.get(field) for v in cache.values() if v.get("project") == "fixture"], rules)

    def test_three_descriptions_and_identical_retry(self):
        self.chain("desc")

    def test_three_preventions_and_identical_retry(self):
        self.chain("prevention")

    def test_shared_numeric_literal_does_not_identify_the_rule(self):
        old = self.write("Read timeout is 30 seconds. [facts] 30 seconds")
        new = self.write("Cache TTL is 30 seconds. [facts] 30 seconds")
        self.assertNotEqual(old, new)
        self.assertTrue((m.VAULT / "Patterns" / (old + ".md")).exists())

    def test_negation_is_not_an_identical_retry(self):
        old = self.write("Use Redis.")
        new = self.write("Never use Redis.")
        self.assertNotEqual(old, new)

    def test_case_sensitive_keys_are_not_identical_retries(self):
        stems = [self.write(f'Use cache key "{key}".') for key in ("RateLimit", "ratelimit", "RATELIMIT")]
        self.assertEqual(len(set(stems)), 3)
        values = [m._parse_note_body(path.read_text(encoding="utf8").split("\n"))[1]
                  for path in (m.VAULT / "Patterns").glob("*.md")]
        self.assertCountEqual(values, ['Use cache key "RateLimit".', 'Use cache key "ratelimit".',
                                       'Use cache key "RATELIMIT".'])

    def test_omitted_prevention_survives_in_markdown_and_search_record(self):
        old = self.write("Retries need safeguards.", "Check idempotency first.")
        new = self.write("Retries need safeguards.")
        self.assertEqual(old, new)
        path = m.VAULT / "Patterns" / (new + ".md")
        self.assertEqual(m._parse_note_body(path.read_text(encoding="utf8").split("\n"))[2],
                         "Check idempotency first.")
        self.assertEqual(m.load_embed_cache()[new]["prevention"], "Check idempotency first.")

    def test_explicit_replacement_still_updates_its_note(self):
        old = self.write("Use Redis.")
        new = self.write("Use RabbitMQ.", supersedes="HTTP retry policy")
        self.assertEqual(old, new)
        _, desc, _ = m._parse_note_body((m.VAULT / "Patterns" / (new + ".md")).read_text(encoding="utf8").split("\n"))
        self.assertEqual(desc, "Use RabbitMQ.")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SameSessionPreservation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 7 and not result.skipped else 1)
