"""Store maintenance uses one real writer lease and keeps the live vector generation."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "nevertwice"), str(ROOT)]
import _env_guard  # noqa: E402,F401
import episodic_store  # noqa: E402
import index_sqlite as ix  # noqa: E402
import memory_hook as m  # noqa: E402
import sandbox_guard  # noqa: E402
import store_version as sv  # noqa: E402

PREFIX = "nwtest_maint_"
PRIMARY_STEM = "pattern-2026-01-14-audit-maintenance"
LEGACY_STEM = "episode-2025-02-03-legacy-0"
PRIMARY = {"ntype": "pattern", "project": "audit", "title": "Maintenance fixture",
           "desc": "The existing note.", "prevention": "", "vec": [1.0, 0.0]}
LEGACY = {"ntype": "pattern", "project": "audit", "title": "Legacy evidence",
          "desc": "[Date: 2025-02-03 | Speaker: user] Retain the exact journal-only evidence.",
          "prevention": "", "confidence": 0.9, "recurrence": 3, "resolved": True,
          "vec": [0.0, 1.0]}
OLD_CACHE = {PRIMARY_STEM: PRIMARY, LEGACY_STEM: LEGACY}
NEW_VECTOR = [0.6, 0.8]
VECTORS = (*sv.EXPENSIVE, ".embeddings_cache.json.bak", ".embeddings_meta.json.bak")
DERIVED = (*sv.REBUILDABLE, *VECTORS, ".index.sqlite-wal", ".index.sqlite-shm")
PRESERVED = (*sv.PRESERVED, f"Patterns/{PRIMARY_STEM}.md")


def bind(vault: Path) -> None:
    assert vault.name.startswith(PREFIX) and vault.is_dir()
    assert vault.is_relative_to(Path(tempfile.gettempdir()).resolve())
    m.PROJECTS_ROOT = vault / "transcripts"
    m._rebase_vault(vault)
    assert m.VAULT == vault and sv.m is m and ix.m is m
    sandbox_guard.verify_no_live_paths()


@contextmanager
def fixture():
    previous_vault, previous_projects = m.VAULT, m.PROJECTS_ROOT
    with tempfile.TemporaryDirectory(prefix=PREFIX) as directory:
        vault = Path(directory).resolve()
        bind(vault)
        try:
            assert m.acquire_lock(timeout_s=2), "fixture must own its writer lease"
            try:
                note = vault / PRESERVED[-1]
                note.parent.mkdir()
                note.write_text("# Maintenance fixture\n\n## Description\n\nThe existing note.\n",
                                encoding="utf-8")
                for name in sv.PRESERVED:
                    (vault / name).write_text('{"fixture": "preserve these bytes"}\n', encoding="utf-8")
                assert m.save_embed_cache({PRIMARY_STEM: PRIMARY})
                m.save_embed_meta({"model": m.embed_signature(), "prefixed": False, "fixture": "old generation"})
                assert m.save_embed_cache(OLD_CACHE.copy(), put={LEGACY_STEM: LEGACY})
                assert LEGACY_STEM not in json.loads(m.EMBED_CACHE.read_bytes())
                assert (vault / ".embeddings_cache.json.journal").stat().st_size > 0
                assert not (vault / "Episodes").exists()
                ix.build()
                (vault / "Index.md").write_text("An index requiring rebuild.\n", encoding="utf-8")
            finally:
                m.release_lock()
            yield vault
        finally:
            m.PROJECTS_ROOT = previous_projects
            m._rebase_vault(previous_vault)


def snapshot(vault: Path, names: tuple[str, ...]) -> dict:
    return {name: hashlib.sha256((vault / name).read_bytes()).hexdigest()
            if (vault / name).is_file() else None for name in names}


def deny_network(event, args):
    if event == "socket.connect":
        raise AssertionError("No network is allowed in this local regression")


def child(action: str, vault: Path) -> None:
    bind(vault)
    if action == "read":
        result = {"cache": m.load_embed_cache(), "meta": m.load_embed_meta(), "sqlite": ix.index_meta()}
    elif action == "probe":
        acquired = m.acquire_lock(timeout_s=0.05)
        try:
            result = {"acquired": acquired, "holds_lock": m.holds_lock()}
        finally:
            if acquired:
                m.release_lock()
    else:
        assert action in ("contend-with-embeddings", "contend-without-embeddings")
        include_embeddings = action == "contend-with-embeddings"
        acquire = m.acquire_lock
        with patch.object(m, "acquire_lock", side_effect=lambda *a, **kw: acquire(timeout_s=0.05)) as lease, \
                patch.object(m, "embedder_available", return_value=True) as available, \
                patch.object(m, "embed_text", side_effect=AssertionError("Unexpected embedding")) as embed:
            outcome = sv.rebuild(vault, dry_run=False, include_embeddings=include_embeddings)
        result = {"ok": outcome["ok"], "lease_attempts": lease.call_count,
                  "available_calls": available.call_count, "embed_calls": embed.call_count}
    print("REBUILD_RESULT " + json.dumps(result), flush=True)


class RebuildMaintenance(unittest.TestCase):
    def call_child(self, action: str, vault: Path) -> dict:
        command = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
                   "--child", action, str(vault)]
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", check=False, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lines = [line.removeprefix("REBUILD_RESULT ") for line in result.stdout.splitlines()
                 if line.startswith("REBUILD_RESULT ")]
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return json.loads(lines[0])

    def assert_released(self, vault: Path) -> None:
        self.assertFalse(m.holds_lock())
        self.assertEqual(self.call_child("probe", vault), {"acquired": True, "holds_lock": True})

    def test_busy_writer_cannot_change_any_derived_artifact(self):
        for action in ("contend-with-embeddings", "contend-without-embeddings"):
            with self.subTest(action=action), fixture() as vault:
                before = snapshot(vault, DERIVED + PRESERVED)
                self.assertTrue(m.acquire_lock(timeout_s=2))
                try:
                    prior = self.call_child("read", vault)
                    self.assertEqual(prior["cache"], OLD_CACHE)
                    outcome = self.call_child(action, vault)
                    self.assertTrue(m.holds_lock(), "contender must leave the other process's lease owned")
                    observed = self.call_child("read", vault)
                    violations = {
                        "false_success": outcome["ok"],
                        "no_real_lease_attempt": outcome["lease_attempts"] == 0,
                        "model_called": outcome["embed_calls"] > 0,
                        "unexpected_availability_check": action == "contend-without-embeddings"
                        and outcome["available_calls"] > 0,
                        "changed": [name for name, value in snapshot(vault, DERIVED + PRESERVED).items()
                                    if before[name] != value],
                        "lost_cached_entries": sorted(set(prior["cache"]) - set(observed["cache"])),
                        "fresh_generation_changed": observed != prior,
                    }
                    self.assertFalse(any(violations.values()), violations)
                finally:
                    m.release_lock()

    def test_actual_builds_execute_while_holding_writer_lease(self):
        for include_embeddings in (False, True):
            with self.subTest(include_embeddings=include_embeddings), fixture() as vault:
                real_lexical, real_sqlite = m.rebuild_index, ix.build
                observations = []

                def observe(kind, call):
                    def run(*args, **kwargs):
                        observations.append((kind, m.holds_lock()))
                        return call(*args, **kwargs)
                    return run

                with patch.object(m, "rebuild_index", side_effect=observe("lexical", real_lexical)), \
                        patch.object(ix, "build", side_effect=observe("sqlite", real_sqlite)), \
                        patch.object(m, "embedder_available", return_value=True) as available, \
                        patch.object(m, "embed_text", side_effect=observe("embedding", lambda *a, **kw: NEW_VECTOR)) as embed:
                    outcome = sv.rebuild(vault, dry_run=False, include_embeddings=include_embeddings)
                self.assert_released(vault)
                self.assertTrue(outcome["ok"], outcome)
                self.assertIn("# Claude Memory Vault - Index", (vault / "Index.md").read_text(encoding="utf-8"))
                self.assertTrue(ix.index_meta())
                if include_embeddings:
                    self.assertGreater(embed.call_count, 0)
                else:
                    embed.assert_not_called()
                    available.assert_not_called()
                self.assertTrue({"lexical", "sqlite"} <= {kind for kind, _ in observations}, observations)
                self.assertTrue(all(held for _, held in observations), observations)

    def test_dry_run_and_missing_embedder_refuse_mutation(self):
        with fixture() as vault:
            before = snapshot(vault, DERIVED + PRESERVED)
            acquire = m.acquire_lock
            with patch.object(m, "acquire_lock", side_effect=lambda *a, **kw: acquire(timeout_s=0.05)) as lease, \
                    patch.object(m, "embedder_available", return_value=True) as available, \
                    patch.object(m, "embed_text", side_effect=AssertionError("Unexpected embedding")) as embed:
                for include_embeddings in (False, True):
                    plan = sv.rebuild(vault, dry_run=True, include_embeddings=include_embeddings)
                    self.assertTrue(plan["ok"] and plan["dry_run"], plan)
                    self.assertEqual(set(plan["would_rebuild"]), set(sv.REBUILDABLE))
                available.return_value = False
                for dry_run in (False, True):
                    refused = sv.rebuild(vault, dry_run=dry_run, include_embeddings=True)
                    self.assertFalse(refused["ok"], refused)
                    self.assertEqual(refused["dry_run"], dry_run)
                    self.assertEqual(refused["removed"], [])
                    self.assertEqual(set(refused["skipped"]["artifacts"]), set(sv.EXPENSIVE))
                lease.assert_not_called()
                embed.assert_not_called()
            self.assertEqual(snapshot(vault, DERIVED + PRESERVED), before)

    def test_success_exports_and_reembeds_journal_only_legacy_episode(self):
        with fixture() as vault:
            self.assertEqual(self.call_child("read", vault)["cache"], OLD_CACHE)
            canonical_before = snapshot(vault, PRESERVED)
            with patch.object(m, "embedder_available", return_value=True), \
                    patch.object(m, "embed_text", return_value=NEW_VECTOR) as embed:
                outcome = sv.rebuild(vault, dry_run=False, include_embeddings=True)
            self.assert_released(vault)
            self.assertTrue(outcome["ok"], outcome)
            self.assertEqual(snapshot(vault, PRESERVED), canonical_before)
            exported = episodic_store.load(vault).get(LEGACY_STEM)
            self.assertIsNotNone(exported, "The acknowledged journal-only episode was never exported")
            expected = {k: v for k, v in LEGACY.items() if k != "vec"}
            self.assertEqual({key: exported[key] for key in expected}, expected)
            self.assertIn(LEGACY["desc"], (vault / exported["episode_source"]).read_text(encoding="utf-8"))
            self.assertTrue(any(LEGACY["desc"] in call.args[0] for call in embed.call_args_list))
            self.assertEqual(self.call_child("read", vault)["cache"][LEGACY_STEM],
                             {**exported, "vec": NEW_VECTOR})

    def test_invalid_canonical_input_keeps_previous_vector_generation(self):
        with fixture() as vault:
            bad = vault / "Episodes" / "malformed.md"
            bad.parent.mkdir()
            bad.write_text("---\nschema: 999\n---\nKeep the malformed evidence untouched.", encoding="utf-8")
            before = snapshot(vault, VECTORS + PRESERVED + ("Episodes/malformed.md",))
            previous = self.call_child("read", vault)
            with patch.object(m, "embedder_available", return_value=True), \
                    patch.object(m, "embed_text", side_effect=AssertionError("Invalid input must precede embedding")) as embed:
                result = sv.rebuild(vault, dry_run=False, include_embeddings=True)
            self.assert_released(vault)
            self.assertFalse(result["ok"], result)
            embed.assert_not_called()
            self.assert_generation(vault, previous, before)

    def test_embedding_abort_keeps_previous_vector_generation(self):
        with fixture() as vault:
            before = snapshot(vault, VECTORS + PRESERVED)
            previous = self.call_child("read", vault)
            with patch.object(m, "embedder_available", return_value=True), \
                    patch.object(m, "embed_text", return_value=None) as embed:
                with self.assertRaises(SystemExit) as aborted:
                    sv.rebuild(vault, dry_run=False, include_embeddings=True)
            self.assert_released(vault)
            self.assertEqual(aborted.exception.code, 3)
            self.assertGreater(embed.call_count, 0)
            self.assert_generation(vault, previous, before)

    def assert_generation(self, vault: Path, previous: dict, before: dict) -> None:
        fresh = self.call_child("read", vault)
        checks = {
            "changed": [name for name, value in snapshot(vault, tuple(before)).items() if before[name] != value],
            "lost_cached_entries": sorted(set(previous["cache"]) - set(fresh["cache"])),
            "cache_changed": fresh["cache"] != previous["cache"],
            "meta_changed": fresh["meta"] != previous["meta"],
            "sqlite_vector_dim_changed": fresh["sqlite"].get("dim") != previous["sqlite"].get("dim"),
        }
        self.assertFalse(any(checks.values()), checks)


if __name__ == "__main__":
    sys.addaudithook(deny_network)
    if len(sys.argv) == 4 and sys.argv[1] == "--child":
        child(sys.argv[2], Path(sys.argv[3]).resolve())
    else:
        try:
            unittest.main(verbosity=2)
        except SystemExit as status:
            sys.exit(status.code)
