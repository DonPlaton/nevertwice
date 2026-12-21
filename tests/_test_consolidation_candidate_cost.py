"""A180: preserve clustering outputs while avoiding unneeded similarity work."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import _env_guard  # noqa: F401 - isolate before importing the engine
from _sandbox import make_sandbox
from nevertwice import consolidate_memory as cm

m = cm.m
EXACT = "# Quartz checkpoint\n\nKeep a sealed journal before restarting the worker."


class ConsolidationCandidateCost(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="nw_a180_", offline=True)
        self.cache = {}
        for obj, name, value in (
            (cm, "SIM_THRESHOLD", 0.86),
            (m, "WRITE_DEDUP_MODE", "cosine"),
            (m, "WRITE_DEDUP_PREFILTER", 0.70),
            (m, "WRITE_DEDUP_TWIN_P", 0.90),
        ):
            setting = patch.object(obj, name, value)
            setting.start()
            self.addCleanup(setting.stop)

    def add_note(self, name, *, project="audit", day="2026-10-01", ntype="pattern",
                 text=EXACT, vector=(1.0, 0.0), recurrence=1, token="quartz",
                 frontmatter=None, footer=False, appendix="", raw=None):
        """Write a known source and let its cache projection intentionally differ."""
        stem = f"{day}-{project}-{ntype}-{name}"
        file = self.vault / m.TYPE_FOLDER[ntype] / f"{stem}.md"
        file.parent.mkdir(parents=True, exist_ok=True)
        fields = {"type": ntype, "project": project, "date": day}
        fields.update(frontmatter or {})
        if footer:
            text += f"\n\n**Project:** [[{project}]]\n**Date:** {day}"
            if fields.get("session"):
                text += f"\n**Session:** [[{fields['session']}]]"
        text += appendix
        if raw is None:
            raw = (m.fm_block(fields) + "\n\n" + text + "\n").encode("utf-8")
        if raw:
            file.write_bytes(raw)
        self.cache[stem] = {
            "project": project, "ntype": ntype, "title": token,
            "desc": "", "prevention": "", "vec": list(vector), "recurrence": recurrence,
        }
        return stem

    def sources(self):
        return {p.relative_to(self.vault): p.read_bytes() for p in self.vault.rglob("*")
                if p.is_file()}

    def clusters(self, exclude=None):
        before_sources, before_cache = self.sources(), deepcopy(self.cache)
        result = cm.find_clusters(self.cache, exclude=exclude)
        self.assertEqual(self.sources(), before_sources)
        self.assertEqual(self.cache, before_cache)
        return result

    def test_dense_independent_payloads_need_no_cosine(self):
        for i in range(16):
            self.add_note(f"worker-{i:02d}", text=f"{EXACT}\n\nRetain checksum revision {i}.")
        # Count real evaluations. The representative projections are identical,
        # but none of the persisted assertions is interchangeable with another.
        with patch.object(m, "cosine", wraps=m.cosine) as cosine:
            self.assertEqual(self.clusters(), [])
        self.assertEqual(cosine.call_count, 0, "Unequal source payloads reached cosine")

    def test_writer_metadata_scope_exclusion_and_order(self):
        z1 = self.add_note("anchor", project="zinc", day="2026-10-02", footer=True,
                           recurrence=8, frontmatter={"session": "zinc-checkpoint-session-a"})
        a1 = self.add_note("primary", project="amber", footer=True, recurrence=7)
        z2 = self.add_note("before", project="zinc", footer=True,
                           frontmatter={"session": "zinc-checkpoint-session-b"})
        z3 = self.add_note("later", project="zinc", footer=True)
        a2 = self.add_note("secondary", project="amber", footer=True)
        vetoed = self.add_note("vetoed", project="zinc", footer=True, recurrence=99)
        self.add_note("same-assertion", project="zinc", ntype="mistake", footer=True)
        self.assertEqual(self.clusters(exclude={vetoed}), [[z1, z2, z3], [a1, a2]])

    def test_equality_does_not_bypass_lexical_cosine_or_twin_rules(self):
        self.add_note("iris", project="disjoint", token="marigold")
        self.add_note("lily", project="disjoint", token="orchid")
        self.add_note("first", project="orthogonal", vector=(1.0, 0.0))
        self.add_note("second", project="orthogonal", vector=(0.0, 1.0))
        admitted = [
            self.add_note("first", project="twinaccepted", token="quartz copper"),
            self.add_note("second", project="twinaccepted", vector=(4.0, 3.0)),
        ]
        self.add_note("first", project="twindenied")
        self.add_note("second", project="twindenied", vector=(4.0, 3.0))
        self.add_note("first", project="belowprefilter", token="quartz copper")
        self.add_note("second", project="belowprefilter", vector=(3.0, 4.0))
        self.add_note("first", project="sourceconflict", token="quartz copper")
        self.add_note("second", project="sourceconflict", vector=(4.0, 3.0),
                      text=EXACT + "\n\nVerify a different checksum.")

        def calibrated_score(_similarity, a_title, _a_desc, _a_entities,
                             b_title, _b_desc, _b_entities):
            return 0.95 if "copper" in f"{a_title} {b_title}" else 0.85

        with (
            patch.object(m, "WRITE_DEDUP_MODE", "twin"),
            patch.object(m, "_twin_space_ok", return_value=True),
            patch.object(m, "_twin_probability", side_effect=calibrated_score),
        ):
            self.assertEqual(self.clusters(), [admitted])

    def test_source_admission_and_legacy_payloads(self):
        for project, source_fields in (
            ("pending", {"replacement_candidates": ["an-old-target"]}),
            ("wrongscope", {"project": "another"}),
            ("invalidscope", {"project": ["audit"]}),
        ):
            self.add_note("first", project=project)
            self.add_note("second", project=project, frontmatter=source_fields)
        for project, raw in (("missing", b""), ("unreadable", b"\xff\xfe\x81")):
            self.add_note("first", project=project)
            self.add_note("second", project=project, raw=raw)
        self.add_note("first", project="manual", footer=True,
                      appendix="\n\n## Operator appendix\n\nPreserve the extra verification.")
        self.add_note("second", project="manual", footer=True,
                      appendix="\n\n## Operator appendix\n\nPreserve a separate override.")
        legacy_body = b"# Original manual note\n\nVerify the archived journal.\n\nFollow the recorded rotation.\n"
        one = self.add_note("first", project="legacy", raw=legacy_body)
        two = self.add_note("second", project="legacy", raw=legacy_body)
        self.assertEqual(self.clusters(), [[one, two]])

    def test_disjoint_index_needs_no_candidate_source_reads(self):
        self.add_note("first", token="marigold")
        self.add_note("second", token="orchid")
        self.add_note("third", token="saffron")
        with patch.object(cm, "_note_payload_identity", wraps=cm._note_payload_identity) as read:
            self.assertEqual(self.clusters(), [])
        self.assertEqual(read.call_count, 0, "Disjoint projections triggered source reads")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ConsolidationCandidateCost)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 5 and not result.skipped else 1)
