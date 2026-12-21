"""Prove write-side dedup reuses only a valid persisted input vector."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import sys
from unittest import TestCase, TestLoader, TextTestRunner
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(path for path in HERE.parents if (path / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before product imports
import _test_record_embedding_reuse as provider_fixture  # noqa: E402
from nevertwice import api, index_sqlite, memory_hook as engine  # noqa: E402


DAY = date.today().isoformat()
PROJECT = "pump_recovery"
TITLE = "Reliable pump recovery"
DESCRIPTION = "Restart only after a clean ledger."
PREVENTION = "Keep the gate closed while checks run."
SID = "pump-same-sid"
SESSION_STEM = "canonical-pump-session"
TRANSCRIPT = f"User: Remember this project decision. {DESCRIPTION} {PREVENTION}\nAssistant: Recorded."
INPUT = f"{TITLE}\n{DESCRIPTION}\n{PREVENTION}"
MODEL = "reuse-fixture-v1"
OLLAMA_URL = "http://127.0.0.1:11434/api/embed"
CLOUD_URL = "http://127.0.0.1:9/fixture"
STEM = f"{DAY}-{PROJECT}-decision-reliable-pump-recovery"
PERSISTED = [1.0, 0.0]
FRESH = [0.0, 1.0]


def input_proof(*, text=INPUT, provider="ollama", model=MODEL, project=PROJECT, kind=None, endpoint=OLLAMA_URL):
    identity = ("record-embedding-v1", provider, model, project, kind, endpoint, text)
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def blocked_socket(event, args):
    if event.startswith("socket."):
        raise AssertionError(f"Unexpected network access: {event}")


class WriteDedupReuse(TestCase):
    def setUp(self):
        self.provider = provider_fixture.RecordReuse()
        self.addCleanup(self.provider.doCleanups)
        self.provider.setUp()
        self.vault = self.provider.vault
        self.folder = self.vault / "Decisions"
        self.folder.mkdir()
        self.stack = self.provider.stack
        self.stack.enter_context(patch.multiple(
            engine, WRITE_DEDUP_SIM=0.8, WRITE_DEDUP_MODE="cosine", WRITE_DEDUP_MAX_RETIRE=3,
            OLLAMA_EMBED_URL=OLLAMA_URL, LOCAL_ONLY_PROJECTS=set(), _NDUP_MEMO=[None, None],
            _NDUP_PENDING=[], _NDUP_LAST_VEC=[None]))
        self.stack.enter_context(patch.dict("os.environ", {"NEVERTWICE_EXTRACT_MODE": "code"}))
        self.stack.enter_context(patch.object(engine, "llm_available", return_value=True))
        self.stack.enter_context(patch.object(engine, "generate_json", side_effect=self.extraction))
        self.requests = self.provider.requests

    @staticmethod
    def extraction(*args, **kwargs):
        return {"project": PROJECT, "project_relevant": True, "session_summary": TITLE,
                "decisions": [{"title": TITLE, "description": DESCRIPTION, "prevention": PREVENTION}],
                "patterns": [], "mistakes": [], "context_update": "", "tags": []}

    @contextmanager
    def lease(self):
        self.assertTrue(engine.acquire_lock(timeout_s=3))
        try:
            yield
        finally:
            engine.release_lock()

    def cold(self):
        self.provider.cold_provider_memo()
        engine._forget_memo()
        engine._NDUP_MEMO[:] = [None, None]
        engine._NDUP_PENDING.clear()
        engine._NDUP_LAST_VEC[0] = [-1.0, 0.0]

    def write(self, *, session=SESSION_STEM, description=DESCRIPTION):
        with self.lease():
            return engine.write_typed_note("Decisions", {"title": TITLE, "description": description,
                    "prevention": PREVENTION}, PROJECT, DAY, [], "decision", session_stem_=session)

    def capture(self):
        return api.capture_session(TRANSCRIPT, project=PROJECT, date=DAY, session_id=SID,
                                   agent="codex", cwd=str(self.vault))

    def seed_target(self):
        with patch.object(engine, "WRITE_DEDUP_SIM", 0):
            self.assertEqual(self.write(), STEM)
        with self.lease():
            self.assertTrue(engine.update_embeddings([(STEM, "decision", PROJECT, TITLE, DESCRIPTION, PREVENTION)]))
        record = deepcopy(engine.load_embed_cache()[STEM])
        self.assertEqual(record["embedding_input_sha256"], input_proof())
        self.assertEqual(record["vec"], PERSISTED)
        return record

    def peer(self, slug, *, title=TITLE, description=DESCRIPTION, prevention=PREVENTION, vec=PERSISTED):
        stem = f"{DAY}-{PROJECT}-decision-{slug}"
        fields = {"project": PROJECT, "date": DAY, "type": "decision", "session": slug + "-session"}
        markdown = f"{engine.fm_block(fields)}\n\n# {title}\n\n{description}\n\n**Prevention:** {prevention}\n"
        path = self.folder / (stem + ".md")
        path.write_bytes(markdown.encode("utf-8"))
        row = {"stem": stem, "project": PROJECT, "ntype": "decision", "title": title,
               "desc": description, "prevention": prevention, "entities": [], "vec": vec}
        return path, row

    def publish_cache(self, records, **kwargs):
        with self.lease():
            self.assertTrue(engine.save_embed_cache(records, **kwargs))

    def test_same_sid_capture_retries_before_sql_and_ack_without_a_second_embedding_post(self):
        with patch.object(engine, "sync_scale_index", return_value=False):
            with self.assertRaises(engine.CacheWriteUnavailable):
                self.capture()
        self.assertEqual(len(self.requests), 1)
        self.assertNotIn(SID, engine.load_processed())
        self.assertFalse(engine._lock_file().exists())
        note = self.folder / (STEM + ".md")
        self.assertTrue(note.is_file())
        sessions = list((self.vault / "Sessions").glob("*.md"))
        self.assertEqual(len(sessions), 1)
        session = sessions[0]
        before_note = engine._read_frontmatter(note.read_text(encoding="utf-8"))
        before_session = session.read_bytes()
        before_record = deepcopy(engine.load_embed_cache()[STEM])
        self.assertEqual(before_record["embedding_input_sha256"], input_proof())

        self.cold()
        self.provider.vector = PERSISTED
        engine.generate_json.reset_mock()
        self.assertTrue(self.capture()["stored"])
        engine.generate_json.assert_called_once()
        self.assertEqual(list(self.folder.glob("*.md")), [note])
        self.assertEqual(list((self.vault / "Sessions").glob("*.md")), [session])
        self.assertEqual(session.read_bytes(), before_session)
        after_note = engine._read_frontmatter(note.read_text(encoding="utf-8"))
        self.assertEqual(after_note[1], before_note[1])
        self.assertEqual(after_note[0]["session"], before_note[0]["session"])
        self.assertEqual(set(engine.load_processed()), {SID})
        self.assertFalse(engine._lock_file().exists())
        after_cache = engine.load_embed_cache()
        self.assertEqual(set(after_cache), {STEM})
        self.assertEqual(after_cache[STEM]["embedding_input_sha256"], before_record["embedding_input_sha256"])
        self.assertEqual(after_cache[STEM]["vec"], PERSISTED)
        rows = dict(index_sqlite.iter_candidates(PROJECT))
        self.assertEqual(set(rows), {STEM})
        self.assertEqual((rows[STEM]["desc"], rows[STEM]["prevention"], rows[STEM]["vec"]),
                         (DESCRIPTION, PREVENTION, PERSISTED))
        self.assertEqual(len(self.requests), 0, "same-SID retry still made a dedup embedding POST")

    def test_ranked_and_pending_candidates_keep_order_threshold_and_lossless_decisions(self):
        target = self.seed_target()
        alias, a = self.peer("alias-copy", vec=[0.8, 0.6])
        independent, b = self.peer("different-procedure", prevention="Leave the gate open.", vec=[0.8, 0.6])
        below, c = self.peer("low-score", title="Low-ranked report", vec=[0.6, 0.8])
        capped, d = self.peer("zz-fourth", title="Another procedure", vec=[0.8, 0.6])
        pending, p = self.peer("pending-work", title="Pending independent procedure")
        records = {STEM: target, **{item["stem"]: item for item in (d, b, c, a)}}
        self.publish_cache(records)
        protected = {path: path.read_bytes() for path in (independent, below, capped, pending)}
        self.cold()
        engine._NDUP_PENDING[:] = [p, deepcopy(b)]
        with patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as gate:
            self.assertEqual(self.write(), STEM)

        self.assertEqual([call.args[0] for call in gate.call_args_list], [pending, alias, independent])
        self.assertFalse(alias.exists())
        self.assertEqual(list(self.folder.rglob(alias.name)), [self.folder / "Superseded" / alias.name])
        self.assertEqual({path: path.read_bytes() for path in protected}, protected)
        note = self.folder / (STEM + ".md")
        fm, _ = engine._read_frontmatter(note.read_text(encoding="utf-8"))
        self.assertIn("alias-copy-session", fm["sources"])
        self.assertNotIn("different-procedure-session", fm["sources"])
        self.assertNotIn(STEM, fm["supersedes"])
        pending_after = {row["stem"]: row for row in engine._NDUP_PENDING}
        self.assertEqual(list(pending_after), [pending.stem, STEM])
        self.assertEqual(pending_after[STEM]["vec"], PERSISTED)
        self.assertIsNone(engine._NDUP_LAST_VEC[0])
        self.assertEqual(len(self.requests), 0, "the same dedup decision did extra embedding work")

    def test_twin_probability_still_filters_and_orders_candidates_with_reuse(self):
        target = self.seed_target()
        alias, a = self.peer("probable-alias", vec=[0.8, 0.6])
        independent, b = self.peer("strong-cosine", title="Independent case")
        below_probability, c = self.peer("low-probability", title="Below probability cutoff")
        below_cosine, d = self.peer("low-cosine", title="Below cosine prefilter", vec=[0.6, 0.8])
        self.publish_cache({STEM: target, **{item["stem"]: item for item in (b, a, c, d)}})
        before = {path: path.read_bytes() for path in (independent, below_probability, below_cosine)}
        self.cold()
        probabilities = {TITLE: 0.95, "Independent case": 0.86, "Below probability cutoff": 0.84}

        def classifier(sim, title, desc, entities, candidate_title, candidate_desc, candidate_entities):
            return probabilities[candidate_title]

        with (patch.multiple(engine, WRITE_DEDUP_MODE="twin", WRITE_DEDUP_PREFILTER=0.7,
                             WRITE_DEDUP_TWIN_P=0.85, _TWIN_SPACE=MODEL),
              patch.object(engine, "_twin_probability", side_effect=classifier) as probability,
              patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as lossless):
            self.assertEqual(self.write(), STEM)
        self.assertCountEqual([(call.args[0], call.args[4]) for call in probability.call_args_list],
                              [(1.0, "Independent case"), (0.8, TITLE), (1.0, "Below probability cutoff")])
        self.assertEqual([call.args[0] for call in lossless.call_args_list], [alias, independent])
        self.assertFalse(alias.exists())
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(engine._NDUP_PENDING[-1]["vec"], PERSISTED)
        self.assertEqual(len(self.requests), 0, "twin-mode dedup still made an embedding POST")

    def test_ineligible_record_or_proof_does_not_override_fresh_embedding(self):
        original = self.seed_target()
        peer, alternate = self.peer("secondary", title="A separate annotation")
        mutations = (
            ("missing-record", None),
            ("missing-proof", {"embedding_input_sha256": None}),
            ("malformed-proof", {"embedding_input_sha256": "unparseable"}),
            ("text", {"embedding_input_sha256": input_proof(text=INPUT + " Revised.")}),
            ("provider", {"embedding_input_sha256": input_proof(provider="openai", endpoint=CLOUD_URL)}),
            ("model", {"embedding_input_sha256": input_proof(model="earlier-fixture")}),
            ("endpoint", {"embedding_input_sha256": input_proof(endpoint="http://127.0.0.1:9/earlier")}),
            ("kind", {"embedding_input_sha256": input_proof(text="document-old: " + INPUT, kind="document")}),
            ("project-proof", {"embedding_input_sha256": input_proof(project="other_project")}),
            ("scope-field", {"project": "other_project"}),
            ("type-field", {"ntype": "pattern"}),
            ("title-field", {"title": "Candidate title changed outside publication"}),
            ("description-field", {"desc": "Candidate description changed outside publication."}),
            ("prevention-field", {"prevention": "Candidate prevention changed outside publication."}),
            ("invalid-type", {"vec": "invalid-vector"}),
            ("invalid-empty", {"vec": []}),
            ("invalid-zero", {"vec": [0.0, 0.0]}),
            ("invalid-bool", {"vec": [True, False]}),
            ("invalid-nan", {"vec": [float("nan"), 1.0]}),
            ("invalid-infinity", {"vec": [float("inf"), 1.0]}),
        )
        for name, mutation in mutations:
            with self.subTest(case=name):
                records = {peer.stem: alternate}
                if mutation is not None:
                    records[STEM] = original | mutation
                    if name == "missing-proof":
                        del records[STEM]["embedding_input_sha256"]
                self.publish_cache(records)
                self.cold()
                self.provider.vector = FRESH
                self.assertEqual(self.write(), STEM)
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(self.requests[0]["payload"]["input"], INPUT)
                self.assertEqual(engine._NDUP_PENDING[-1]["vec"], FRESH)
                self.assertIsNone(engine._NDUP_LAST_VEC[0])

    def test_same_sid_changed_suffix_preserves_full_rules_with_identical_effective_inputs(self):
        prefix = "Retain the documented pump ledger during audit. " * 45
        original = prefix + "Keep quarantined transactions until the approved start time."
        replacement = prefix + "Keep quarantined transactions until the audit closes."
        independent = prefix + "Keep quarantined transactions for the separate ledger."
        effective = (f"{TITLE}\n{original}\n{PREVENTION}")[:2000]
        self.assertEqual(effective, (f"{TITLE}\n{replacement}\n{PREVENTION}")[:2000])
        with patch.object(engine, "WRITE_DEDUP_SIM", 0):
            self.assertEqual(self.write(description=original), STEM)
        with self.lease():
            self.assertTrue(engine.update_embeddings([(STEM, "decision", PROJECT, TITLE, original, PREVENTION)]))
        prior = deepcopy(engine.load_embed_cache()[STEM])
        self.assertEqual(prior["embedding_input_sha256"], input_proof(text=effective))
        survivor, record = self.peer("independent-ledger", description=independent)
        self.publish_cache({STEM: prior, survivor.stem: record})
        survivor_bytes = survivor.read_bytes()
        note = self.folder / (STEM + ".md")
        old_body = engine._read_frontmatter(note.read_text(encoding="utf-8"))[1]
        self.cold()
        with patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as lossless:
            next_stem = self.write(description=replacement)
        self.assertEqual(next_stem, STEM + "-2")
        self.assertEqual([call.args[0] for call in lossless.call_args_list], [survivor])
        self.assertEqual(engine._read_frontmatter(note.read_text(encoding="utf-8"))[1], old_body)
        self.assertEqual(survivor.read_bytes(), survivor_bytes)
        next_note = self.folder / (next_stem + ".md")
        self.assertIn(replacement, next_note.read_text(encoding="utf-8"))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0]["payload"]["input"], effective)

    def test_incomplete_cache_does_not_authorize_reuse_and_foreign_space_still_abstains(self):
        saved = self.seed_target()
        primary = engine.EMBED_CACHE
        backup = primary.with_name(primary.name + ".bak")
        self.assertTrue(backup.is_file())
        self.assertEqual(json.loads(backup.read_bytes())[STEM]["embedding_input_sha256"],
                         saved["embedding_input_sha256"])
        primary.write_bytes(b'{"broken"')
        self.cold()
        self.assertFalse(engine._cache_generation_safe())
        self.provider.vector = FRESH
        self.assertEqual(self.write(), STEM)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(primary.read_bytes(), b'{"broken"')
        self.assertEqual(engine._NDUP_PENDING[-1]["vec"], FRESH)

        self.assertTrue(engine.save_embed_meta({"model": "ollama:foreign-fixture", "prefixed": False}))
        self.cold()
        self.assertEqual(self.write(), STEM)
        self.assertEqual(self.requests, [])
        self.assertEqual(engine._NDUP_PENDING, [])
        self.assertIsNone(engine._NDUP_LAST_VEC[0])

    def test_local_only_project_vetoes_cached_cloud_vector_and_semantic_retirement(self):
        saved = self.seed_target()
        alias, row = self.peer("cloud-alias")
        alias_bytes = alias.read_bytes()
        with patch.multiple(engine, EMBED_PROVIDER="openai", EMBED_MODEL=MODEL, EMBED_BASE_URL=CLOUD_URL,
                            LOCAL_ONLY_PROJECTS={PROJECT}):
            self.assertTrue(engine.save_embed_meta({"model": "openai:" + MODEL, "prefixed": False}))
            cloud_proof = input_proof(provider="openai", endpoint=CLOUD_URL)
            self.publish_cache({STEM: saved | {"embedding_input_sha256": cloud_proof}, alias.stem: row})
            self.cold()
            self.assertTrue(engine.embed_cache_usable())
            self.assertTrue(engine.is_local_only(PROJECT))
            with patch.object(engine, "_twin_retirement_lossless", wraps=engine._twin_retirement_lossless) as gate:
                self.assertEqual(self.write(), STEM)

        gate.assert_not_called()
        self.assertEqual(alias.read_bytes(), alias_bytes)
        self.assertEqual(self.requests, [])
        self.assertEqual(engine._NDUP_PENDING, [])
        self.assertIsNone(engine._NDUP_LAST_VEC[0])


if __name__ == "__main__":
    sys.addaudithook(blocked_socket)
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(WriteDedupReuse))
    raise SystemExit(0 if result.testsRun == 7 and result.wasSuccessful() and not result.skipped else 1)
