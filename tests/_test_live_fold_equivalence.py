"""Preserve live-fold semantics while reusing transient filesystem observations."""
from __future__ import annotations

import copy
from pathlib import Path
import sys
import unittest

import _env_guard  # noqa: F401 - before project imports

ROOT = Path(_env_guard.__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nevertwice"))
import memory_hook as m  # noqa: E402
import api  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402


def no_model(*args, **kwargs):
    raise AssertionError("Live-fold equivalence is offline")


class LiveFoldEquivalence(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "live-fold-", offline=True)
        m.embed_text = m.embedder_available = m.generate_json = no_model
        self.assertIs(api.m, m)
        self.assertIs(api._search.m, m)

    def note(self, stem, *, ntype="decision", place="", body="Quartz latency budget 15 milliseconds.", stamp=None):
        path = self.vault / m.TYPE_FOLDER[ntype] / place / (stem + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        stamped = f"sibling_of: {stamp}\n" if stamp else ""
        path.write_text(f"---\ntype: {ntype}\nproject: fold\n{stamped}---\n"
                        f"# Quartz latency\n\n{body}\n", encoding="utf-8")
        return path

    def record(self, body="Quartz latency budget 15 milliseconds.", ntype="decision", recurrence=1):
        return dict(ntype=ntype, project="fold", title="Quartz latency", desc=body,
                    prevention="", recurrence=recurrence)

    def capture(self, records):
        self.assertTrue(m.save_embed_cache(records, put=records))
        held = copy.deepcopy(m.load_embed_cache())
        self.assertEqual(held, records)
        self.assertFalse(m._scale_index().index_exists(), "Use the real text-cache fallback")
        return held

    def routes(self, records, k=9):
        return {
            "primary": m.retrieve_relevant("fold", "quartz latency budget", k, cache=records,
                                            expand_hops=0, recency_fallback=False),
            "cross": m.retrieve_cross_project("reader", "quartz latency budget", k,
                                               cache=records, mode="all"),
        }

    def assert_stems(self, records, expected, *, forbidden=()):
        routes = self.routes(records)
        for route, hits in routes.items():
            with self.subTest(route=route):
                self.assertEqual({h["stem"] for h in hits}, set(expected))
                for hit in hits:
                    self.assertTrue(set(forbidden).isdisjoint(hit.get("earlier", [])),
                                    "Retired rows cannot survive inside earlier metadata")
        return routes

    def test_cache_type_controls_liveness_even_when_stem_type_has_a_live_file(self):
        for cache_type in ("pattern", "mistake"):
            with self.subTest(cache_type=cache_type):
                stem = f"2024-05-10-fold-decision-mistag-{cache_type}"
                self.note(stem)  # Parsed-type discovery must not certify the cache type.
                self.note(stem, ntype=cache_type, place="Archive/Superseded")
                self.assert_stems(self.capture({stem: self.record(ntype=cache_type)}), [], forbidden=[stem])
        # The converse remains conservative when the cache type's folder is absent.
        self.vault = make_sandbox(m, "live-fold-missing-type-", offline=True)
        m.embed_text = m.embedder_available = m.generate_json = no_model
        stem = "2024-05-10-fold-decision-missing-cache-folder"
        self.note(stem, place="Superseded")
        self.assertFalse((self.vault / m.TYPE_FOLDER["pattern"]).exists())
        self.assert_stems(self.capture({stem: self.record(ntype="pattern")}), [stem])

    def test_unknown_missing_untyped_and_episode_candidates_keep_permissive_fallback(self):
        unknown = "2024-05-10-fold-decision-unknown"
        missing_type = "2024-05-10-fold-decision-no-cache-type"
        untyped = "manual-quartz-latency"
        episode = "episode-2024-05-10-isolated-session-0"
        self.note(unknown, place="Superseded")
        self.note(missing_type, place="Archive/Superseded")
        records = {unknown: self.record(ntype="custom"), missing_type: self.record(ntype=None),
                   untyped: self.record(), episode: self.record(ntype="episode")}
        held = self.capture(records)
        self.assert_stems(held, records)
        hits = [dict(stem=s, ntype=r["ntype"], description=r["desc"]) for s, r in records.items()]
        self.assertEqual([h["stem"] for h in m.pair_siblings(hits, attach=True)], list(records))

    def test_live_and_plain_archive_override_tombstones_but_legacy_base_does_not(self):
        for place in ("", "Archive"):
            with self.subTest(place=place):
                self.vault = make_sandbox(m, "live-fold-precedence-", offline=True)
                m.embed_text = m.embedder_available = m.generate_json = no_model
                base = "2024-05-10-fold-decision-service"
                stamped = "2024-05-10-fold-decision-unrelated-2"
                dead = "2024-05-10-fold-decision-service-2"
                self.note(base)
                self.note(stamped, place=place, stamp=base)
                for retired_place in ("Superseded", "Archive/Superseded"):
                    self.note(stamped, place=retired_place)
                self.note(dead, place="Superseded")  # Exact stripped base exists, child does not.
                held = self.capture({s: self.record() for s in (base, stamped, dead)})
                routes = self.assert_stems(held, [stamped], forbidden=[dead])
                for hits in routes.values():
                    self.assertEqual(hits[0].get("earlier"), [base])

    def test_stamped_same_day_collisions_keep_best_group_slot_and_earlier_order(self):
        base = "2024-05-10-fold-decision-service"
        second, third = base + "-2", base + "-3"
        independent = "2024-05-10-fold-decision-observer"
        bodies = {base: "Quartz latency budget 15 milliseconds.",
                  second: "Quartz latency 30 milliseconds.",
                  third: "Quartz latency 90 milliseconds.",
                  independent: "Quartz latency observer."}
        for stem, body in bodies.items():
            self.note(stem, body=body, stamp=base if stem in (second, third) else None)
        # The best-ranked older statement precedes an unrelated hit; the newest
        # sibling still leads at that original group slot, not its own tail slot.
        order = [base, independent, second, third]
        direct = [dict(stem=s, ntype="decision", description=bodies[s], marker=i) for i, s in enumerate(order)]
        original = copy.deepcopy(direct)
        folded = m.pair_siblings(direct, attach=True)
        self.assertEqual([h["stem"] for h in folded], [third, independent])
        self.assertEqual(folded[0]["marker"], 3)
        self.assertEqual(folded[0]["earlier"], [second, base])
        self.assertIn("30", folded[0].get("earlier_text", ""))
        self.assertIn("15", folded[0].get("earlier_text", ""))
        self.assertEqual(direct, original, "Folding must not mutate the caller's snapshot")
        held = self.capture({s: self.record(bodies[s], recurrence=100 if s == base else 1) for s in order})
        for route, hits in self.routes(held).items():
            with self.subTest(route=route):
                self.assertEqual([h["stem"] for h in hits], [third, independent])
                self.assertEqual(hits[0].get("earlier"), [second, base])

    def test_legacy_numeric_suffix_needs_exact_same_day_base(self):
        base = "2024-05-10-fold-decision-service"
        child = base + "-2"
        numbered = "2024-05-10-fold-decision-python-3"
        other_day = "2024-05-09-fold-decision-python"
        self.note(base, place="Archive")
        for stem in (child, numbered, other_day):
            self.note(stem)
        order = [base, numbered, child, other_day]
        direct = [dict(stem=s, ntype="decision", description="Quartz latency budget.") for s in order]
        folded = m.pair_siblings(direct)
        self.assertEqual([h["stem"] for h in folded], [child, numbered, other_day])
        self.assertEqual(folded[0].get("earlier"), [base])
        self.assertTrue(all("earlier" not in h for h in folded[1:]))
        routes = self.assert_stems(self.capture({s: self.record() for s in order}), [child, numbered, other_day])
        for hits in routes.values():
            lead = next(h for h in hits if h["stem"] == child)
            self.assertEqual(lead.get("earlier"), [base])
            self.assertTrue(all("earlier" not in h for h in hits if h["stem"] != child))

    def test_next_read_of_the_same_held_cache_observes_later_retirements(self):
        older = "2024-05-09-fold-decision-service"
        newer = "2024-05-10-fold-decision-service"
        paths = {older: self.note(older, place="Archive"), newer: self.note(newer)}
        held = self.capture({s: self.record() for s in paths})
        before = copy.deepcopy(held)
        for hits in self.assert_stems(held, [newer]).values():
            self.assertEqual(hits[0].get("earlier"), [older])
        for retired, expected in ((older, [newer]), (newer, [])):
            writer = copy.deepcopy(m.load_embed_cache())
            successor = retired + "-successor"
            self.note(successor, body="Quartz latency budget 120 milliseconds.")
            self.assertTrue(m.supersede_note(paths[retired], successor, cache=writer))
            writer[successor] = self.record("Quartz latency budget 120 milliseconds.")
            self.assertTrue(m.save_embed_cache(writer, put={successor: writer[successor]}, delete=[retired]))
            self.assertNotIn(retired, m.load_embed_cache())
            self.assertEqual(held, before, "The reader continues holding its original generation")
            self.assert_stems(held, expected, forbidden=[older, newer] if not expected else [older])

    def test_default_attach_and_api_keep_snapshot_semantics_until_cache_publication(self):
        older = "2024-05-09-fold-decision-service"
        newer = "2024-05-10-fold-decision-service"
        successor = "2024-05-11-fold-decision-service-current"
        old_body, new_body = "Quartz latency budget 15 milliseconds.", "Quartz latency budget 90 milliseconds."
        self.note(older, body=old_body)
        newer_path = self.note(newer, body=new_body)
        held = self.capture({older: self.record(old_body), newer: self.record(new_body)})
        writer = copy.deepcopy(m.load_embed_cache())
        self.note(successor, body="Quartz latency budget 120 milliseconds.")
        self.assertTrue(m.supersede_note(newer_path, successor, cache=writer))
        self.assertIn(newer, m.load_embed_cache(), "This state intentionally precedes cache publication")
        direct = [dict(stem=s, ntype="decision", description=held[s]["desc"]) for s in (older, newer)]
        folded = m.pair_siblings(direct, attach=True)
        self.assertEqual([h["stem"] for h in folded], [newer])
        self.assertEqual(folded[0].get("earlier"), [older])
        self.assertIn("15", folded[0].get("earlier_text", ""))
        recalled = api.recall("quartz latency budget", "fold", 9, rerank=False, xrerank=False)
        self.assertEqual([h["stem"] for h in recalled], [newer])
        self.assertEqual(recalled[0].get("earlier"), [older])
        self.assertIn("90", recalled[0]["description"])
        self.assert_stems(held, [older], forbidden=[newer])  # Hooks have a stronger current-file guard.
        writer[successor] = self.record("Quartz latency budget 120 milliseconds.")
        self.assertTrue(m.save_embed_cache(writer, put={successor: writer[successor]}, delete=[newer]))
        fresh = api.recall("quartz latency budget", "fold", 9, rerank=False, xrerank=False)
        self.assertEqual({h["stem"] for h in fresh}, {older, successor})
        self.assertTrue(all(newer not in h.get("earlier", []) for h in fresh))


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun == 7 and result.wasSuccessful() and not result.skipped else 1)
