"""A retired universal note stays archived across rebuild and same-day re-promotion."""

from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
import sqlite3
import sys
import unittest
from unittest.mock import patch


ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before importing the engine
from _sandbox import make_sandbox  # noqa: E402


NETWORK_ATTEMPTS = []


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname"}:
        NETWORK_ATTEMPTS.append(event)
        raise AssertionError(f"Retirement fixture attempted {event}")


sys.addaudithook(deny_network)
from nevertwice import api, embed_index, index_sqlite, memory_hook as m, principles  # noqa: E402


TABLES = ("notes", "notes_fts", "note_entities", "note_relations", "note_etype")
RETIRED_QUERY = "velvet caliper certification"
AGED_QUERY = "copper notebook inventory"
LEGACY_QUERY = "quartz timeline catalog"
RULE = "Tarnish a resource-wrought chisel before scaling a workload."
OLDER_DAY = "2020-01-13"
FIXTURE_NOW = datetime(2026, 11, 17, 12)


class FixtureDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        # Freeze the local wall date while retaining normal conversion for an explicit timezone.
        return cls.fromtimestamp(FIXTURE_NOW.timestamp(), tz)


class RetirementRebuild(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, "nw-f10-retirement-", offline=True)
        self.folder = self.vault / "Patterns"
        self.flat = self.folder / "Archive"
        self.retired_history = self.flat / "Superseded"
        self.assertIs(principles.m, m)
        self.assertIs(embed_index.m, m)
        self.assertIs(m._scale_index(), index_sqlite)
        self.addCleanup(self.assertEqual, NETWORK_ATTEMPTS, [])
        clock = patch.object(m, "datetime", FixtureDateTime)
        clock.start()
        self.addCleanup(clock.stop)

    @contextmanager
    def lease(self):
        self.assertTrue(m.acquire_lock(timeout_s=1))
        try:
            yield
        finally:
            m.release_lock()

    def write_note(self, project, title, day=OLDER_DAY, *, rule=None, index=True):
        with self.lease():
            desc = title + " review checklist."
            stem = m.write_typed_note("Patterns", {"title": title, "description": desc, "principle": rule,
                                                  "entities": ["review"],
                                                  "relations": [{"rel": "requires", "target": "checklist"}]},
                                      project, day, [], "pattern")
            self.assertTrue(stem)
            path = self.folder / f"{stem}.md"
            if index:
                # Stored ontology data can come from another profile; readers must preserve it.
                m.write_atomic(path, m._stamp_frontmatter(path.read_text(encoding="utf-8"),
                                                         {"entity_types": {"review": "method"}}))
                self.assertTrue(m.register_note_text([(stem, "pattern", project, title, desc, "")]))
        return path

    def forget_live_sources(self, paths):
        with self.lease():
            self.flat.mkdir(exist_ok=True)
            for path in paths:
                path.replace(self.flat / path.name)

    def rows(self, tables=TABLES):
        with closing(sqlite3.connect(index_sqlite.db_path())) as con:
            return {table: con.execute(f"SELECT * FROM {table} ORDER BY stem").fetchall()
                    for table in tables}

    def explicit(self, query, project):
        return [r["stem"] for r in api.recall(query, project, rerank=False, xrerank=False)]

    def universal(self, query):
        return [r["stem"] for r in m.retrieve_cross_project("consumer", query, mode="universal")]

    def live_universals(self):
        return {p.stem for p in self.folder.glob("*.md")
                if m.parse_typed_stem(p.stem)["project"] == m.UNIVERSAL_PROJECT}

    def test_retirement_survives_incremental_and_full_embedding_rebuild(self):
        retired = self.write_note(m.UNIVERSAL_PROJECT, RETIRED_QUERY)
        aged_live = self.write_note("ordinary_age", AGED_QUERY)
        legacy_live = self.write_note(m.UNIVERSAL_PROJECT, LEGACY_QUERY)
        self.forget_live_sources([legacy_live])
        legacy = self.flat / legacy_live.name
        legacy_bytes = legacy.read_bytes()
        aged_bytes = aged_live.read_bytes()
        with self.lease():
            self.assertEqual(m.archive_old_typed(days=30), 1)
        aged = self.flat / aged_live.name
        self.assertEqual(aged.read_bytes(), aged_bytes)
        with self.lease():
            self.assertEqual(index_sqlite.build(), 3)
        seed_rows = self.rows()
        self.assertTrue(all(any(row[0] == retired.stem for row in rows) for rows in seed_rows.values()))
        self.assertEqual(self.explicit(RETIRED_QUERY, m.UNIVERSAL_PROJECT), [retired.stem])
        self.assertEqual(self.universal(RETIRED_QUERY), [retired.stem])

        original = retired.read_bytes()
        result = principles.promote(apply=True)
        self.assertEqual(result["retired_stems"], [retired.stem])
        self.assertEqual(result["retired"], 1)
        self.assertFalse(retired.exists())
        self.assertEqual(set(m.load_embed_cache()), {aged.stem, legacy.stem})
        self.assertTrue(all(retired.stem not in {row[0] for row in rows} for rows in self.rows().values()))
        expected = self.retired_history / retired.name
        with self.subTest(surface="byte-preserved excluded source"):
            self.assertEqual(list(self.folder.rglob(retired.name)), [expected])
            self.assertEqual(expected.read_bytes(), original)

        for rebuild in (False, True):
            embeds = []

            def fixed_embedding(text, *, project, **kwargs):
                embeds.append((project, text))
                return [1.0, 0.0]

            with self.lease(), patch.object(m, "embed_text", side_effect=fixed_embedding):
                embed_index._run_embed(rebuild=rebuild)

            cache = m.load_embed_cache()
            rows = self.rows()
            print(f"rebuild={rebuild} embed_projects={[p for p, _ in embeds]} "
                  f"cache_keys={sorted(cache)} sql_keys={sorted(row[0] for row in rows['notes'])}", flush=True)
            with self.subTest(rebuild=rebuild, surface="embedding inputs"):
                self.assertCountEqual(embeds, [
                    ("ordinary_age", AGED_QUERY + "\n" + AGED_QUERY + " review checklist."),
                    (m.UNIVERSAL_PROJECT, LEGACY_QUERY + "\n" + LEGACY_QUERY + " review checklist."),
                ])
            with self.subTest(rebuild=rebuild, surface="cache and SQLite projections"):
                self.assertEqual(set(cache), {aged.stem, legacy.stem})
                self.assertTrue(cache[aged.stem]["archived"] and cache[legacy.stem]["archived"])
                self.assertTrue(m.scale_index_ready())
                self.assertEqual({row[0] for row in rows["notes"]}, {aged.stem, legacy.stem})
                self.assertEqual({row[0] for row in rows["notes_fts"]}, {aged.stem, legacy.stem})
                self.assertTrue(all(retired.stem not in {row[0] for row in table} for table in rows.values()))
            with self.subTest(rebuild=rebuild, surface="positive and negative lookup"):
                self.assertEqual(self.explicit(AGED_QUERY, "ordinary_age"), [aged.stem])
                self.assertEqual(self.explicit(LEGACY_QUERY, m.UNIVERSAL_PROJECT), [legacy.stem])
                self.assertEqual(self.universal(LEGACY_QUERY), [legacy.stem])
                self.assertNotIn(retired.stem, self.explicit(RETIRED_QUERY, m.UNIVERSAL_PROJECT))
                self.assertEqual(self.universal(RETIRED_QUERY), [])
            self.assertEqual(aged.read_bytes(), aged_bytes)
            self.assertEqual(legacy.read_bytes(), legacy_bytes)
            with self.subTest(rebuild=rebuild, surface="retired bytes unchanged"):
                self.assertTrue(expected.is_file())
                self.assertEqual(expected.read_bytes(), original)

    def test_same_day_repromotion_needs_two_new_sources_and_keeps_one_new_identity(self):
        day = FIXTURE_NOW.date().isoformat()
        before_sources = [self.write_note(p, "Support for rule", day, rule=RULE, index=False)
                          for p in ("project_a", "project_b")]
        with patch.object(m, "embed_text", return_value=[1.0, 0.0]):
            first = principles.promote(apply=True)
            self.assertEqual((first["promoted"], first["refused"]), (1, 0))
            old_stem = first["results"][0]["stem"]
            old = self.folder / f"{old_stem}.md"
            old_bytes = old.read_bytes()
            self.assertEqual(set(m._read_frontmatter_file(old)["sources"]), {p.stem for p in before_sources})
            self.assertEqual(self.universal(RULE), [old_stem])
            self.assertTrue(old_stem.startswith(day + "-"))
            self.forget_live_sources(before_sources)
            self.assertEqual(principles.promote(apply=True)["retired_stems"], [old_stem])
            archived_paths = list(self.folder.rglob(old.name))
            self.assertEqual(len(archived_paths), 1)
            archived = archived_paths[0]
            self.assertEqual(archived.read_bytes(), old_bytes)

            c = self.write_note("project_c", "New support for rule", day, rule=RULE, index=False)
            single = principles.promote(apply=True)
            self.assertEqual(single["promoted"], 0)
            self.assertEqual(self.live_universals(), set())
            self.assertEqual(self.universal(RULE), [])
            d = self.write_note("project_d", "New support for rule", day, rule=RULE, index=False)
            again = principles.promote(apply=True)
            self.assertEqual((again["promoted"], again["refused"]), (1, 0))
            new_stem = again["results"][0]["stem"]
            refresh = principles.promote(apply=True)

        self.assertEqual((refresh["promoted"], refresh["refreshed"]), (0, 1))
        self.assertEqual(refresh["results"][0]["stem"], new_stem)
        self.assertEqual(self.live_universals(), {new_stem})
        self.assertEqual(archived.read_bytes(), old_bytes)
        self.assertEqual(self.universal(RULE), [new_stem])
        self.assertEqual(set(m.load_embed_cache()), {new_stem})
        self.assertEqual({row[0] for row in self.rows(("notes",))["notes"]}, {new_stem})
        fields = m._read_frontmatter_file(self.folder / f"{new_stem}.md")
        self.assertEqual(set(fields["sources"]), {c.stem, d.stem})
        print(f"same-day retirement stem={old_stem} renewed={new_stem} "
              f"refreshed={refresh['results'][0]['stem']}", flush=True)
        self.assertNotEqual(new_stem, old_stem, "Repromotion reused the retired canonical stem")
        self.assertEqual(fields["sibling_of"], old_stem)
        self.assertEqual(archived, self.retired_history / old.name)

    def test_retirement_collision_keeps_both_original_payloads(self):
        current = self.write_note(m.UNIVERSAL_PROJECT, RETIRED_QUERY)
        original = current.read_bytes()
        self.retired_history.mkdir(parents=True)
        occupied = self.retired_history / current.name
        earlier = b"Preserved historical copy with different source evidence.\n"
        occupied.write_bytes(earlier)
        result = principles.promote(apply=True)
        self.assertEqual(result["retired_stems"], [current.stem])
        self.assertFalse(current.exists())
        self.assertEqual(occupied.read_bytes(), earlier)
        others = set(self.retired_history.glob("*.md")) - {occupied}
        self.assertEqual(len(others), 1, "New retirement must stay beside the existing excluded history")
        self.assertEqual(others.pop().read_bytes(), original)
        self.assertNotIn(current.stem, m.load_embed_cache())
        self.assertEqual(self.universal(RETIRED_QUERY), [])

    def test_failed_rename_does_not_report_successful_retirement(self):
        current = self.write_note(m.UNIVERSAL_PROJECT, RETIRED_QUERY)
        original = current.read_bytes()
        cache_before = dict(m.load_embed_cache())
        rows_before = self.rows()
        attempts = []
        replace = m.os.replace
        refusal = "F10 fixture denied the source rename"

        def denied(source, destination):
            if Path(source) == current:
                attempts.append((Path(destination), m.holds_lock()))
                raise PermissionError(refusal)
            return replace(source, destination)

        with (patch.object(m.os, "replace", side_effect=denied),
              patch.object(m, "log", wraps=m.log) as log):
            result = principles.promote(apply=True)
        self.assertTrue(any(current.name in call.args[0] and refusal in call.args[0]
                            for call in log.call_args_list), "The rename failure must be diagnosed")
        self.assertEqual(len(attempts), 1)
        self.assertTrue(attempts[0][1])
        self.assertEqual(current.read_bytes(), original)
        self.assertEqual(m.load_embed_cache(), cache_before)
        self.assertEqual(self.rows(), rows_before)
        self.assertFalse(m._lock_file().exists())
        self.assertEqual((result["retired"], result["retired_stems"]), (0, []),
                         "A denied source rename is not a successful retirement")

    def test_exhausted_archive_names_leave_source_and_existing_history_unchanged(self):
        current = self.write_note(m.UNIVERSAL_PROJECT, RETIRED_QUERY)
        original = current.read_bytes()
        cache_before = dict(m.load_embed_cache())
        rows_before = self.rows()
        self.retired_history.mkdir(parents=True)
        names = [current.name] + [f"{current.stem}-{number}.md" for number in range(2, 100)]
        histories = {name: f"Preserved historical payload {position}.\n".encode("utf-8")
                     for position, name in enumerate(names, 1)}
        for name, payload in histories.items():
            (self.retired_history / name).write_bytes(payload)

        with patch.object(m, "log", wraps=m.log) as log:
            result = principles.promote(apply=True)

        self.assertEqual({p.name: p.read_bytes() for p in self.retired_history.glob("*.md")}, histories)
        self.assertFalse(m._lock_file().exists())
        self.assertTrue(current.is_file(), "Exhausted retirement destinations must leave the source in place")
        self.assertEqual(current.read_bytes(), original)
        self.assertEqual(m.load_embed_cache(), cache_before)
        self.assertEqual(self.rows(), rows_before)
        self.assertEqual((result["retired"], result["retired_stems"]), (0, []))
        self.assertTrue(any(current.name in call.args[0] and "retire failed" in call.args[0].lower()
                            for call in log.call_args_list), "Exhausted retirement destinations must be diagnosed")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(RetirementRebuild)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not (result.wasSuccessful() and result.testsRun == 5 and not result.skipped))
