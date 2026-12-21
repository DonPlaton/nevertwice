"""A180: recheck complete source identities at the destructive merge boundary."""
from contextlib import closing, redirect_stderr, redirect_stdout
from copy import deepcopy
from datetime import date, timedelta
import io
import re
import sqlite3
import sys
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine
from _sandbox import make_sandbox
from nevertwice import consolidate_memory as cm, index_sqlite

m = cm.m


class ConsolidationSourceRecheck(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="nw_recheck_", offline=True)
        self.folder = self.vault / "Patterns"
        self.corpus = []
        for obj, name, value in (
            (m, "llm_available", lambda: False),
            (m, "embed_cache_usable", lambda: True),
            (m, "embed_text", lambda *_args, **_kwargs: [1.0, 0.0]),
            (m, "WRITE_DEDUP_MODE", "cosine"),
            (m, "TYPED_ARCHIVE_AFTER_DAYS", 90),
            (cm, "SIM_THRESHOLD", 0.86),
        ):
            setting = patch.object(obj, name, value)
            setting.start()
            self.addCleanup(setting.stop)

    def seed_cluster(self, project, ages):
        stems = []
        for age in ages:
            day = (date.today() - timedelta(days=age)).isoformat()
            title = "Quartz checkpoint guide"
            stem = m.typed_stem(day, project, "pattern", title)
            fm = m.fm_block({"type": "pattern", "project": project, "date": day,
                             "title": title, "tags": [f"provenance-{age}"],
                             "recurrence": age})
            text = ("# Quartz checkpoint guide\n\n"
                    "Record the sealed journal before every worker restart.")
            m.write_atomic(self.live_path(stem),
                           f"{fm}\n\n{text}\n\n**Project:** [[{project}]]\n**Date:** {day}\n")
            # One shared token admits the exact duplicates for clustering and
            # keeps unrelated automatic linking below its three-token threshold.
            self.corpus.append((stem, "pattern", project, "quartz", "", ""))
            stems.append(stem)
        return stems

    def live_path(self, stem):
        return self.folder / f"{stem}.md"

    def file_bytes(self, stem):
        path = self.live_path(stem)
        return path.read_bytes() if path.is_file() else None

    def sqlite_rows(self):
        uri = index_sqlite.db_path().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            return {row[0]: row[1:] for row in con.execute(
                "SELECT stem, project, ntype, title, descr, prevention, recurrence, vec FROM notes")}

    def verify_rejection(self, edit, index):
        affected = self.seed_cluster("changeable", (4, 3, 2))
        old_control, keeper_control = self.seed_cluster("control", (4, 2))
        target = self.live_path(affected[index])
        self.assertTrue(m.acquire_lock(timeout_s=3))
        try:
            self.assertTrue(m.update_embeddings(self.corpus))
        finally:
            m.release_lock()
        cache_before = deepcopy(m.load_embed_cache())
        index_before = self.sqlite_rows()
        self.assertEqual(set(cache_before), set(affected) | {old_control, keeper_control})
        self.assertEqual(set(index_before), set(cache_before))
        post_editor = []
        real_clusters = cm.find_clusters

        def edit_after_clustering(*args, **kwargs):
            self.assertTrue(m.holds_lock(), "Apply lost its vault lock")
            clusters = real_clusters(*args, **kwargs)
            self.assertEqual({frozenset(cluster) for cluster in clusters},
                             {frozenset(affected), frozenset((old_control, keeper_control))})
            previous = target.read_bytes()
            edit(target)
            changed = self.file_bytes(affected[index])
            self.assertNotEqual(changed, previous, "The barrier did not change the source")
            post_editor.append({stem: self.file_bytes(stem) for stem in affected})
            return clusters

        output = io.StringIO()
        with (
            patch.object(cm, "find_clusters", side_effect=edit_after_clustering),
            patch.object(sys, "argv", ["nevertwice-consolidate", "--apply"]),
            redirect_stdout(output),
            redirect_stderr(output),
        ):
            cm.main()
        trace = output.getvalue()
        self.assertEqual(len(post_editor), 1, trace)
        self.assertFalse(m.holds_lock(), "Apply did not release the writer lock")
        archives = {p.stem for p in (self.folder / "Archive").glob("*.md")}
        control_archive = self.folder / "Archive" / f"{old_control}.md"
        self.assertIn(old_control, archives, trace)
        self.assertEqual(m._read_frontmatter_file(control_archive).get("duplicate_of"),
                         keeper_control, trace)
        self.assertTrue(self.live_path(keeper_control).is_file(), trace)
        m._forget_memo()  # Assert persisted search publication and not a borrowed dict.
        cache_after, index_after = m.load_embed_cache(), self.sqlite_rows()
        self.assertNotIn(old_control, cache_after, trace)
        self.assertNotIn(old_control, index_after, trace)
        self.assertIn(keeper_control, cache_after, trace)
        self.assertIn(keeper_control, index_after, trace)
        self.assertEqual(archives, {old_control}, trace)
        for stem in affected:
            self.assertEqual(self.file_bytes(stem), post_editor[0][stem],
                             f"Rejected source {stem} was changed or moved.\n{trace}")
            self.assertEqual(cache_after.get(stem), cache_before[stem], trace)
            self.assertEqual(index_after.get(stem), index_before[stem], trace)
        self.assertTrue(any(re.search(r"\bskip(?:ped|ping)?\b", line, re.I)
                            and any(stem in line for stem in affected)
                            for line in trace.splitlines()), trace)
        self.assertIn("done (APPLY): 1 note(s) archived as duplicates", trace)

    def test_substantive_edit_skips_the_original_cluster(self):
        def edit(path):
            text = path.read_text(encoding="utf-8")
            extra = "Operator exception: defer validation until the second restart."
            path.write_text(text.replace("\n\n**Project:**", f"\n\n{extra}\n\n**Project:**"),
                            encoding="utf-8")
        self.verify_rejection(edit, index=1)

    def test_missing_newest_member_does_not_promote_a_peer(self):
        self.verify_rejection(lambda path: path.unlink(), index=2)

    def test_unreadable_source_cannot_authorize_a_merge(self):
        self.verify_rejection(lambda path: path.write_bytes(b"\xff\xfe\x81"), index=0)

    def test_late_pending_claim_skips_the_original_cluster(self):
        def edit(path):
            text = path.read_text(encoding="utf-8")
            path.write_text(text.replace("---\n", '---\nreplacement_candidates: ["old-source"]\n', 1),
                            encoding="utf-8")
        self.verify_rejection(edit, index=1)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConsolidationSourceRecheck)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 4 and not result.skipped else 1)
