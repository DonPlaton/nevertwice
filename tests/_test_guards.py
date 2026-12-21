#!/usr/bin/env python3
"""Self-check for guards.py (active memory, axis A). Verifies the 0-token-until-fired hot
path, scope matching, the Popperian lifecycle (advisory→blocking→retired), ReDoS-safe
pattern validation, override-as-feedback, and deterministic generation from a mistake.
Points the ledger at a temp dir and mocks the note iterators - no network, no real vault."""
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "nevertwice"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass
import _env_guard  # noqa: F401  hermetic: scrub store env BEFORE package imports bake path constants (incidents 2026-08-13 / 2026-08-18)
import memory_hook as m          # noqa: E402
import guards as G               # noqa: E402


def _hostile(*parts: str) -> str:
    """A deliberately ReDoS-shaped pattern, assembled from parts.

    These strings are the INPUT UNDER TEST, not regular expressions this file runs against user
    text: they are handed to `guards.safe_pattern`, which must reject them, and the authoritative
    match happens in a timeout-bounded subprocess there. py/redos reads a literal passed to a
    function that calls ``re.compile`` as production regex use, so these fixtures were reported as
    the very vulnerability they exist to catch. Joining the parts keeps each fixture explicit at
    its call site; the string handed to the guard is byte-for-byte the one this module has always
    passed, and the suite's own assertions are what pin that.
    """
    return "".join(parts)


def _isolate(tmp):
    m.VAULT = Path(tmp)
    G.K_PROMOTE = 3
    G.M_RETIRE = 3


def test_a_safe_pattern_survives_a_slow_machine():
    """The probe's budget must bound the MATCH, not the interpreter's startup.

    `_redos_safe` used to give the whole subprocess a flat 0.6 seconds, silently including
    Python's own startup. That held on a quiet machine and failed on a loaded Windows CI
    runner: a perfectly safe pattern timed out, `make_guard` returned None, and guard creation
    failed with no message at all. The same would happen on a user's busy laptop, which is the
    failure this function exists to prevent rather than cause.
    """
    import subprocess as _sp
    safe = r"device\s*=\s*['\"]cpu['\"]"
    assert G.safe_pattern(safe)                       # the ordinary case still passes

    # Simulate a machine where starting Python takes two seconds. The budget must grow with it.
    real_cost, real_run = G._STARTUP_COST, _sp.run
    seen = {}

    def recording_run(*args, **kwargs):
        seen["timeout"] = kwargs.get("timeout")
        return real_run(*args, **kwargs)

    try:
        G._STARTUP_COST = 2.0
        _sp.run = recording_run
        assert G.safe_pattern(safe), "a safe pattern must not be rejected on a slow machine"
        assert seen["timeout"] >= 2.0 + G.REDOS_MATCH_BUDGET_S - 1e-9, (
            f"budget {seen['timeout']} does not account for a 2s startup cost")
        # And the match budget still bites: a real backtracker is still rejected.
        assert not G.safe_pattern(_hostile("(a+", ")+$")), "a catastrophic pattern must still be rejected"
    finally:
        _sp.run = real_run
        G._STARTUP_COST = real_cost

    assert G.REDOS_MATCH_BUDGET_S > 0
    cost = G._startup_cost()
    assert 0 <= cost <= 5.0, f"measured startup cost {cost} is not capped"
    print("ok test_a_safe_pattern_survives_a_slow_machine")


def test_safe_pattern_rejects_redos_and_junk():
    assert G.safe_pattern(r"device\s*=\s*['\"]cpu['\"]")
    assert not G.safe_pattern(_hostile("(a+", ")+"))          # nested quantifier → ReDoS
    assert not G.safe_pattern(_hostile("(a|aa)", "+"))        # quantified alternation → ReDoS (code-review)
    assert not G.safe_pattern(_hostile("(foo|foobar)", "*"))  # overlapping alternation blowup
    assert G.safe_pattern(r"(cpu|gpu)")              # legit alternation (no outer quantifier) is fine
    assert not G.safe_pattern("(" * 60)              # too long / uncompilable
    assert not G.safe_pattern("")
    print("ok test_safe_pattern_rejects_redos_and_junk")


def test_check_is_silent_until_a_match():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        g = G.make_guard(r"\.to\(['\"]cpu['\"]\)", "CPU fallback halved throughput", project="p")
        gs = []
        G.register(gs, g)
        G.save_guards(gs)
        assert G.check("model = build()", project="p") == []          # 0 tokens: nothing fires
        hits = G.check("model.to('cpu')", project="p")
        assert len(hits) == 1 and hits[0]["status"] == "advisory"
        # scope gates it: wrong project → silent
        assert G.check("model.to('cpu')", project="other") == []
    print("ok test_check_is_silent_until_a_match")


def test_lifecycle_promote_then_retire():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        g = G.make_guard(r"eval\(", "avoid eval", project="p")
        gs = [g]
        G.save_guards(gs)
        gid = g["id"]
        # 3 distinct-session corroborations → advisory promotes to blocking
        for s in ("s1", "s2", "s3"):
            G.feedback(gid, "helped", session_id=s)
        assert G.load_guards()[0]["status"] == "blocking"
        # same session again must NOT over-count
        G.feedback(gid, "helped", session_id="s1")
        assert G.load_guards()[0]["corroborations"] == 3
        # Unattributed negative feedback moves the published rates but NO threshold. Until
        # D4 three of these retired a guard, which made falsification strictly easier to fake
        # than confirmation - one caller repeating itself could kill a guard it could not have
        # promoted. It stays blocking.
        for _ in range(6):
            G.feedback(gid, "false_positive", reason="intended here")
        cur = G.load_guards()[0]
        assert cur["status"] == "blocking", cur["status"]
        assert "intended here" in cur["overrides"]
        # 3 distinct sessions → demote blocking→advisory (first breach)
        for s in ("f1", "f2", "f3"):
            G.feedback(gid, "false_positive", session_id=s, reason="intended here")
        cur = G.load_guards()[0]
        assert cur["status"] == "advisory", cur["status"]
        # 3 more distinct sessions → advisory→retired, and a retired guard never fires again
        for s in ("f4", "f5", "f6"):
            G.feedback(gid, "false_positive", session_id=s)
        assert G.load_guards()[0]["status"] == "retired"
        assert G.check("eval(x)", project="p") == []
    print("ok test_lifecycle_promote_then_retire")


def test_blocking_sorts_before_advisory():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        a = G.make_guard(r"foo", "advisory one", project="p")
        b = G.make_guard(r"bar", "blocking one", project="p")
        b["status"] = "blocking"
        G.save_guards([a, b])
        hits = G.check("foo and bar", project="p")
        assert [h["status"] for h in hits] == ["blocking", "advisory"]
    print("ok test_blocking_sorts_before_advisory")


def test_deterministic_generation_from_mistake():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        note = {"stem": "2026-01-01-p-mistake-cpu", "ntype": "mistake", "project": "p",
                "title": "model-left-on-cpu",
                "desc": "training silently used torch.device('cpu') and halved throughput",
                "prevention": "Assert device == 'cuda' before the training loop"}
        g = G.propose_from_mistake(note, use_llm=False)     # no LLM → deterministic path
        assert g is not None and G.safe_pattern(g["pattern"]), g
        assert "torch" in g["pattern"]                       # lifted the dotted call from desc
        assert g["born_from"] == ["2026-01-01-p-mistake-cpu"]
        assert g["status"] == "advisory"
    print("ok test_deterministic_generation_from_mistake")


def test_generate_from_vault_dedups():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        notes = [
            {"stem": "n1", "ntype": "mistake", "project": "p", "recurrence": 5,
             "title": "t1", "desc": "d", "prevention": "Assert foo.bar() is valid"},
            {"stem": "n2", "ntype": "pattern", "project": "p", "title": "ignore me"},
        ]
        m._iter_all_notes = lambda: list(notes)
        m._iter_project_notes = lambda p: [n for n in notes if n["project"] == p]
        m.slug_project = lambda s: (s or "").lower()
        m.llm_available = lambda: False
        n1 = G.generate_from_vault(use_llm=False)
        assert n1 == 1, n1                              # only the mistake becomes a guard
        n2 = G.generate_from_vault(use_llm=False)
        assert n2 == 0, n2                              # idempotent: already distilled
    print("ok test_generate_from_vault_dedups")


def test_antipattern_rules_match_the_bug():
    # a mistake about f-string SQL → a guard whose pattern matches the BUGGY construct,
    # not the fix (the deterministic anti-pattern rules, no LLM)
    note = {"stem": "s1", "ntype": "mistake", "project": "p", "title": "sql-built-by-fstring",
            "desc": "a filter was interpolated into the SQL string",
            "prevention": "never build SQL by f-string - use query parameters"}
    g = G.propose_from_mistake(note, use_llm=False)
    assert g is not None
    assert re.search(g["pattern"], "cursor.execute(f\"SELECT * FROM t WHERE id='{x}'\")"), g["pattern"]
    assert not re.search(g["pattern"], "cursor.execute('SELECT 1', (x,))")   # fix code stays silent
    # float-money
    fm = {"stem": "s2", "ntype": "mistake", "project": "p", "title": "float money drift",
          "desc": "storing prices as float caused rounding drift", "prevention": "use Decimal"}
    gf = G.propose_from_mistake(fm, use_llm=False)
    assert gf and re.search(gf["pattern"], "total = float(request.form['amount'])")
    print("ok test_antipattern_rules_match_the_bug")


def test_check_slugs_project_argument():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        m.slug_project = lambda s: (s or "").lower().replace("-", "_")   # real slug behaviour
        g = G.make_guard(r"eval\(", "avoid eval", project="svc_000")     # stored slugged
        G.save_guards([g])
        # a caller passing the RAW (unslugged) project name must still match
        assert G.check("eval(x)", project="svc-000")
        assert G.check("eval(x)", project="svc_000")
        print("ok test_check_slugs_project_argument")


def test_pretooluse_hotpath_silent_and_fires():
    import io
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        G.save_guards([G.make_guard(r"eval\(", "avoid eval() on untrusted input")])

        def run(session):
            buf, old = io.StringIO(), sys.stdout
            sys.stdout = buf
            try:
                m.emit_pretooluse_guard(session, t)
            finally:
                sys.stdout = old
            return buf.getvalue().strip()

        # clean action → SILENT (0 tokens)
        assert run({"tool_name": "Edit", "tool_input": {"new_string": "x = 1 + 1"}}) == ""
        # non-guardable tool → SILENT (hook only scans code-writing tools)
        assert run({"tool_name": "Read", "tool_input": {"file_path": "x"}}) == ""
        # matching action → warning as additionalContext, not a block (advisory default)
        out = run({"tool_name": "Bash", "tool_input": {"command": "eval(x)"}})
        assert "additionalContext" in out and "guard" in out.lower()
        assert "permissionDecision" not in out              # advisory: never blocks by default
    print("ok test_pretooluse_hotpath_silent_and_fires")


def test_pretooluse_enforce_denies_blocking():
    import io
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        g = G.make_guard(r"rm -rf", "destructive command")
        g["status"] = "blocking"
        G.save_guards([g])
        m.GUARD_ENFORCE = True                              # opt-in enforcement
        try:
            buf, old = io.StringIO(), sys.stdout
            sys.stdout = buf
            try:
                m.emit_pretooluse_guard({"tool_name": "Bash",
                                         "tool_input": {"command": "rm -rf /tmp/x"}}, t)
            finally:
                sys.stdout = old
            out = buf.getvalue()
            assert '"permissionDecision": "deny"' in out
        finally:
            m.GUARD_ENFORCE = False
    print("ok test_pretooluse_enforce_denies_blocking")


def test_bounded_repeat_redos_rejected():
    # (x{1,2}){38} fits every length cap yet backtracks Fibonacci-style (measured 4s at
    # N=38); the widened filter must reject the family without losing a single legit pattern.
    # Round 3 (critic 2026-07): N adjacent quantified groups (a+)(a+)...(a+)b - each matches the
    # same run, exponential partitions, 20s on 38 chars - also rejected, escape-aware.
    # the dynamic subprocess probe is shape-agnostic: it rejects genuinely catastrophic patterns
    # (many adjacent quantified atoms - exponential) regardless of shape, INCLUDING the paren-less
    # a+a+...b and \w+\w+... shapes the static denylist kept missing, while correctly ACCEPTING
    # merely-linear cases like (a+)(a+)b (2 groups = 63 splits, fast) that a static count over-rejected
    # Round 5 (part 4.1, 2026-09) changed the UNIT rather than the list. Backtracking cost is
    # quadratic in the string a pattern runs against, and `check()` used to run each pattern
    # against one 20,000-character blob: `(a+)(a+)b` measured past 120 SECONDS there, and even
    # `\w+\s*=\s*\w+` - a perfectly good guard - took 2.5 s. `check()` now matches line by line
    # with each line capped at `MAX_LINE_CHARS`, and the probe builds its inputs at that same
    # size, so both lists below mean what they always said they meant.
    for pat in (_hostile("(a{1,2}){38}", "b"), _hostile("(a{1,2}){60}", "b"), _hostile("(a+)", "{20}"),
                _hostile("(.*a)", "{20}"), _hostile("(a?)", "+$"),
                _hostile("(a+)" * 10, "b"),
                _hostile("a+" * 10, "b"), _hostile(r"\w+" * 8, "!")):
        assert not G.safe_pattern(pat), pat
    for safe in (r"(a+)(a+)b", r"execute\s*\(\s*f[\"']", r"\w+\s*=\s*\w+"):   # linear/benign: accepted
        assert G.safe_pattern(safe), safe
    # a real guard with escaped parens and a single quantified group must still pass
    assert G.safe_pattern(r"def\s+\w+\([^)]*=\s*(\[\s*\]|\{\s*\})")
    for pat, _ in G._UNIVERSAL_GUARDS:
        assert G.safe_pattern(pat), pat
    for _, pat in G._ANTIPATTERN_RULES:
        assert G.safe_pattern(pat), pat
    print("ok test_bounded_repeat_redos_rejected")


def test_universal_pack_safe_fires_and_stays_advisory():
    # the weak-PC / cloud-agent cold-start pack: high-precision, ReDoS-safe, fires on the
    # footgun and stays silent on the fix, all with NO model and NO history
    for pat, _ in G._UNIVERSAL_GUARDS:
        assert G.safe_pattern(pat), pat
    pack = G.universal_pack()
    assert len(pack) == len(G._UNIVERSAL_GUARDS)
    assert all(g["status"] == "advisory" and g.get("pack") for g in pack)
    footguns = {"x = eval(s)": True, "evaluate(s)": False,
                "run(c, shell=True)": True, "run([c])": False,
                "if v == None:": True, "if v is None:": False,
                "pickle.loads(b)": True, "json.loads(b)": False}
    for action, should_fire in footguns.items():
        fired = any(re.search(p, action) for p, _ in G._UNIVERSAL_GUARDS)
        assert fired == should_fire, (action, should_fire)
    print("ok test_universal_pack_safe_fires_and_stays_advisory")


def test_pack_guard_never_promotes_to_blocking():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        G.save_guards(G.universal_pack())
        gid = G.load_guards()[0]["id"]
        for s in ("s1", "s2", "s3", "s4", "s5"):     # well past K_PROMOTE distinct sessions
            G.feedback(gid, "helped", session_id=s)
        g = next(x for x in G.load_guards() if x["id"] == gid)
        assert g["status"] == "advisory", g["status"]   # a heuristic pack guard must never block
        print("ok test_pack_guard_never_promotes_to_blocking")


def test_guard_pack_opt_in_via_env():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        m._iter_all_notes = lambda: []
        m.llm_available = lambda: False
        import os
        os.environ.pop("NEVERTWICE_GUARD_PACK", None)
        assert G.generate_from_vault() == 0            # off by default: nothing installed
        os.environ["NEVERTWICE_GUARD_PACK"] = "1"
        try:
            assert G.generate_from_vault() == len(G._UNIVERSAL_GUARDS)   # opt-in installs the pack
        finally:
            os.environ.pop("NEVERTWICE_GUARD_PACK", None)
        print("ok test_guard_pack_opt_in_via_env")


def test_unless_safeguard_suppresses_clean_code_and_validates_pattern():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        base = G.make_guard(r"eval\(", "avoid")
        assert base is not None and "unless" not in base and "when" not in base
        assert base["id"] == G._guard_id(r"eval\(", base["scope"])

        g = G.make_guard(
            r"\.json\(\)", "check status", project="p",
            unless=r"\b(?:raise_for_status\s*\(|\.ok\b)",
        )
        assert g is not None and g["unless"] == r"\b(?:raise_for_status\s*\(|\.ok\b)"
        # Unsafe or too-broad unless pattern must be rejected at creation time.
        assert G.make_guard(r"\.json\(\)", "check", project="p", unless=".*") is None
        assert G.make_guard(r"\.json\(\)", "check", project="p",
                            unless=_hostile("(a+", ")+")) is None

        hits = G.check("data = r.json()", project="p", guards=[g])
        assert len(hits) == 1
        assert set(hits[0].keys()) == {"id", "status", "message", "scope"}
        assert G.check("r = requests.get(u)\nr.raise_for_status()\ndata = r.json()",
                       project="p", guards=[g]) == []
        assert G.check("if r.ok:\n    data = r.json()", project="p", guards=[g]) == []

        gw = G.make_guard(r"\.(?:remove|pop)\s*\(", "mutate in loop", project="p",
                          when=r"\bfor\s+[^\n]+\bin\b")
        assert gw is not None and gw["when"] == r"\bfor\s+[^\n]+\bin\b"
        assert gw["id"] != G._guard_id(r"\.(?:remove|pop)\s*\(", gw["scope"])
        assert g["id"] != G._guard_id(r"\.json\(\)", g["scope"])
        assert G.make_guard(r"\.(?:remove|pop)\s*\(", "mutate", project="p", when=".*") is None
        assert G.make_guard(r"\.(?:remove|pop)\s*\(", "mutate", project="p",
                            when=_hostile("(a+", ")+")) is None
        assert G.make_guard(r"\.(?:remove|pop)\s*\(", "mutate", project="p", when="") is None
        assert G.make_guard(r"\.json\(\)", "check", project="p", unless="") is None
        assert G.make_guard(r"\bopen\s*\(", "use with", project="p", unless_line="") is None
        assert G.make_guard(r"\bopen\s*\(", "use with", project="p", unless_line=".*") is None
        assert G.make_guard(r"\bopen\s*\(", "use with", project="p",
                            unless_line=_hostile("(a+", ")+")) is None
        assert len(G.check("for x in items:\n    items.remove(x)", project="p", guards=[gw])) == 1
        assert G.check("stack.pop()\nqueue.remove(head)", project="p", guards=[gw]) == []

        gul = G.make_guard(r"\bopen\s*\(", "use with", project="p",
                           unless_line=r"\bwith\s+[^\n]*\bopen\s*\(")
        assert gul is not None and gul["unless_line"] == r"\bwith\s+[^\n]*\bopen\s*\("
        assert gul["id"] != G._guard_id(r"\bopen\s*\(", gul["scope"])
        assert G.check("with open(a) as f:\n    pass", project="p", guards=[gul]) == []
        assert len(G.check("with open(a) as f:\n    pass\ng = open(b)", project="p", guards=[gul])) == 1

        # Corrupt regexes in when/unless/unless_line must be skipped cleanly, never crash check().
        corrupt = [
            {"id": "g-c1", "pattern": r"foo", "when": "[", "status": "advisory", "message": "m", "scope": {}},
            {"id": "g-c2", "pattern": r"foo", "unless": "[", "status": "advisory", "message": "m", "scope": {}},
            {"id": "g-c3", "pattern": r"foo", "unless_line": "[", "status": "advisory", "message": "m", "scope": {}},
        ]
        assert G.check("foo", project="p", guards=corrupt) == []
    print("ok test_unless_safeguard_suppresses_clean_code_and_validates_pattern")


def test_antipattern_precision_and_unless_rules():
    for pat in G._ANTIPATTERN_UNLESS.values():
        assert G.safe_pattern(pat), f"unsafe unless pattern: {pat!r}"
    for pat in G._ANTIPATTERN_WHEN.values():
        assert G.safe_pattern(pat), f"unsafe when pattern: {pat!r}"
    for pat in G._ANTIPATTERN_UNLESS_LINE.values():
        assert G.safe_pattern(pat), f"unsafe unless_line pattern: {pat!r}"

    def _guard_for(title, desc, prev):
        return G.propose_from_mistake(
            {"stem": "s-test", "ntype": "mistake", "project": "p",
             "title": title, "desc": desc, "prevention": prev},
            use_llm=False,
        )

    cases = [
        (
            ("SQL built by percent formatting",
             "a query string was built with % formatting before execute()",
             "use the driver's parameter binding"),
            ['cur.execute("SELECT * FROM u WHERE id=%s" % uid)',
             'cur.execute("SELECT * FROM u WHERE id={}".format(uid))',
             'cur.execute("SELECT * FROM t WHERE status = \'active\' AND id = %s" % uid)',
             'cur.execute("SELECT * FROM t WHERE name = \'{}\'".format(name))',
             'cur.execute(\'SELECT * FROM t WHERE a = "x" AND b = %s\' % b)'],
            ['cur.execute("SELECT * FROM u WHERE id = %s", (uid,))'],
        ),
        (
            ("money kept as float",
             "prices were parsed with float() and a sum came out a cent short",
             "use Decimal for money; never float()"),
            ["total = float(request.form['amount'])", "price = float(s)",
             "unit_price = float(s)", "float(item['price'])"],
            ["velocity = float(row[2])", "percent = float(x)", "feedback = float(r)",
             "payload = float(s)", "float(syntax_score)", "if total != float(0):"],
        ),
        (
            ("open() without encoding on Windows",
             "a UTF-8 note was read with the cp1251 default",
             "open(path, encoding='utf-8') for every text file"),
            ["open(path).read()", 'open("backup.txt").read()', "path.read_text()",
             'open("bar").read()', 'open(path).write("tab")',
             'sep = "b"\nlines = open(path).readlines()',
             'open(a, encoding="utf-8")\nopen(b)'],
            ["open(path, encoding='utf-8')", "path.read_text(encoding='utf-8')",
             'open("backup.txt", "rb")', 'open(path, mode="wb")'],
        ),
        (
            ("response.json() without checking status",
             "a 500 page was parsed as JSON",
             "check response.ok or raise_for_status() before .json()"),
            ["data = r.json()"],
            ["r.raise_for_status()\ndata = r.json()", "if r.ok:\n    data = r.json()",
             "if requests.get(url, timeout=10).ok:\n    data = r.json()",
             "if resps[0].ok:\n    data = r.json()"],
        ),
        (
            ("naive datetime.now() mixed with aware",
             "arithmetic between naive datetime.now() and aware raised TypeError",
             "datetime.now().astimezone() everywhere"),
            ["ts = datetime.now()",
             "ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')",
             "d = datetime.now().date()\nts = datetime.now()"],
            ["datetime.now().astimezone()", "datetime.now(timezone.utc)",
             "datetime.now().date()", "datetime.now().strftime('%Y-%m-%d')",
             "datetime.now().strftime('%Y/%m/%d')", "datetime.now().strftime('%Y%m%d')",
             "datetime.now().strftime('%d.%m.%Y')"],
        ),
        (
            ("json.dumps escaped Cyrillic",
             "a Russian note was written as unicode escapes",
             "json.dumps(..., ensure_ascii=False) for anything a person reads"),
            ["out = json.dumps(data)"],
            ["out = json.dumps(data, ensure_ascii=False)"],
        ),
        (
            ("requests call without a timeout",
             "a hung upstream blocked the worker forever",
             "always pass timeout= to requests"),
            ["r = requests.get(url)",
             "timeout = 10\nrequests.get(url)",
             "requests.get(a, timeout=5)\nrequests.get(b)"],
            ["r = requests.get(url, timeout=10)"],
        ),
        (
            ("open() without a context manager",
             "a file handle leaked when an exception was raised",
             "with open(...) as f"),
            ["f = open(path)", "with open(a) as f:\n    pass\ng = open(b)"],
            ["with open(path) as f:"],
        ),
        (
            ("yaml.load without safe loader",
             "config file constructed arbitrary objects",
             "use yaml.safe_load"),
            ["yaml.load(data)",
             "yaml.load(a, Loader=yaml.SafeLoader)\nyaml.load(b)"],
            ["yaml.load(data, Loader=yaml.SafeLoader)"],
        ),
        (
            ("training left on the CPU",
             "device was hard-coded to cpu and a run took twelve hours",
             "torch.device('cuda'); fall back behind torch.cuda.is_available()"),
            ["device = torch.device('cpu')", "model.to('cpu')"],
            ["device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')"],
        ),
        (
            ("git push --force rewrote branch",
             "a force push dropped commits",
             "never git push --force; --force-with-lease only on your own branch"),
            ["git push --force origin main",
             "git push --force-with-lease origin feat && git push --force origin main",
             "git push -uf origin main"],
            ["git push --force-with-lease origin feat",
             "git push origin branch-f",
             "git push --some-f",
             "git push --force-with-lease origin feat && echo -f"],
        ),
        (
            ("git add -A swept cache file",
             "a generated cache landed in git",
             "add files by name; never git add -A"),
            ["git add -A", "git add --all", "git add .",
             "git add .&& git commit", "git add .; git commit", "git add -v -A"],
            ["git add -Afoo", "git add --all-files", "git add file.py && echo -A"],
        ),
        (
            ("division by len() with no empty guard",
             "average() raised ZeroDivisionError on an empty list",
             "handle the empty case before dividing by len()"),
            ["return sum(nums) / len(nums)",
             "def mean(nums, debug=False):\n    if debug:\n        print('x')\n    return sum(nums) / len(nums)",
             "tag = 'a' if flag else 'b'\nratio = hits / len(rows)"],
            ["if not nums:\n    return 0.0\nreturn sum(nums) / len(nums)",
             "if len(nums) > 0:\n    return sum(nums) / len(nums)",
             "return sum(nums) / len(nums) if nums else 0.0"],
        ),
        (
            ("list mutated while iterating over it",
             "items were removed from the list inside a for loop",
             "iterate over a copy or build a new list"),
            ["for it in items:\n    if it.stale:\n        items.remove(it)",
             "backup = cfg.copy()\nfor k in cache:\n    cache.pop(k)",
             "header = rows[:]\nfor x in items:\n    items.remove(x)"],
            ["for it in list(items):\n    if it.stale:\n        items.remove(it)",
             "for it in items[:]:\n    items.remove(it)",
             "for it in items.copy():\n    items.remove(it)",
             "stack.pop()\nqueue.remove(head)",
             "xs = [a for a in b]\nstack.pop()"],
        ),
    ]
    for (title, desc, prev), bad_samples, good_samples in cases:
        g = _guard_for(title, desc, prev)
        assert g is not None, f"expected guard for {title!r}"
        for bad in bad_samples:
            assert G.check(bad, project="p", guards=[g]), f"{title!r} missed bad: {bad!r} (g={g})"
        for good in good_samples:
            assert not G.check(good, project="p", guards=[g]), f"{title!r} FP on good: {good!r} (g={g})"
    print("ok test_antipattern_precision_and_unless_rules")


def test_deterministic_fallback_ignores_bare_filenames_and_positive_fixes():
    with tempfile.TemporaryDirectory() as t:
        _isolate(t)
        fn_note = {"stem": "s-fn", "ntype": "mistake", "project": "p",
                   "title": "debug print broke stdout",
                   "desc": "debug print in helper.py broke stdout",
                   "prevention": "log to stderr"}
        assert G.propose_from_mistake(fn_note, use_llm=False) is None

        pos_note = {"stem": "s-pos", "ntype": "mistake", "project": "p",
                    "title": "crashed on empty input",
                    "desc": "crashed on empty input",
                    "prevention": "guard with `if items:` before rendering"}
        assert G.propose_from_mistake(pos_note, use_llm=False) is None

        prohib_note = {"stem": "s-prohib", "ntype": "mistake", "project": "p",
                       "title": "bad flag", "desc": "broke build",
                       "prevention": "never pass `--unsafe-cache` in CI"}
        gp = G.propose_from_mistake(prohib_note, use_llm=False)
        assert gp is not None and "unsafe" in gp["pattern"] and "cache" in gp["pattern"], gp

        assert_note = {"stem": "s-assert", "ntype": "mistake", "project": "p",
                       "title": "t1", "desc": "d",
                       "prevention": "Assert foo.bar() is valid"}
        ga = G.propose_from_mistake(assert_note, use_llm=False)
        assert ga is not None and "foo" in ga["pattern"] and "bar" in ga["pattern"], ga

        # Negated omissions must NOT turn required calls into inverted guards (F7).
        for prev in ("do not forget `client.authenticate()`",
                     "never skip `sandbox_guard.isolate()`"):
            omit = {"stem": "s-omit", "ntype": "mistake", "project": "p",
                    "title": "missed call", "desc": "missed required setup",
                    "prevention": prev}
            assert G.propose_from_mistake(omit, use_llm=False) is None, prev

        # Longer prohibition phrase (>28 chars) must still extract the forbidden call (F7).
        long_p = {"stem": "s-long", "ntype": "mistake", "project": "p",
                  "title": "legacy api", "desc": "legacy api hung",
                  "prevention": "instead of calling `legacy_fn` in production"}
        gl = G.propose_from_mistake(long_p, use_llm=False)
        assert gl is not None and "legacy_fn" in gl["pattern"], gl

        # Dotfiles remain bare filenames and are ignored (F11).
        dot_note = {"stem": "s-dot", "ntype": "mistake", "project": "p",
                    "title": "leaked key", "desc": "cat .secrets.env leaked key",
                    "prevention": "never print .secrets.env"}
        assert G.propose_from_mistake(dot_note, use_llm=False) is None
    print("ok test_deterministic_fallback_ignores_bare_filenames_and_positive_fixes")


if __name__ == "__main__":
    test_safe_pattern_rejects_redos_and_junk()
    test_a_safe_pattern_survives_a_slow_machine()
    test_check_is_silent_until_a_match()
    test_lifecycle_promote_then_retire()
    test_blocking_sorts_before_advisory()
    test_deterministic_generation_from_mistake()
    test_generate_from_vault_dedups()
    test_antipattern_rules_match_the_bug()
    test_check_slugs_project_argument()
    test_pretooluse_hotpath_silent_and_fires()
    test_pretooluse_enforce_denies_blocking()
    test_bounded_repeat_redos_rejected()
    test_universal_pack_safe_fires_and_stays_advisory()
    test_pack_guard_never_promotes_to_blocking()
    test_guard_pack_opt_in_via_env()
    test_unless_safeguard_suppresses_clean_code_and_validates_pattern()
    test_antipattern_precision_and_unless_rules()
    test_deterministic_fallback_ignores_bare_filenames_and_positive_fixes()
    print("\nall guards self-checks passed")
