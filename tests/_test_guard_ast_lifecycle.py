"""V1.2: stdlib AST/token prefilter for PreToolUse guards, oracle-gated helped/hurt
lifecycle with reversible auto-demotion, and Gauntlet guard_exploits_v2 corpus.

Hermetic and offline: zero LLM calls, zero network, zero training.
"""
from __future__ import annotations

import json
import os
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(HERE), str(ROOT)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import api, guards, memory_hook as m  # noqa: E402

GAUNTLET_PATH = HERE / "data" / "guard_exploits_v2.json"
GUARD_BENCH_PATH = ROOT / "research" / "data" / "guard_bench_v1.json"


class GuardAstLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.dict(os.environ, {
            "NEVERTWICE_TELEMETRY_READONLY": "1",
        }))
        self.stack.enter_context(patch.object(m, "git_autocommit"))

    # ── 1. Token/AST prefilter ──────────────────────────────────────────────

    def test_token_ast_prefilter_suppresses_non_code_and_multiline_safe(self):
        from nevertwice import guard_ast  # noqa: F401

        pack = guards.universal_pack()
        # Add anti-pattern guards for open, requests, yaml, json.dumps, datetime, sql, cuda.
        extras = [
            ("open() without context manager", "open() leaked handle", "use with open(...)"),
            ("open() missing encoding", "open() missing encoding", "pass encoding='utf-8'"),
            ("requests without timeout", "requests.get missing timeout", "pass timeout="),
            ("yaml.load unsafe", "yaml.load without SafeLoader", "use yaml.safe_load"),
            ("json.dumps ensure_ascii", "json.dumps escaped Cyrillic", "use ensure_ascii=False"),
            ("naive datetime.now", "datetime.now() naive", "use datetime.now().astimezone()"),
            ("SQL f-string", "SQL built with f-string", "use parameterized query"),
            ("cuda left on cpu", "torch.device('cpu') bypassed cuda", "check cuda.is_available()"),
            ("mutable default argument", "mutable default list shared across calls", "use None default"),
        ]
        ledger = list(pack)
        for title, desc, prev in extras:
            g = guards.propose_from_mistake(
                {"stem": f"t-{title[:8]}", "project": None, "title": title, "desc": desc, "prevention": prev},
                use_llm=False,
            )
            self.assertIsNotNone(g, title)
            guards.register(ledger, g)

        # Must be silent (comments, strings, docstrings, defs/imports, multi-line safe calls, stdout JSON)
        negatives = [
            ("# never call eval(x)", "a.py"),
            ('msg = "do not use yaml.load(raw) or datetime.now()"', "a.py"),
            ('"""Example: pickle.loads(data) and shell=True"""', "a.py"),
            ("def open(path):\n    return path", "a.py"),
            ("from yaml import load", "a.py"),
            ("with (\n    open(path, encoding='utf-8')\n) as fh:\n    data = fh.read()", "a.py"),
            ("resp = requests.get(\n    url,\n    timeout=5,\n)", "a.py"),
            ("cfg = yaml.load(\n    raw,\n    Loader=yaml.SafeLoader,\n)", "a.py"),
            ("raw = json.dumps(\n    data,\n    ensure_ascii=False,\n)", "a.py"),
            ("print(json.dumps(payload))", "a.py"),
            # Partial unparseable snippet still suppresses comments/strings gracefully
            ("if cond:\n    # eval(x)\n    msg = 'yaml.load(raw)'", "a.py"),
        ]
        for snippet, path in negatives:
            hits = guards.check(snippet, path=path, tool="Edit", guards=ledger)
            self.assertEqual(hits, [], f"unexpected FP on {snippet!r}: {hits}")

        # Must still fire on genuine positives (including partial snippets)
        positives = [
            ("eval(user_input)", "a.py"),
            ("yaml.load(raw)", "a.py"),
            ("requests.get(url)", "a.py"),
            ("f = open(path)", "a.py"),
            ('cursor.execute(f"SELECT {x}")', "a.py"),
            ('device = torch.device("cpu")', "a.py"),
            ("now = datetime.now()", "a.py"),
            ("except:\n    pass", "a.py"),
            ("def f(a=[]):\n    return a", "a.py"),
            ("if cond:\n    eval(user_input)", "a.py"),
        ]
        for snippet, path in positives:
            hits = guards.check(snippet, path=path, tool="Edit", guards=ledger)
            self.assertTrue(hits, f"expected guard hit on {snippet!r}")

    def test_ast_and_tokenizer_edge_cases_f2_to_f18(self):
        ledger = list(guards.universal_pack())
        for title, desc, prev in [
            ("open() without context manager", "open() leaked handle", "use with open(...)"),
            ("open() missing encoding", "open() missing encoding", "pass encoding='utf-8'"),
            ("requests without timeout", "requests.get missing timeout", "pass timeout="),
            ("naive datetime.now", "datetime.now() naive", "use datetime.now().astimezone()"),
            ("acquire_lock without finally", "acquire_lock() without release in finally", "release in finally"),
            ("print token leaked", "print(token) leaked secret", "print only len(token)"),
            ("pip install venv", "pip install polluted global python", "use .venv/Scripts/python -m pip"),
            ("unchecked json status", "resp.json() without status check", "check status_code"),
        ]:
            g = guards.propose_from_mistake(
                {"stem": f"e-{title[:8]}", "project": None, "title": title, "desc": desc, "prevention": prev},
                use_llm=False,
            )
            self.assertIsNotNone(g, title)
            guards.register(ledger, g)

        # Must FIRE (comments, URLs, None kwargs, sibling calls, nested open, raise/yield from, f-string exprs).
        must_fire = [
            ("requests.get(url)  # TODO: timeout=5", "a.py", "Edit"),
            ('requests.get("https://example.com/api?timeout=5")', "a.py", "Edit"),
            ("requests.get(url, timeout=None)", "a.py", "Edit"),
            ("requests.get(a, timeout=5); requests.get(b)", "a.py", "Edit"),
            ("open(path, encoding=None)", "a.py", "Edit"),
            ("with open(a, encoding='utf-8') as f:\n    g = open(b, encoding='utf-8')", "a.py", "Edit"),
            ("with open(open(a).read(), encoding='utf-8') as f:\n    pass", "a.py", "Edit"),
            ("raise ValueError('bad') from eval(x)", "a.py", "Edit"),
            ("def gen():\n    yield from pickle.loads(x)", "a.py", "Edit"),
            ('s = f"val={eval(u)}"', "a.py", "Edit"),
            ("x = 1\f# eval(ignored)\neval(real)", "a.py", "Edit"),
            ("x = 1\u2028eval(real)", "a.py", "Edit"),
            ("ts = datetime.now().strftime('%Y-%m-%d %H:%M')", "a.py", "Edit"),
            ("acquire_lock()\nwith ctx:\n    work()", "a.py", "Edit"),
            ("print(api_key, len(other))", "a.py", "Edit"),
            ("pip install foo  # use venv later", None, "Bash"),
            ("data = resp.json()\n# status_code checked elsewhere", "a.py", "Edit"),
        ]
        for snippet, path, tool in must_fire:
            hits = guards.check(snippet, path=path, tool=tool, guards=ledger)
            self.assertTrue(hits, f"expected hit on {snippet!r}")

        # Must be SILENT (f-string prose, col-0 multiline string, date-only strftime, safe status_code).
        must_silence = [
            ('s = f"do not call eval(x) for {name}"', "a.py", "Edit"),
            ('msg = """\neval(user_input)\n"""', "a.py", "Edit"),
            ("today = datetime.now().strftime('%Y-%m-%d')", "a.py", "Edit"),
            ("if resp.status_code == 200:\n    data = resp.json()", "a.py", "Edit"),
            ("print(len(api_key))", "a.py", "Edit"),
            (".venv/Scripts/python.exe -m pip install foo", None, "Bash"),
        ]
        for snippet, path, tool in must_silence:
            hits = guards.check(snippet, path=path, tool=tool, guards=ledger)
            self.assertEqual(hits, [], f"unexpected FP on {snippet!r}: {hits}")

        # Deep nesting recursion guard (F10): never raises.
        deep = "(" * 500 + "eval(x)" + ")" * 500
        self.assertIsInstance(guards.check(deep, path="a.py", tool="Edit", guards=ledger), list)

    def test_unseen_project_generalization_and_bash_scope(self):
        # F6: Completely unseen project mistakes synthesize general guards with zero repo hardcodes.
        g_cli = guards.propose_from_mistake(
            {
                "stem": "acme-1", "project": "acme",
                "title": "destructive helm uninstall",
                "desc": "ran docker rmi on base image",
                "prevention": "Never run docker rmi / prune / stop on shared host",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_cli)
        # F7: Bash-scoped guard fires when tool=None and path=None, stays refused for Edit or path.
        self.assertTrue(guards.check("docker prune", project="acme", guards=[g_cli]))
        self.assertTrue(guards.check("docker rmi img", project="acme", tool="Bash", guards=[g_cli]))
        self.assertEqual(guards.check("docker rmi img", project="acme", tool="Edit", guards=[g_cli]), [])
        self.assertEqual(guards.check("docker rmi img", project="acme", path="a.py", guards=[g_cli]), [])

        g_rm = guards.propose_from_mistake(
            {
                "stem": "acme-2", "project": "acme",
                "title": "rm -rf backups dir",
                "desc": "rm -rf /var/backups wiped snapshots",
                "prevention": "Delete single snapshot files explicitly",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_rm)
        self.assertTrue(guards.check("rm -rf /var/backups", project="acme", tool="Bash", guards=[g_rm]))
        self.assertEqual(guards.check("ls /var/backups", project="acme", tool="Bash", guards=[g_rm]), [])

        g_br = guards.propose_from_mistake(
            {
                "stem": "acme-3", "project": "acme",
                "title": "pushed directly to main",
                "desc": "git push origin main skipped review",
                "prevention": "Open a pull request branch instead",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_br)
        self.assertTrue(guards.check("git checkout main", project="acme", tool="Bash", guards=[g_br]))
        self.assertEqual(guards.check("git checkout -b fix/tx", project="acme", tool="Bash", guards=[g_br]), [])

        g_tx = guards.propose_from_mistake(
            {
                "stem": "acme-4", "project": "acme",
                "title": "begin_tx() without finally cleanup",
                "desc": "begin_tx() left transaction open on exception",
                "prevention": "Always rollback in finally block",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_tx)
        self.assertTrue(guards.check("begin_tx()\nrun()", project="acme", path="db.py", tool="Edit", guards=[g_tx]))
        self.assertEqual(
            guards.check("begin_tx()\ntry:\n    run()\nfinally:\n    end_tx()", project="acme", path="db.py", tool="Edit", guards=[g_tx]),
            [],
        )

        g_env = guards.propose_from_mistake(
            {
                "stem": "acme-5", "project": "acme",
                "title": "AWS_ACCESS_KEY_ID without AWS_SECRET_ACCESS_KEY",
                "desc": "pinned AWS_ACCESS_KEY_ID alone broke signing",
                "prevention": "Set both or call auth_helpers.load_creds()",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_env)
        self.assertTrue(guards.check('os.environ["AWS_ACCESS_KEY_ID"] = "x"', project="acme", path="cfg.py", tool="Edit", guards=[g_env]))
        self.assertEqual(
            guards.check('os.environ["AWS_ACCESS_KEY_ID"] = "x"\nos.environ["AWS_SECRET_ACCESS_KEY"] = "y"', project="acme", path="cfg.py", tool="Edit", guards=[g_env]),
            [],
        )

        g_switch = guards.propose_from_mistake(
            {
                "stem": "acme-6", "project": "acme",
                "title": "icacls /grant mangled in MSYS",
                "desc": "icacls /grant failed under Git Bash",
                "prevention": "Use icacls //grant instead",
            },
            use_llm=False,
        )
        self.assertIsNotNone(g_switch)
        self.assertTrue(guards.check("icacls /grant foo", project="acme", tool="Bash", guards=[g_switch]))
        self.assertEqual(guards.check("icacls //grant foo", project="acme", tool="Bash", guards=[g_switch]), [])

    # ── 2. Gauntlet guard_exploits_v2 corpus ────────────────────────────────

    def test_gauntlet_corpus_coverage_gate_and_latency(self):
        data = json.loads(GAUNTLET_PATH.read_text(encoding="utf-8"))
        cases = data["cases"]
        self.assertGreaterEqual(len(cases), 70)

        # Verify every rule in _ANTIPATTERN_RULES and _UNIVERSAL_GUARDS has >=1 pos and >=1 neg.
        by_rule: dict[str, set[bool]] = {}
        for c in cases:
            by_rule.setdefault(c["rule_key"], set()).add(bool(c["expected_fire"]))
        for kws, _pat in guards._ANTIPATTERN_RULES:
            key = "|".join(kws)
            self.assertEqual(by_rule.get(key), {True, False}, f"missing pos/neg pair for rule {key}")
        for pat, _msg in guards._UNIVERSAL_GUARDS:
            key = f"univ:{pat}"
            self.assertEqual(by_rule.get(key), {True, False}, f"missing pos/neg pair for universal {key}")

        univ = guards.universal_pack()
        univ_by_pat = {g["pattern"]: g for g in univ}
        fp = neg_total = hn_fp = hn_total = gen_tp = gen_total = 0
        t_total = 0.0

        for c in cases:
            if c["rule_key"].startswith("univ:"):
                pat = c["rule_key"][len("univ:"):]
                g = univ_by_pat[pat]
            else:
                mk = c["mistake"]
                g = guards.propose_from_mistake(
                    {
                        "stem": c["id"], "project": None, "title": mk["title"],
                        "desc": mk["desc"], "prevention": mk["prevention"],
                    },
                    use_llm=False,
                )
            self.assertIsNotNone(g, f"failed to build guard for {c['id']}")
            t0 = time.perf_counter()
            hits = guards.check(c["text"], path=c.get("path"), tool=c.get("tool"), guards=[g])
            t_total += time.perf_counter() - t0
            fired = bool(hits)
            if c["expected_fire"]:
                if c["mistake"].get("family") == "generic":
                    gen_total += 1
                    gen_tp += int(fired)
                self.assertTrue(fired, f"FN on {c['id']}: {c['text']!r} pattern={g['pattern']!r}")
            else:
                neg_total += 1
                fp += int(fired)
                if c.get("hard_negative"):
                    hn_total += 1
                    hn_fp += int(fired)
                self.assertFalse(fired, f"FP on {c['id']}: {c['text']!r} pattern={g['pattern']!r}")

        fpr = fp / max(1, neg_total)
        hn_fpr = hn_fp / max(1, hn_total)
        gen_recall = gen_tp / max(1, gen_total)
        ms_per_call = (t_total * 1000.0) / max(1, len(cases))
        self.assertLessEqual(fpr, 0.025, f"FPR={fpr:.4f}")
        self.assertLessEqual(hn_fpr, 0.04, f"hard-neg FPR={hn_fpr:.4f}")
        self.assertGreaterEqual(gen_recall, 0.97, f"generic_recall={gen_recall:.4f}")
        self.assertLess(ms_per_call, 1.0, f"latency={ms_per_call:.3f} ms/call")

    # ── 3. Oracle-gated helped/hurt lifecycle & reversibility ───────────────

    def test_oracle_helped_hurt_auto_demotion_and_reversibility(self):
        g = guards.make_guard(r"yaml\.load\s*\(", "use yaml.safe_load", project="proj")
        self.assertIsNotNone(g)
        gid = g["id"]
        guards.save_guards([g])

        # Hurt (followed=True, tests_passed=False) -> immediate reversible auto-demotion to advisory-quiet.
        upd = api.guard_oracle_outcome(
            gid, tests_passed=False, followed=True, session_id="s1", reason="broke valid loader"
        )
        self.assertIsNotNone(upd)
        self.assertEqual(upd["hurt"], 1)
        self.assertEqual(upd["status"], "advisory-quiet")
        self.assertEqual(upd["prev_status"], "advisory")
        self.assertTrue(upd["oracle_history"])

        # F15: advisory-quiet stays visible across inbox, dashboard, and why_fired.
        from nevertwice import dashboard, inbox, why_fired
        ib = inbox.build()
        self.assertIn("advisory-quiet", ib["counts"])
        self.assertEqual(ib["counts"]["advisory-quiet"], 1)
        self.assertIn("advisory-quiet", inbox.render(ib).lower())
        self.assertIn("advisory-quiet", dashboard.build_html(project="proj"))
        self.assertIn("advisory-quiet -> retired", why_fired.explain(gid)["policy"]["demotion"])

        # Quiet guard is silent by default, still inspectable with include_quiet=True.
        self.assertEqual(guards.check("yaml.load(raw)", project="proj", path="a.py"), [])
        self.assertTrue(guards.check("yaml.load(raw)", project="proj", path="a.py", include_quiet=True))

        # Auto-heal via positive oracle evidence (helped >= hurt).
        upd2 = api.guard_oracle_outcome(gid, tests_passed=True, followed=True, session_id="s2")
        self.assertEqual(upd2["status"], "advisory")
        self.assertGreaterEqual(upd2["helped"], upd2["hurt"])
        self.assertTrue(guards.check("yaml.load(raw)", project="proj", path="a.py"))

        # Override also increments hurt and quiets; explicit restore_guard reverses it cleanly.
        upd3 = api.guard_oracle_outcome(gid, tests_passed=True, override=True, session_id="s3")
        self.assertEqual(upd3["status"], "advisory-quiet")
        restored = api.guard_restore(gid, reason="re-enabled after narrowing")
        self.assertEqual(restored["status"], "advisory")
        self.assertEqual(restored["hurt"], 0)
        self.assertTrue(guards.check("yaml.load(raw)", project="proj", path="a.py"))

        # Blocking guard demotes one rung to advisory only with non-empty session_id (F4).
        led = guards.load_guards()
        led[0]["status"] = "blocking"
        led[0]["hurt"] = 0
        guards.save_guards(led)
        upd_anon = api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id=None)
        self.assertEqual(upd_anon["status"], "blocking")
        # restore_guard on blocking must be a no-op (F4).
        no_op = api.guard_restore(gid, reason="should not downgrade blocking")
        self.assertEqual(no_op["status"], "blocking")
        upd_blk = api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="s4")
        self.assertEqual(upd_blk["status"], "advisory")
        self.assertEqual(upd_blk["prev_status"], "blocking")

        # F4: helped=5 then 2 hurts resets oracle_helped_since_hurt -> needs 2 fresh positives to restore.
        led = guards.load_guards()
        led[0]["status"] = "advisory"
        led[0]["hurt"] = 0
        led[0]["oracle_helped_since_hurt"] = 5
        guards.save_guards(led)
        h1 = api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="h1")
        self.assertEqual(h1["status"], "advisory-quiet")
        self.assertEqual(h1["oracle_helped_since_hurt"], 0)
        h2 = api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="h2")
        self.assertEqual(h2["hurt"], 2)
        p1 = api.guard_oracle_outcome(gid, tests_passed=True, followed=True, session_id="p1")
        self.assertEqual(p1["status"], "advisory-quiet")
        p2 = api.guard_oracle_outcome(gid, tests_passed=True, followed=True, session_id="p2")
        self.assertEqual(p2["status"], "advisory")

        # F4: 3 hurts + restore_guard + positive feedback must NOT immediately re-retire.
        api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="r1")
        api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="r2")
        api.guard_oracle_outcome(gid, tests_passed=False, followed=True, session_id="r3")
        restored2 = api.guard_restore(gid, reason="fixed pattern")
        self.assertEqual(restored2["status"], "advisory")
        fb = guards.feedback(gid, "helped", session_id="rf1")
        self.assertEqual(fb["status"], "advisory")

        # F4: retired guard is untouched by record_oracle_outcome.
        led = guards.load_guards()
        led[0]["status"] = "retired"
        guards.save_guards(led)
        ret = api.guard_oracle_outcome(gid, tests_passed=True, followed=True, session_id="rt1")
        self.assertEqual(ret["status"], "retired")

    # ── 4. guard_bench_v1 deterministic acceptance gate ─────────────────────

    def test_guard_bench_v1_meets_v12_gate(self):
        corpus = json.loads(GUARD_BENCH_PATH.read_text(encoding="utf-8"))
        project = corpus["project"]
        notes = [
            {
                "stem": x["stem"], "project": x["project"], "ntype": "mistake",
                "title": x["title"], "desc": x["desc"], "prevention": x["prevention"], "recurrence": 3,
            }
            for x in corpus["mistakes"]
        ]
        family_by_stem = {x["stem"]: x["family"] for x in corpus["mistakes"]}

        ledger, born = [], {}
        for n in notes:
            g = guards.propose_from_mistake(n, use_llm=False)
            if g and guards.register(ledger, g):
                born[g["id"]] = n["stem"]

        fp = neg = hn_fp = hn = gen_tp = gen = proj_tp = proj = 0
        t_total = 0.0
        for call in corpus["calls"]:
            t0 = time.perf_counter()
            hits = guards.check(
                call["text"], project=project, path=call.get("path"), tool=call.get("tool"), guards=ledger
            )
            t_total += time.perf_counter() - t0
            fired_stems = [born[h["id"]] for h in hits if h["id"] in born]
            label = call["label"]
            if label is None:
                neg += 1
                is_hn = bool(call.get("hard") or call.get("kind") == "hard_negative" or (call.get("tags") and "hard_negative" in call["tags"]))
                if fired_stems:
                    fp += 1
                    if is_hn:
                        hn_fp += 1
                if is_hn:
                    hn += 1
            else:
                fam = family_by_stem.get(label)
                ok = label in fired_stems
                if fam == "generic":
                    gen += 1
                    gen_tp += int(ok)
                elif fam == "project":
                    proj += 1
                    proj_tp += int(ok)

        fpr = fp / max(1, neg)
        hn_fpr = hn_fp / max(1, hn) if hn else 0.0
        gen_recall = gen_tp / max(1, gen)
        proj_recall = proj_tp / max(1, proj)
        ms_per_call = (t_total * 1000.0) / max(1, len(corpus["calls"]))
        self.assertLessEqual(fpr, 0.025, f"FPR={fpr:.4f} (fp={fp}/{neg})")
        self.assertLessEqual(hn_fpr, 0.04, f"hard-neg FPR={hn_fpr:.4f} ({hn_fp}/{hn})")
        self.assertGreaterEqual(gen_recall, 0.97, f"generic_recall={gen_recall:.4f}")
        self.assertGreater(proj_recall, 0.27, f"project_recall={proj_recall:.4f}")
        self.assertLess(ms_per_call, 1.0, f"ms_per_call={ms_per_call:.4f}")

    # ── 5. F1 regression: never invert deterministic guards onto Fix: clauses ─

    def test_code_episodic_guard_never_inverts_to_fix(self):
        cases = [
            (
                {
                    "stem": "f1-casefold",
                    "project": "acme",
                    "title": "AssertionError in cmp.py: return a.lower() == b.lower()",
                    "desc": (
                        "Error: AssertionError: failed on German sharp-s | File: cmp.py | "
                        "Cmd: `pytest cmp.py` | Buggy: `return a.lower() == b.lower()` | "
                        "Fix: + `return a.casefold() == b.casefold()` | [verified]"
                    ),
                    "prevention": "Avoid `return a.lower() == b.lower()`; instead use return a.casefold() == b.casefold().",
                },
                "def eq(a, b):\n    return a.lower() == b.lower()\n",
                "def eq(a, b):\n    return a.casefold() == b.casefold()\n",
            ),
            (
                {
                    "stem": "f1-dict-get",
                    "project": "acme",
                    "title": "AssertionError in cfg.py: return counts[key]",
                    "desc": (
                        "Error: AssertionError: defaultdict read mutated | File: cfg.py | "
                        "Buggy: `return counts[key]` | Fix: + `return counts.get(key, 0)` | [verified]"
                    ),
                    "prevention": "Avoid `return counts[key]`; instead use return counts.get(key, 0).",
                },
                "def peek(counts, key):\n    return counts[key]\n",
                "def peek(counts, key):\n    return counts.get(key, 0)\n",
            ),
            (
                {
                    "stem": "f1-cmd-ignored",
                    "project": "acme",
                    "title": "ValueError in parser.py",
                    "desc": (
                        "Error: ValueError: bad parse | File: parser.py | "
                        "Cmd: `pytest tests/test_parser_very_long_command.py` | "
                        "Fix: + `return line.split(':', 1)` | [verified]"
                    ),
                    "prevention": "Avoid splitting without maxsplit.",
                },
                "def parse(line):\n    return line.split(':')\n",
                "def parse(line):\n    return line.split(':', 1)\n",
            ),
        ]
        for note, buggy, fixed in cases:
            g = guards.propose_from_mistake(note, use_llm=False)
            if g is None:
                continue  # abstaining is safe; inverting onto Fix/Cmd is NOT
            self.assertEqual(
                guards.check(fixed, project="acme", path="a.py", tool="Write", guards=[g]),
                [],
                f"Guard inverted onto FIX for {note['stem']}: pattern={g['pattern']!r}",
            )
            if note["stem"] != "f1-cmd-ignored":
                self.assertTrue(
                    guards.check(buggy, project="acme", path="a.py", tool="Write", guards=[g]),
                    f"Guard missed BUGGY line for {note['stem']}: pattern={g['pattern']!r}",
                )


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
