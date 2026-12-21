"""Offline rebuild from canonical Markdown/Episodes, isolated multi-host onboarding,
and FileGate multiprocess concurrency.

Hermetic and 100% offline: uses disposable temp vaults via make_sandbox and walls off
live host settings/profiles via _wall. No network, no LLM, no embedding model calls.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FIXTURES = HERE / "fixtures" / "hosts"
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
import _wall  # noqa: E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import (  # noqa: E402
    api,
    embed_index,
    hosts,
    mcp_server,
    memory_hook as m,
    store_version,
)

PROJECT = "m41_demo"


def _forbid_model(*args, **kwargs):
    raise AssertionError("offline path must not call LLM or embedding model")


def _offline_env(vault: Path, wall_tmp: Path) -> dict:
    env = _wall.walled(wall_tmp)
    env.update({
        "NEVERTWICE_HOME": str(vault),
        "NEVERTWICE_VAULT": str(vault),
        "NEVERTWICE_EXTRACT_MODE": "episodic",
        "NEVERTWICE_EPISODIC_INDEX": "1",
        "NEVERTWICE_CLOUD": "none",
        "CLAUDE_MEMORY_CLOUD": "none",
        "OLLAMA_URL": "http://127.0.0.1:1",
        "OLLAMA_TAGS_URL": "http://127.0.0.1:1",
        "OLLAMA_EMBED_URL": "http://127.0.0.1:1",
        "NEVERTWICE_TELEMETRY_READONLY": "1",
        "NEVERTWICE_XRERANK": "0",
        "PYTHONUTF8": "1",
    })
    return env


def _delete_derived(vault: Path) -> None:
    for pattern in (
        ".embeddings_cache.json*",
        ".embeddings_meta.json*",
        ".index.sqlite*",
        ".processed_sessions.json*",
        "Index.md",
    ):
        for p in vault.glob(pattern):
            if p.is_file():
                p.unlink()


class OfflineRebuildAndOnboarding(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        assert _wall.settings_unchanged(), (
            "the real ~/.claude/settings.json changed during this suite - see _wall.py"
        )

    def _seed_offline_vault(self, vault: Path) -> None:
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {
                "NEVERTWICE_EXTRACT_MODE": "episodic",
                "NEVERTWICE_EPISODIC_INDEX": "1",
                "NEVERTWICE_TELEMETRY_READONLY": "1",
            }))
            stack.enter_context(patch.object(m, "git_autocommit"))
            stack.enter_context(patch.object(m, "embedder_available", return_value=False))
            stack.enter_context(patch.object(m, "embed_text", side_effect=_forbid_model))
            stack.enter_context(patch.object(m, "generate_json", side_effect=_forbid_model))
            api.remember(
                "Avoid raw string SQL",
                description="Parameterize SQL queries to prevent injection errors.",
                type="mistake",
                project=PROJECT,
                prevention="Use placeholder bindings instead of string interpolation.",
                embed=False,
            )
            api.capture_session(
                "user: Initial therapy cadence is three sessions per month.\n"
                "assistant: You could also consider journaling between sessions.",
                project=PROJECT,
                session_id="m41-s1",
                date="2023-05-11",
                embed=False,
            )
            api.capture_session(
                "user: Updated therapy cadence is five sessions per month now.",
                project=PROJECT,
                session_id="m41-s2",
                date="2023-10-30",
                embed=False,
            )
        self.assertTrue(list((vault / "Mistakes").glob("*.md")))
        self.assertTrue(list((vault / "Episodes").glob("*.md")))

    def test_offline_embed_index_text_only_rebuilds_from_canonical_markdown_and_episodes(self):
        vault = make_sandbox(m, offline=True)
        self._seed_offline_vault(vault)

        # Remove every derived artifact and journal — only canonical Markdown remains.
        _delete_derived(vault)
        self.assertEqual(api.recall("therapy cadence", project=PROJECT, k=5, xrerank=False), [])

        with tempfile.TemporaryDirectory(prefix="nt_m41_wall_") as wt:
            env = _offline_env(vault, Path(wt))
            r = subprocess.run(
                [sys.executable, "-m", "nevertwice.embed_index", "--text-only"],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((vault / ".embeddings_cache.json").is_file())
        self.assertTrue((vault / ".index.sqlite").is_file())
        self.assertFalse((vault / ".embeddings_meta.json").exists(),
                         "--text-only must not stamp a fake vector model in .embeddings_meta.json")

        # Verify typed mistake, both dated episodes, evidence pack date index, and assistant flag.
        sql_hits = api.recall("parameterize SQL injection", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("Avoid raw string SQL" in h["title"] for h in sql_hits), repr(sql_hits))

        ep_hits = api.recall("therapy cadence sessions", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("three sessions" in h["description"] for h in ep_hits), repr(ep_hits))
        self.assertTrue(any("five sessions" in h["description"] for h in ep_hits), repr(ep_hits))
        pack = api.format_evidence_pack(ep_hits, max_chars=2200)
        self.assertIn("2023-05-11", pack)
        self.assertIn("2023-10-30", pack)
        self.assertLess(pack.index("2023-05-11"), pack.index("2023-10-30"))

        asst_hits = api.recall("what did the assistant suggest journaling",
                               project=PROJECT, k=5, xrerank=False)
        matched_asst = [h for h in asst_hits if "journaling" in h["description"]]
        self.assertTrue(matched_asst, repr(asst_hits))
        self.assertTrue(all(h["low_confidence"] is True for h in matched_asst))

        # Safety: plant a real vector; incremental --text-only keeps it, --rebuild refuses.
        cache = json.loads((vault / ".embeddings_cache.json").read_text(encoding="utf-8"))
        vec_stem = next(s for s in cache if s.startswith("episode-"))
        sentinel_vec = [0.25, 0.75]
        cache[vec_stem]["vec"] = sentinel_vec
        (vault / ".embeddings_cache.json").write_text(
            json.dumps(cache, ensure_ascii=False), encoding="utf-8"
        )
        with tempfile.TemporaryDirectory(prefix="nt_m41_wall2_") as wt2:
            env2 = _offline_env(vault, Path(wt2))
            inc = subprocess.run(
                [sys.executable, "-m", "nevertwice.embed_index", "--text-only"],
                cwd=str(ROOT), env=env2, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(inc.returncode, 0, inc.stdout + inc.stderr)
            after_inc = json.loads((vault / ".embeddings_cache.json").read_text(encoding="utf-8"))
            self.assertEqual(after_inc[vec_stem].get("vec"), sentinel_vec)

            refused = subprocess.run(
                [sys.executable, "-m", "nevertwice.embed_index", "--text-only", "--rebuild"],
                cwd=str(ROOT), env=env2, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(refused.returncode, 3, refused.stdout + refused.stderr)
            self.assertIn("Refusing --text-only --rebuild", refused.stderr)
            after_ref = json.loads((vault / ".embeddings_cache.json").read_text(encoding="utf-8"))
            self.assertEqual(after_ref[vec_stem].get("vec"), sentinel_vec)

    def test_store_version_rebuild_restores_cold_markdown_only_vault_offline(self):
        src = make_sandbox(m, offline=True)
        self._seed_offline_vault(src)

        cold = make_sandbox(m, offline=True)
        for folder in ("Patterns", "Mistakes", "Decisions", "Episodes"):
            sd = src / folder
            if sd.is_dir():
                dd = cold / folder
                dd.mkdir(parents=True, exist_ok=True)
                for p in sd.glob("*.md"):
                    shutil.copyfile(p, dd / p.name)

        self.assertFalse((cold / ".embeddings_cache.json").exists())
        self.assertFalse((cold / ".index.sqlite").exists())
        with patch.object(m, "embedder_available", side_effect=_forbid_model), \
                patch.object(m, "embed_text", side_effect=_forbid_model):
            res = store_version.rebuild(cold, dry_run=False, include_embeddings=False)
        self.assertTrue(res["ok"], res)
        self.assertTrue((cold / ".index.sqlite").is_file())
        self.assertTrue((cold / "Index.md").is_file())

        mistake_hits = api.recall("parameterize SQL injection", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("Avoid raw string SQL" in h["title"] for h in mistake_hits), repr(mistake_hits))
        ep_hits = api.recall("therapy cadence", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("five sessions" in h["description"] for h in ep_hits), repr(ep_hits))

    def test_store_version_rebuild_catches_corrupt_episode_on_cold_vault(self):
        vault = make_sandbox(m, offline=True)
        ep_dir = vault / "Episodes"
        ep_dir.mkdir(parents=True, exist_ok=True)
        (ep_dir / "bad.md").write_text("not valid episode frontmatter", encoding="utf-8")
        self.assertFalse((vault / ".embeddings_cache.json").exists())

        res = store_version.rebuild(vault, dry_run=False, include_embeddings=False)
        self.assertFalse(res["ok"], res)
        self.assertTrue(any("text-only cache FAILED" in r for r in res["rebuilt"]), res)
        self.assertFalse(m.holds_lock())

    def test_store_version_rebuild_indexes_archive_only_cold_vault(self):
        vault = make_sandbox(m, offline=True)
        arch = vault / "Mistakes" / "Archive"
        arch.mkdir(parents=True, exist_ok=True)
        (arch / f"2020-01-01-{PROJECT}-mistake-old.md").write_text(
            "---\n"
            f"project: {PROJECT}\n"
            "type: mistake\n"
            "title: Archived zircon mistake\n"
            "created: 2020-01-01\n"
            "---\n\n"
            "# Archived zircon mistake\n\n"
            "## Description\n\n"
            "Marker zircon-archive-881 was stored only in Archive.\n\n"
            "## Prevention\n\n"
            "Keep Archive indexed during cold rebuilds.\n",
            encoding="utf-8",
        )
        self.assertFalse((vault / ".embeddings_cache.json").exists())
        with patch.object(m, "embedder_available", side_effect=_forbid_model), \
                patch.object(m, "embed_text", side_effect=_forbid_model):
            res = store_version.rebuild(vault, dry_run=False, include_embeddings=False)
        self.assertTrue(res["ok"], res)
        self.assertTrue((vault / ".embeddings_cache.json").is_file())
        hits = api.recall("zircon archive", project=PROJECT, k=5, xrerank=False)
        self.assertTrue(any("zircon-archive-881" in h["description"] for h in hits), repr(hits))

    def test_isolated_onboarding_claude_code_codex_cursor_e2e(self):
        with tempfile.TemporaryDirectory(prefix="nt_m41_onboard_") as td:
            tmp = Path(td)
            vault = tmp / "store"
            env = _offline_env(vault, tmp)
            settings = Path(env["NEVERTWICE_CLAUDE_SETTINGS"])
            user_hook = {"type": "command", "command": "python /user/my_custom_hook.py"}
            settings.write_text(
                json.dumps({"hooks": {"PreToolUse": [{"hooks": [user_hook]}]}}),
                encoding="utf-8",
            )

            # 1) Claude Code: install -> verify wired + user hook intact -> SessionEnd -> search --pack -> uninstall.
            inst = subprocess.run(
                [sys.executable, str(ROOT / "install.py")],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=90,
            )
            self.assertEqual(inst.returncode, 0, inst.stdout + inst.stderr)
            self.assertTrue((vault / ".gitignore").is_file())
            with _wall.walled_in_process(tmp):
                cc = hosts.get("claude-code")
                status = cc.install_status()
                self.assertEqual(status["state"], "wired", status)
            data = json.loads(settings.read_text(encoding="utf-8"))
            self.assertEqual(set(data["hooks"]), {"SessionStart", "UserPromptSubmit",
                                                    "SessionEnd", "PreCompact", "PreToolUse"})
            pre_cmds = [h["command"] for g in data["hooks"]["PreToolUse"] for h in g["hooks"]]
            self.assertIn(user_hook["command"], pre_cmds)

            # Drive the real wired SessionEnd command through the shim.
            wired_cmd = data["hooks"]["SessionEnd"][0]["hooks"][0]["command"]
            payload = json.dumps({
                "hook_event_name": "SessionEnd",
                "session_id": "m41-cc-sess",
                "cwd": str(ROOT),
                "project": PROJECT,
                "transcript_text": "Conversation from 2026-09-12:\nuser: Switched cache lock to FileGate cobalt-77.",
            })
            hook_run = subprocess.run(
                wired_cmd, shell=True, cwd=str(tmp), env=env, input=payload,
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(hook_run.returncode, 0, hook_run.stdout + hook_run.stderr)
            self.assertTrue(list((vault / "Episodes").glob("*.md")),
                            f"SessionEnd wrote no Episodes/*.md: {hook_run.stdout}{hook_run.stderr}")

            srch = subprocess.run(
                [sys.executable, "-m", "nevertwice.memory_search",
                 "FileGate cobalt", PROJECT, "--pack", "--max-chars=600"],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertEqual(srch.returncode, 0, srch.stdout + srch.stderr)
            self.assertIn("[S1 |", srch.stdout)
            self.assertIn("cobalt-77", srch.stdout)

            uninst = subprocess.run(
                [sys.executable, str(ROOT / "install.py"), "--uninstall"],
                cwd=str(ROOT), env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=90,
            )
            self.assertEqual(uninst.returncode, 0, uninst.stdout + uninst.stderr)
            data_after = json.loads(settings.read_text(encoding="utf-8"))
            all_cmds = [h["command"] for groups in data_after.get("hooks", {}).values()
                        for g in groups for h in g["hooks"]]
            self.assertEqual(all_cmds, [user_hook["command"]])
            with _wall.walled_in_process(tmp):
                self.assertEqual(hosts.get("claude-code").install_status()["state"], "not_wired")

            # 2) Codex: discover -> incremental normalize -> offline episodic capture -> recall.
            codex_dir = tmp / "codex-home" / "sessions"
            codex_dir.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(FIXTURES / "codex.jsonl", codex_dir / "rollout.jsonl")
            with _wall.walled_in_process(tmp), \
                    patch.dict(os.environ, {"NEVERTWICE_EXTRACT_MODE": "episodic",
                                            "NEVERTWICE_EPISODIC_INDEX": "1",
                                            "NEVERTWICE_TELEMETRY_READONLY": "1"}):
                prev_vault = m.VAULT
                m._rebase_vault(vault)
                try:
                    codex = hosts.get("codex")
                    self.assertTrue(codex.discover())
                    self.assertEqual(codex.install_status()["state"], "not_wired")
                    first = codex.read()
                    self.assertTrue(first["events"])
                    self.assertNotIn("helpful coding agent", " ".join(e.get("prompt", "") for e in first["events"]))
                    self.assertEqual(codex.read(first["cursor"])["events"], [])
                    lines = [
                        f"{'user' if e['hook_event_name'] == 'UserPromptSubmit' else 'assistant'}: {e['prompt']}"
                        for e in first["events"]
                        if e["hook_event_name"] in ("UserPromptSubmit", "AssistantMessage")
                    ]
                    with patch.object(m, "git_autocommit"), \
                            patch.object(m, "embed_text", side_effect=_forbid_model):
                        cap = api.capture_session("\n".join(lines), project="codex_demo",
                                                  session_id="m41-codex", date="2026-09-13", embed=False)
                    self.assertTrue(cap["stored"])
                    chits = api.recall("invoice endpoint time out", project="codex_demo", k=5, xrerank=False)
                    self.assertTrue(any("invoice" in h["description"] for h in chits), repr(chits))

                    # 3) Cursor: unavailable without export -> export configured -> offline capture -> MCP pack.
                    cursor_unavail = hosts.get("cursor").install_status()
                    self.assertEqual(cursor_unavail["state"], "unavailable")
                    self.assertIn("vscdb", cursor_unavail["detail"])
                    self.assertIn("mcp", cursor_unavail["detail"].lower())

                    cur_dir = tmp / "cursor-export"
                    cur_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(FIXTURES / "cursor-export.json", cur_dir / "chat.json")
                    cursor = hosts.get("cursor")
                    self.assertEqual(cursor.install_status()["state"], "not_wired")
                    cur_events = cursor.read()["events"]
                    cur_lines = [
                        f"{'user' if e['hook_event_name'] == 'UserPromptSubmit' else 'assistant'}: {e['prompt']}"
                        for e in cur_events
                        if e["hook_event_name"] in ("UserPromptSubmit", "AssistantMessage")
                    ]
                    with patch.object(m, "git_autocommit"), \
                            patch.object(m, "embed_text", side_effect=_forbid_model):
                        ccap = api.capture_session("\n".join(cur_lines), project="cursor_demo",
                                                   session_id="m41-cursor", date="2026-09-14", embed=False)
                    self.assertTrue(ccap["stored"])
                    mcp_out, is_err = mcp_server._tool_memory_search({
                        "query": "invoice endpoint time out",
                        "project": "cursor_demo",
                        "k": 5,
                        "evidence_pack": True,
                    })
                    self.assertFalse(is_err, mcp_out)
                    self.assertIn("[S1 |", mcp_out)
                    self.assertIn("invoice", mcp_out)
                finally:
                    m._rebase_vault(prev_vault)

    def test_filegate_multiprocess_concurrency_preserves_all_captures(self):
        with tempfile.TemporaryDirectory(prefix="nt_m41_conc_") as td:
            tmp = Path(td)
            vault = tmp / "store"
            vault.mkdir(parents=True, exist_ok=True)
            env = _offline_env(vault, tmp)
            writer_code = (
                "import sys; from pathlib import Path; "
                "sys.path.insert(0, sys.argv[1]); "
                "from nevertwice import api, memory_hook as m; "
                "m._rebase_vault(Path(sys.argv[2])); "
                "idx = sys.argv[3]; "
                "res = api.capture_session(f'user: Concurrent worker marker amber-kite-{idx}.', "
                "project='conc_demo', session_id=f'm41-w-{idx}', date='2026-09-15', embed=False); "
                "assert res['stored'] is True, res"
            )
            reader_code = (
                "import sys; from pathlib import Path; "
                "sys.path.insert(0, sys.argv[1]); "
                "from nevertwice import api, memory_hook as m; "
                "m._rebase_vault(Path(sys.argv[2])); "
                "[api.recall('amber kite', project='conc_demo', k=5, xrerank=False) for _ in range(25)]"
            )
            procs = [
                subprocess.Popen(
                    [sys.executable, "-c", writer_code, str(ROOT), str(vault), str(i)],
                    cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace",
                )
                for i in range(4)
            ]
            reader = subprocess.Popen(
                [sys.executable, "-c", reader_code, str(ROOT), str(vault)],
                cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8", errors="replace",
            )
            for idx, p in enumerate(procs):
                out, err = p.communicate(timeout=90)
                self.assertEqual(p.returncode, 0, f"writer {idx} failed: {out}{err}")
            rout, rerr = reader.communicate(timeout=90)
            self.assertEqual(reader.returncode, 0, f"reader failed: {rout}{rerr}")

            self.assertFalse((vault / ".lock").exists(), ".lock must be released after concurrent writes")
            ep_text = "\n".join(p.read_text(encoding="utf-8") for p in (vault / "Episodes").glob("*.md"))
            for i in range(4):
                self.assertIn(f"amber-kite-{i}", ep_text)

            # Base JSON parses cleanly (no corruption), and full cache (base + journal) holds all 4 writes.
            raw_base = json.loads((vault / ".embeddings_cache.json").read_text(encoding="utf-8"))
            self.assertIsInstance(raw_base, dict)
            with _wall.walled_in_process(tmp):
                prev_vault = m.VAULT
                m._rebase_vault(vault)
                try:
                    full_cache = m.load_embed_cache()
                    self.assertGreaterEqual(len(full_cache), 4, repr(list(full_cache)))
                    hits = api.recall("amber kite", project="conc_demo", k=10, xrerank=False)
                    joined = "\n".join(h["description"] for h in hits)
                    for i in range(4):
                        self.assertIn(f"amber-kite-{i}", joined, repr(hits))
                finally:
                    m._rebase_vault(prev_vault)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
