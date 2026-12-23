#!/usr/bin/env python3
"""Active memory, axis A - experience compiled into executable guards (Popperian).

A *mistake* is not just a note to recall; it is a hypothesis about a failure pattern. This
module turns high-recurrence mistakes into **guards**: tiny scoped checks that fire when the
agent is about to repeat the pattern. The point is token economy - a guard costs **zero
context tokens until it fires** (it lives in a JSON ledger, not in the prompt), then spends
one line. Memory stops taxing every turn and instead acts only when it has something worth
saying. See `research/ACTIVE_MEMORY.md`.

The danger of a memory that can constrain the agent is ossification, so **no guard is a law**:

  * born **advisory** (warns, never blocks),
  * promoted advisory→blocking only after K *distinct-session* corroborations,
  * **self-retires** after M false positives (overrides or fired-but-fine),
  * always overridable with a reason - and the override is feedback that narrows the guard,
    not defiance.

Reality is allowed to kill a wrong guard. Memory proposes; reality disposes.

    python -m nevertwice.guards check "model = torch.device('cpu')" --project myproj
    python -m nevertwice.guards list
    python -m nevertwice.guards feedback g-1a2b helped
    python -m nevertwice.guards feedback g-1a2b false_positive --reason "cpu is intended here"

Stdlib-only; the ledger is `<vault>/guards.json` (atomic writes). Guard *generation* from
mistakes uses the same cloud/Ollama router as extraction, with a deterministic fallback, and
runs at consolidation time (sleep-time) - never on the hot path.
"""
import fnmatch
import json
import re
import sys
import time
#: `subprocess` and `hashlib` are imported inside the three functions that use them, and
#: nowhere else. This module is loaded on PreToolUse, before every Edit, Write and Bash the
#: agent runs, and the four functions that path actually calls - `load_guards`, `check`,
#: `already_delivered`, `record_fired` - use neither: `subprocess` belongs to `_redos_safe`
#: and `_startup_cost` (pattern validation, which spawns a child interpreter of its own and
#: therefore cannot be on any hot path), `hashlib` to `_guard_id` (minting a rule's name).
#: A call-graph walk from those four entries reaches nine functions and none of the three.
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from . import memory_hook as m
except ImportError:                 # run as a script, not as a package
    import memory_hook as m  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Popperian lifecycle constants (env-overridable for experiments).
import os
K_PROMOTE = m.env_int("NEVERTWICE_GUARD_PROMOTE", 3)   # distinct-session corroborations → blocking
SEEN_SESSIONS_CAP = m.env_int("NEVERTWICE_GUARD_SEEN_CAP", 50)  # bounded: a ledger entry is not a log
M_RETIRE = m.env_int("NEVERTWICE_GUARD_RETIRE", 3)     # false positives → demote/retire
MAX_PATTERN = 200            # ReDoS guard: cap LLM-authored pattern length
MAX_CHECK_CHARS = 20000      # cap the text we scan, so a huge diff can't stall the hot path
MAX_LINE_CHARS = 200         # and cap each LINE: backtracking is quadratic in the string a
                             # pattern runs against, so the line is the real unit of cost
STATUSES = ("advisory", "blocking", "advisory-quiet", "retired")


def _sibling(name: str):
    """Import an optional sibling module, or None.

    Deferred on purpose: `why_fired` imports this module, so importing it at the top would be
    a cycle, and the hot path must not pay for an explanation it is not going to print. The
    live deployment is also a flat selective copy of scripts, where a module may simply be
    absent - `--why` degrades to the plain line rather than failing the check.
    """
    try:
        return __import__(name)
    except Exception:               # noqa: BLE001 - any import failure is the same answer here
        return None


def _ledger_path() -> Path:
    return m.VAULT / "guards.json"


def load_guards() -> list[dict]:
    """Two-generation load, LOUDLY on recovery (review 2026-08 I3): guards are
    active protection - a silently-swallowed corrupt ledger meant every guard
    stopped firing with no trace, the exact silent-reset the processed-db already
    defends against."""
    data = m._load_json_generations(_ledger_path(), "guards ledger", expect=list)
    return data if data is not None else []


def save_guards(guards: list[dict]) -> None:
    m.VAULT.mkdir(parents=True, exist_ok=True)
    m._save_json_generations(_ledger_path(),
                             json.dumps(guards, ensure_ascii=False, indent=1))


# ── ReDoS-safe pattern validation ─────────────────────────────────────
# Patterns can come from an LLM and run against agent-authored text, so a catastrophic
# backtracking pattern would be a self-inflicted DoS on the pre-tool hot path. We reject the
# dangerous shapes and cap length, then require the regex to compile. Two families of
# exponential backtracking are refused:
#   * nested quantifiers on a group/class:      (ab+)+  ,  [ab]+{
#   * a quantified group containing alternation: (a|aa)+ ,  (foo|foobar)*  - the classic
#     overlapping-alternation blowup the round-1 check missed (code-review, 2026-07).
# stdlib `re` has no match timeout, so validation-at-creation is the only guard; combined with
# the 20k input cap in check(), a guard that passes here cannot stall the agent.
_NESTED_QUANT = re.compile(
    r"(\([^)]*[+*?][^)]*\)[+*])"           # nested quantifier: (…+…)+ , (a?)+
    r"|(\[[^\]]*\][+*]\{)"                 # class then +/* then {
    r"|(\([^)]*\|[^)]*\)\s*[+*])"          # quantified alternation group: (a|aa)+
    # bounded repetition of a group that itself contains a quantifier: (x{1,2}){38} grows
    # Fibonacci-style (measured 4s at N=38 on CPython 3.14) yet fits every length cap, so the
    # round-2 check missed it (critic 2026-07). {N} over a quantified group is never needed by
    # a real guard; reject the shape outright.
    r"|(\([^)]*(?:[+*?]|\{\d[^}]*\})[^)]*\)\s*\{\d)"
)


#: The probe builds its inputs at the size `check()` actually scans, not at 96 characters.
#: Exponential backtracking shows up at any length; POLYNOMIAL backtracking does not - it is
#: invisible at 96 and fatal at twenty thousand. `open\(.*\).*encoding`, an ordinary shape for a
#: model-written guard, passed at 96 characters and then took 16.46 seconds inside `check()` on one
#: full-length line, with `emit_pretooluse_guard` looping every guard in the ledger before every
#: Edit, Write, MultiEdit and Bash. Four rounds of this file chased new SHAPES; the mismatch was
#: this number.
_REDOS_PROBE = r"""
import re, sys
p = sys.stdin.buffer.read().decode("utf-8", "replace")
rx = re.compile(p)
N = {cap}
SHORT = {line}
# Two families of input, at two sizes, because they fail differently.
#
# A uniform run of one character is the classic exponential trigger, and it is NOT what the hot
# path scans - real text breaks every eighty characters or so. Run at the full cap it condemns
# ordinary patterns: `\w+\s*=\s*\w+` takes 2.5 seconds on twenty thousand "a"s and is a
# perfectly good guard on code. So the uniform runs stay short, where an exponential shape still
# blows up and a linear one costs nothing.
#
# The realistic killer is made OF the pattern: many repetitions of a near-match whose last piece
# is missing, so every repetition is a fresh starting position that scans on and fails.
# `open\(.*\).*encoding` is instant on one long line and takes forty seconds on
# "open(x)" * 2857. A literal seed is recovered from the pattern - regex constructs dropped,
# ESCAPED characters kept, because the escaped parens are what make the near-match - and repeated
# to the full cap along with two truncations of it. The probe still never needs to know which
# construct is slow.
seed = re.sub(r"\\(.)|[(){}|^$?*+\[\]]", lambda mo: mo.group(1) or "", p)
seed = (seed.replace(".", "x").strip() or "ax")[:64]
cases = ["a" * SHORT + "!", "ab" * (SHORT // 2) + "!", "0" * SHORT + "!", " " * SHORT + "x",
         "x" * SHORT, "a" * (SHORT // 2) + " " * (SHORT // 2), "a " * (SHORT // 2) + "!"]
for h in (seed, seed[: max(1, len(seed) // 2)], seed[: max(1, 2 * len(seed) // 3)]):
    cases.append(h * (SHORT // len(h)))
    cases.append((h + " ") * (SHORT // (len(h) + 1)))
for s in cases:
    rx.search(s[:SHORT])
""".replace("{cap}", str(MAX_CHECK_CHARS)).replace("{line}", str(MAX_LINE_CHARS))


#: What the MATCH is allowed to take, once the child interpreter is actually running. This is
#: the number the probe was always about; it is not a budget for starting Python.
REDOS_MATCH_BUDGET_S = 0.6

#: This machine's bare-interpreter startup cost, measured once. `None` until first needed.
_STARTUP_COST: float | None = None


def _startup_cost() -> float:
    """How long a bare `python -c pass` takes HERE, measured rather than assumed.

    The probe below used to give the whole subprocess 0.6 seconds, which silently included
    interpreter startup. On this machine startup is ~30 ms and the budget was never in danger;
    on a loaded Windows CI runner it exceeded 0.6 s on its own, so a perfectly safe pattern
    timed out, `make_guard` returned None, and guard creation failed with no message. The same
    thing would happen on a user's busy laptop.

    So the startup cost is measured and the match budget is added on top. Cached: the
    measurement costs one spawn per process, and guard creation is a sleep-time path.
    """
    global _STARTUP_COST
    if _STARTUP_COST is None:
        best = None
        import subprocess                        # noqa: PLC0415 - off the hot path by design
        for _ in range(2):                       # best of two: one may hit a scheduling hiccup
            started = time.perf_counter()
            try:
                subprocess.run([sys.executable, "-c", "pass"], capture_output=True, timeout=30)
            except Exception:                    # noqa: BLE001 - cannot measure, so be generous
                _STARTUP_COST = 2.0
                return _STARTUP_COST
            elapsed = time.perf_counter() - started
            best = elapsed if best is None else min(best, elapsed)
        # Capped: a machine that cannot start Python in five seconds has a bigger problem than
        # this probe, and an unbounded budget would let a real backtracker run forever.
        _STARTUP_COST = min(best or 0.5, 5.0)
    return _STARTUP_COST


def _redos_safe(pat: str) -> bool:
    """Empirically confirm `pat` runs fast on adversarial input. Static ReDoS denylists are a
    losing game - one has now missed a fresh catastrophic shape FOUR review rounds running
    (nested `(a+)+`, quantified-alternation `(a|aa)+`, bounded-repeat `(a{1,2}){38}`, and
    paren-less adjacent quantifiers `a+a+...b`). So instead of enumerating shapes, RUN the
    compiled pattern under a HARD timeout. A thread can't be timed out - CPython's `re` holds the
    GIL through a catastrophic match - but a subprocess can: the OS kills it. This is called only
    at guard CREATION (sleep-time consolidation); the PreToolUse hot path never calls safe_pattern,
    so the spawn is irrelevant.

    The timeout is `startup + REDOS_MATCH_BUDGET_S`, not a flat budget: see `_startup_cost`.
    A rejection is LOGGED, because "your guard was silently not created" is the failure this
    whole function is supposed to prevent, not cause.
    """
    import subprocess                            # noqa: PLC0415 - off the hot path by design
    budget = _startup_cost() + REDOS_MATCH_BUDGET_S
    try:
        r = subprocess.run([sys.executable, "-c", _REDOS_PROBE], input=pat.encode("utf-8"),
                           capture_output=True, timeout=budget)
        return r.returncode == 0                 # finished within the budget → safe
    except subprocess.TimeoutExpired:
        m.log(f"guard pattern rejected: still backtracking after {budget:.2f}s "
              f"(match budget {REDOS_MATCH_BUDGET_S}s + measured startup "
              f"{_startup_cost():.2f}s): {pat[:60]!r}")
        return False                             # still backtracking → reject
    except Exception:                            # noqa: BLE001
        return True                              # a spawn hiccup must not block guard creation


#: The smallest possible texts. A pattern that fires on one of these carries no information: it
#: says nothing about what it matched. A guard is allowed to fire often - `\w+\s*=\s*\w+`
#: matches every assignment and that is a real guard - so the check is deliberately narrow:
#: match-anything, not match-frequently.
_NEUTRAL_CONTROLS = (" ", "\n", "x", "\t")


def _too_broad(pat: str) -> bool:
    """True when the pattern fires on text that carries no mistake at all.

    `safe_pattern` checked length, ReDoS shape and compilability, and nothing about what the
    pattern SAYS: a match-anything dot-star, a bare dot, a whitespace class and an
    empty group all passed. `propose_from_mistake` accepts whatever
    the model returns, so one generation emitting `.*` instead of the documented empty-pattern
    escape hatch mints a project-scoped guard that fires on every tool call, spends a context line
    each time, and promotes itself to `blocking` after three distinct sessions - which under
    `NEVERTWICE_GUARD_ENFORCE=1` denies every edit in the project."""
    try:
        rx = re.compile(pat)
    except re.error:
        return True
    if rx.search(""):                    # matches the empty string, so it matches anything
        return True
    return any(rx.search(ctrl) for ctrl in _NEUTRAL_CONTROLS)


def safe_pattern(pat: str) -> bool:
    if not pat or len(pat) > MAX_PATTERN:
        return False
    if _NESTED_QUANT.search(pat):        # cheap fast-reject for the obvious nested/alternation shapes
        return False
    try:
        re.compile(pat)
    except re.error:
        return False
    if _too_broad(pat):
        m.log(f"guard pattern rejected: it fires on ordinary text: {pat[:60]!r}")
        return False
    return _redos_safe(pat)              # authoritative, shape-agnostic: reject any real backtracker


def _guard_id(pattern: str, scope: dict, unless: str | None = None,
              when: str | None = None, unless_line: str | None = None) -> str:
    import hashlib                               # noqa: PLC0415 - off the hot path by design
    key = f"{pattern}|{scope.get('project','')}|{scope.get('path_glob','')}"
    if when:
        key += f"|?{when}"
    if unless:
        key += f"|!{unless}"
    if unless_line:
        key += f"|~{unless_line}"
    h = hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:8]
    return f"g-{h}"


def make_guard(pattern: str, message: str, *, project=None, path_glob=None, tool=None,
               born_from=(), date=None, unless: str | None = None,
               when: str | None = None, unless_line: str | None = None) -> dict | None:
    """Construct an advisory guard, or None if pattern or context predicates are unsafe/uncompilable."""
    if not safe_pattern(pattern) or not (message or "").strip():
        return None
    if when is not None and not safe_pattern(when):
        return None
    if unless is not None and not safe_pattern(unless):
        return None
    if unless_line is not None and not safe_pattern(unless_line):
        return None
    scope = {"project": (project or None), "path_glob": (path_glob or None),
             "tool": (tool or None)}
    guard = {
        "id": _guard_id(pattern, scope, unless=unless, when=when, unless_line=unless_line),
        "pattern": pattern,
        "message": message.strip()[:240],
        "scope": scope,
        "status": "advisory",
        "born_from": list(born_from),
        "born_date": date or datetime.now().strftime("%Y-%m-%d"),
        "corroborations": 0, "fired": 0, "helped": 0, "hurt": 0, "false_positives": 0,
        "seen_sessions": [], "delivered_sessions": [], "last_fired": "",
        "overrides": [],            # learned exceptions: (reason) the agent gave when overriding
        "oracle_history": [],
    }
    if when:
        guard["when"] = when
    if unless:
        guard["unless"] = unless
    if unless_line:
        guard["unless_line"] = unless_line
    return guard


def register(guards: list[dict], guard: dict) -> bool:
    """Add a guard to the ledger, deduped by id (pattern+scope). Returns True if new."""
    if guard is None:
        return False
    if any(g["id"] == guard["id"] for g in guards):
        return False
    guards.append(guard)
    return True


# ── the hot path: 0-token-until-fired check ───────────────────────────

def _glob_matches(path: str, glob: str) -> bool:
    """Separator-normalized glob match against the full path, its basename, and every
    relative tail. The old full-absolute-path fnmatch could never match a relative
    glob like `src/*.py` on Windows (`D:\\proj\\src\\x.py`), so directory-scoped
    guards existed, cost a check per PreToolUse, and protected nothing (review
    2026-08 P7)."""
    p = (path or "").replace("\\", "/")
    g = (glob or "").replace("\\", "/")
    if fnmatch.fnmatch(p, g):
        return True
    parts = [x for x in p.split("/") if x]
    # every relative tail: a/b/c.py -> b/c.py -> c.py
    return any(fnmatch.fnmatch("/".join(parts[i:]), g) for i in range(1, len(parts)))


def _scope_matches(g: dict, project, path, tool) -> bool:
    sc = g.get("scope", {})
    if sc.get("project") and sc["project"] != (project or ""):
        return False
    if sc.get("path_glob") and not (path and _glob_matches(str(path), sc["path_glob"])):
        return False
    sc_tool = sc.get("tool")
    if sc_tool:
        # Bash-scoped guards remain testable when a caller passes neither tool nor path
        # (e.g. `guards check "git push --force"`), while explicit Edit/Write/path stay refused.
        if tool is None and path is None and sc_tool == "Bash":
            return True
        if sc_tool != (tool or ""):
            return False
    return True


def _split_guard_lines(text: str) -> list[str]:
    """Split on ``\\r\\n``, ``\\r``, or ``\\n`` only so indices match ``tokenize``/``ast``."""
    parts = re.split(r"\r\n|\r|\n", text)
    if parts and parts[-1] == "" and len(parts) > 1:
        parts.pop()
    return [ln[:MAX_LINE_CHARS] for ln in parts] or [""]


def check(action_text: str, *, project=None, path=None, tool=None,
          guards: list[dict] | None = None, include_quiet: bool = False) -> list[dict]:
    """The hot path. Return the guards that fire for a proposed action - and NOTHING reaches
    context unless one matches (the token-economy core). Retired guards never fire;
    ``advisory-quiet`` guards stay silent unless ``include_quiet=True``. Each hit
    is `{id, status, message, scope}`; a `blocking` hit means the agent should stop and either
    comply or override-with-reason. Pure regex + lazy stdlib token/AST prefilter (no LLM, no
    network), so it is cheap enough to run before every action."""
    if not action_text:
        return []
    text = action_text[:MAX_CHECK_CHARS]
    lines = _split_guard_lines(text)
    if project:
        project = m.slug_project(project)
    guards = load_guards() if guards is None else guards
    hits = []
    _py_checked = False
    _py_ctx = None
    _guard_ast = None
    for g in guards:
        status = g.get("status")
        if status == "retired":
            continue
        if status == "advisory-quiet" and not include_quiet:
            continue
        if not _scope_matches(g, project, path, tool):
            continue
        try:
            unless_line = g.get("unless_line")
            when = g.get("when")
            unless = g.get("unless")
            if not any(re.search(g["pattern"], ln) for ln in lines):
                continue
            # Lazy stdlib token/AST prefilter runs BEFORE raw when/unless/unless_line so
            # comments or URLs like `# timeout=5` cannot suppress a real Python call.
            if not _py_checked:
                _py_checked = True
                _guard_ast = _sibling("guard_ast")
                if _guard_ast is not None and _guard_ast.is_python_context(path, tool, text):
                    _py_ctx = _guard_ast.analyze_python(text)
            if _py_ctx is not None:
                if not _guard_ast.match_survives_python_context(
                    g["pattern"], text, lines,
                    unless_line=unless_line, unless=unless, when=when, analysis=_py_ctx,
                ):
                    continue
            else:
                if unless_line:
                    if not any(re.search(g["pattern"], ln) and not re.search(unless_line, ln)
                               for ln in lines):
                        continue
                if when and not any(re.search(when, ln) for ln in lines):
                    continue
                if unless and any(re.search(unless, ln) for ln in lines):
                    continue
            hits.append({"id": g["id"], "status": g["status"],
                         "message": g["message"], "scope": g["scope"]})
        except (re.error, RecursionError):
            continue          # a corrupt pattern never breaks the hot path
    # blocking before advisory, so the caller sees the hard stops first
    hits.sort(key=lambda h: 0 if h["status"] == "blocking" else 1)
    return hits


# ── the Popperian feedback loop ───────────────────────────────────────

def _find(guards, guard_id):
    return next((g for g in guards if g["id"] == guard_id), None)


def feedback(guard_id: str, outcome: str, *, session_id=None, reason=None,
             guards: list[dict] | None = None, persist: bool = True) -> dict | None:
    """Record what happened after a guard fired and run the lifecycle.

    `outcome` is one of the five in `outcomes.OUTCOMES`:
      * 'prevented_failure' - it fired and a real repeat was demonstrably avoided.
      * 'accepted'          - the agent heeded it and changed course.
      * 'overridden'        - the agent proceeded anyway. A statement about **burden**.
      * 'false_positive'    - it fired on a case that was fine. About **correctness**.
      * 'unknown'           - recorded, counts for nothing, and stays visible as unresolved.
    The pre-D4 names `helped` and `corroborated` still work and map onto `accepted`.
    A `reason` given with an override or a false positive is stored as a learned exception.

    Both directions are calibrated on **distinct sessions**. Until D4 only promotion was: one
    frustrated session could retire a guard it could not have promoted, and a caller passing
    no session id could promote by repeating itself. Falsification must be at least as hard to
    fake as confirmation, so an outcome with no session id counts toward the rates and toward
    neither threshold.

    Returns the updated guard, or None if the id is unknown. An unrecognised outcome returns
    the guard unchanged rather than being silently filed as `unknown` - feedback that went
    nowhere should be visible to the caller.
    """
    owns = guards is None
    guards = load_guards() if owns else guards
    g = _find(guards, guard_id)
    if not g:
        return None

    _outcomes = _sibling("outcomes")
    if _outcomes is None:              # a flat install without outcomes.py keeps working
        return _legacy_feedback(g, outcome, session_id, reason, guards, persist and owns)

    name = _outcomes.record(g, outcome, session_id=session_id)
    if name is None:
        return g                       # unrecognised: nothing recorded, nothing decided
    if reason and name in ("overridden", "false_positive"):
        g["overrides"].append(reason.strip()[:200])

    _mirror_legacy_counters(g, _outcomes)
    decision = _outcomes.verdict(g, promote_at=K_PROMOTE, retire_at=M_RETIRE)
    if decision["action"] == "promote":
        g["status"] = decision["to"]
    elif decision["action"] == "demote":
        g["status"] = decision["to"]
        # A demotion consumes the evidence on BOTH sides, not just the opposing half.
        #
        # Clearing only the overrides looked right and produced a guard that could never
        # retire: the supporting sessions that earned `blocking` were still standing, so the
        # very next override re-promoted it, and the guard oscillated advisory<->blocking
        # forever. Demotion has to mean the corroborations were falsified - the guard proved
        # it did not deserve that rung, and it re-earns promotion from zero. Keeping the raw
        # counts is what preserves the history.
        sessions = _outcomes.block(g)["sessions"]
        sessions["against"] = []
        sessions["support"] = []
        g["demotions"] = int(g.get("demotions") or 0) + 1
    g["last_decision"] = decision

    g["confidence"] = _confidence(g)
    if persist and owns:
        def _put_back(rows) -> bool:
            target = _find(rows, guard_id)
            if target is None:
                return False
            target.clear()
            target.update(g)
            return True

        persist_under_lock(_put_back, LIFECYCLE_LOCK_S, required=True)
    return g


def record_oracle_outcome(
    guard_id: str,
    *,
    tests_passed: bool,
    followed: bool = True,
    override: bool = False,
    session_id: str | None = None,
    reason: str | None = None,
    guards: list[dict] | None = None,
    persist: bool = True,
) -> dict | None:
    """Automatic, fast, reversible oracle-gated ``helped``/``hurt`` update (V1.2).

    * ``override=True`` or (``followed=True`` and ``tests_passed=False``): increments ``hurt``,
      resets ``oracle_helped_since_hurt``, and auto-demotes one rung (``blocking`` -> ``advisory``
      only with a non-empty ``session_id``; ``advisory`` -> ``advisory-quiet``), clearing
      ``sessions["against"]`` so prior opposing sessions do not double-penalize.
    * ``followed=True`` and ``tests_passed=True``: records ``prevented_failure`` (``helped``) and
      increments ``oracle_helped_since_hurt``; when ``status == "advisory-quiet"`` and
      ``oracle_helped_since_hurt >= hurt``, auto-restores ``advisory``.
    * ``retired`` guards are left untouched (use :func:`restore_guard` explicitly).
    """
    owns = guards is None
    _outcomes = _sibling("outcomes")
    sid = (session_id or "").strip()

    def _apply(rows: list[dict]) -> tuple[dict | None, bool]:
        g = _find(rows, guard_id)
        if not g:
            return None, False
        old_status = g.get("status", "advisory")
        if old_status == "retired":
            return g, False
        hist = g.setdefault("oracle_history", [])
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

        if override or (followed and not tests_passed):
            g["hurt"] = int(g.get("hurt") or 0) + 1
            g["oracle_helped_since_hurt"] = 0
            outcome_name = "overridden" if override else "false_positive"
            if _outcomes is not None:
                _outcomes.record(g, outcome_name, session_id=session_id)
                _mirror_legacy_counters(g, _outcomes)
            else:
                g["false_positives"] = int(g.get("false_positives") or 0) + 1
            if reason:
                g.setdefault("overrides", []).append(reason.strip()[:200])
            demoted = False
            if old_status == "blocking":
                if sid:
                    g["prev_status"] = old_status
                    g["status"] = "advisory"
                    demoted = True
            elif old_status == "advisory":
                g["prev_status"] = old_status
                g["status"] = "advisory-quiet"
                demoted = True
            if demoted and _outcomes is not None:
                _sess = _outcomes.block(g)["sessions"]
                _sess["against"] = []
                _sess["support"] = []
            decision = {
                "action": "oracle_demote" if demoted else "hold",
                "to": g["status"],
                "because": (
                    f"oracle hurt={g['hurt']} ({outcome_name})"
                    if demoted
                    else f"oracle hurt={g['hurt']} ({outcome_name}): blocking demotion requires session_id"
                ),
            }
            g["last_decision"] = decision
            hist.append({"at": stamp, "event": outcome_name, "hurt": g["hurt"], "status": g["status"],
                         "reason": (reason or "")[:120]})
            del hist[:-20]
        elif followed and tests_passed:
            g["oracle_helped_since_hurt"] = int(g.get("oracle_helped_since_hurt") or 0) + 1
            if _outcomes is not None:
                _outcomes.record(g, "prevented_failure", session_id=session_id)
                _mirror_legacy_counters(g, _outcomes)
            else:
                g["helped"] = int(g.get("helped") or 0) + 1
            since_hurt = int(g.get("oracle_helped_since_hurt") or 0)
            hurt_val = int(g.get("hurt") or 0)
            if old_status == "advisory-quiet" and since_hurt >= max(1, hurt_val):
                g["prev_status"] = "advisory-quiet"
                g["status"] = "advisory"
                if _outcomes is not None:
                    _outcomes.block(g)["sessions"]["against"] = []
                decision = {
                    "action": "oracle_restore",
                    "to": "advisory",
                    "because": f"oracle_helped_since_hurt={since_hurt} >= hurt={hurt_val}",
                }
            else:
                decision = {
                    "action": "hold",
                    "to": g.get("status", "advisory"),
                    "because": f"oracle helped={g.get('helped', 0)} since_hurt={since_hurt} hurt={hurt_val}",
                }
            g["last_decision"] = decision
            hist.append({"at": stamp, "event": "prevented_failure", "helped": g.get("helped", 0),
                         "status": g["status"]})
            del hist[:-20]
        else:
            return g, False

        g["confidence"] = _confidence(g)
        return g, True

    if persist and owns:
        result_box: list[dict | None] = [None]

        def _locked(rows: list[dict]) -> bool:
            updated, dirty = _apply(rows)
            result_box[0] = updated
            return dirty

        persist_under_lock(_locked, LIFECYCLE_LOCK_S, required=True)
        return result_box[0]

    rows = load_guards() if owns else guards
    updated, _dirty = _apply(rows)
    return updated


def restore_guard(
    guard_id: str,
    *,
    reason: str = "manual restore",
    guards: list[dict] | None = None,
    persist: bool = True,
) -> dict | None:
    """Reversibly restore an ``advisory-quiet`` or ``retired`` guard back to ``advisory``."""
    owns = guards is None
    _outcomes = _sibling("outcomes")

    def _apply(rows: list[dict]) -> tuple[dict | None, bool]:
        g = _find(rows, guard_id)
        if not g:
            return None, False
        old_status = g.get("status", "advisory")
        if old_status not in ("advisory-quiet", "retired"):
            return g, False
        g["prev_status"] = old_status
        g["status"] = "advisory"
        g["hurt"] = 0
        g["oracle_helped_since_hurt"] = 0
        if _outcomes is not None:
            _sess = _outcomes.block(g)["sessions"]
            _sess["against"] = []
            _sess["support"] = []
        g["last_decision"] = {"action": "restore", "to": "advisory", "because": reason[:160]}
        hist = g.setdefault("oracle_history", [])
        hist.append({"at": datetime.now().strftime("%Y-%m-%d %H:%M"),
                     "event": "restore", "from": old_status, "reason": reason[:120]})
        del hist[:-20]
        return g, True

    if persist and owns:
        result_box: list[dict | None] = [None]

        def _locked(rows: list[dict]) -> bool:
            updated, dirty = _apply(rows)
            result_box[0] = updated
            return dirty

        persist_under_lock(_locked, LIFECYCLE_LOCK_S, required=True)
        return result_box[0]

    rows = load_guards() if owns else guards
    updated, _dirty = _apply(rows)
    return updated


def _mirror_legacy_counters(g: dict, _outcomes) -> None:
    """Keep the pre-D4 fields agreeing with the outcome block.

    `helped`, `false_positives`, `corroborations` and `seen_sessions` are read by the CLI
    listing, the dashboard, `why_fired` and any third-party script written against the old
    shape. Deriving them here rather than maintaining two tallies is what stops the two from
    disagreeing - which is the failure this whole task exists to prevent one level up.
    """
    acc = _outcomes.block(g)
    counts = acc["counts"]
    g["helped"] = sum(counts[k] for k in _outcomes.SUPPORT)
    g["false_positives"] = counts["false_positive"] + counts["overridden"]
    g["corroborations"] = len(acc["sessions"]["support"])
    g["seen_sessions"] = list(acc["sessions"]["support"])


def _legacy_decision(g, sid: str, side: str) -> dict:
    """What the pre-D4 arm just decided, in the shape the modern arm writes.

    One shape, because `why_fired`, the CLI listing and the dashboard read `last_decision`
    without knowing which arm produced it - and because an outcome that moved neither
    threshold should be visible to the caller rather than accepted in silence.
    """
    if not sid:
        return {"action": "hold", "to": None,
                "because": ("an outcome with no session id: counted in the totals, but it "
                            "moves neither threshold - falsification and confirmation are "
                            "both calibrated on distinct sessions")}
    return {"action": "hold", "to": g["status"],
            "because": (f"{g['corroborations']}/{K_PROMOTE} distinct supporting session(s), "
                        f"{len(g.get('retire_sessions') or [])}/{M_RETIRE} opposing "
                        f"({side} outcome recorded)")}


def _legacy_feedback(g, outcome, session_id, reason, guards, persist):
    """The pre-D4 lifecycle, kept for an install that ships guards.py without outcomes.py.

    Pre-D4 in its SHAPE - two counters and a session list instead of an outcome block - not
    in its RULE. `feedback`'s docstring says both directions are calibrated on distinct
    sessions and that a caller passing no session id can move neither; this arm counted an
    anonymous outcome toward the threshold in both directions. On a flat install any
    repetition - a loop, a retry, a script, a button pressed twice - therefore promoted an
    advisory guard to `blocking`, which is the status that stops an agent's tool call, and
    one frustrated caller could retire a guard the same way.

    The raw totals still count every outcome: `helped` and `false_positives` are what the
    confidence estimate, the CLI listing and the dashboard read, and anonymous feedback is
    still worth having. Only the THRESHOLDS are gated on distinct sessions, and
    `last_decision` - the same field the modern arm writes - says so, so an outcome that
    moved nothing is visible instead of silent.
    """
    sid = (session_id or "").strip()
    g.setdefault("retire_sessions", [])
    if outcome in ("helped", "corroborated", "accepted", "prevented_failure"):
        g["helped"] += 1 if outcome != "corroborated" else 0
        if sid and sid not in g["seen_sessions"]:
            g["seen_sessions"].append(sid)
            g["corroborations"] += 1
        if (g["status"] == "advisory" and g["corroborations"] >= K_PROMOTE
                and not g.get("pack")):
            g["status"] = "blocking"
        g["last_decision"] = _legacy_decision(g, sid, "supporting")
    elif outcome in ("false_positive", "overridden"):
        g["false_positives"] += 1
        if reason:
            g["overrides"].append(reason.strip()[:200])
        if sid and sid not in g["retire_sessions"]:
            g["retire_sessions"].append(sid)
        if len(g["retire_sessions"]) >= M_RETIRE:
            g["status"] = {"blocking": "advisory",
                           "advisory": "retired"}.get(g["status"], "retired")
            # Demotion consumes the evidence on both sides here too, as it does on the modern
            # arm: a guard that proved it did not deserve that rung re-earns it from zero.
            g["retire_sessions"] = []
            g["seen_sessions"] = []
            g["corroborations"] = 0
            g["false_positives"] = 0
        g["last_decision"] = _legacy_decision(g, sid, "opposing")
    else:
        return g
    g["confidence"] = _confidence(g)
    if persist:
        gid = g["id"]

        def _put_back(rows) -> bool:
            target = _find(rows, gid)
            if target is None:
                return False
            target.clear()
            target.update(g)
            return True

        persist_under_lock(_put_back, LIFECYCLE_LOCK_S, required=True)
    return g


def _confidence(g: dict) -> float:
    """The point estimate of 'fires correctly', for display and ranking only - never to gate
    the lifecycle, which the distinct-session counts do.

    It said "Wilson-ish" and was Laplace. It is Wilson now, over the *correctness* outcomes
    only: an override means the guard went unheeded, not that it was wrong, and folding the
    two together is how a guard that is right but annoying ends up looking inaccurate. The
    full interval and the override rate are in `outcomes.summary`; this stays a single float
    because the CLI listing, the dashboard and `why_fired` all read it as one.

    0.5 with no evidence is a deliberate prior, not a measurement - `summary()` reports that
    case as an undefined precision rather than as a number.
    """
    _outcomes = _sibling("outcomes")
    if _outcomes is None:                            # flat install: the old Laplace estimate
        pos, neg = g["helped"], g["false_positives"]
        n = pos + neg
        return 0.5 if n == 0 else round((pos + 1) / (n + 2), 3)
    counts = _outcomes.block(g)["counts"]
    pos = sum(counts[k] for k in _outcomes.SUPPORT)
    interval = _outcomes.wilson(pos, pos + counts["false_positive"])
    return 0.5 if interval["point"] is None else round(interval["point"], 3)


#: How long a ledger writer waits for the vault lock. `record_fired` runs on the PreToolUse path
#: before every Edit, Write, MultiEdit and Bash, so it waits briefly and gives up: `fired` is
#: telemetry by this module's own rule - it never touches the lifecycle and `support()` cannot see
#: it - and telemetry that blocks the agent is worse than a telemetry value that is one low.
#: `forget_delivery` runs at PreCompact, off the hot path, and can afford to wait.
FIRED_LOCK_S = 2.0
FORGET_LOCK_S = 15.0
#: The lifecycle and the inbox: a human or an agent recording a decision, never the hot path.
#: A lost write here is a lost decision, so these callers pass `required=True` and are told.
LIFECYCLE_LOCK_S = 15.0
#: The sleep-time generating pass and the CLI pack install: both merge a small set of new
#: guards into whatever the ledger holds now, so a short wait is enough.
GENERATE_LOCK_S = 15.0


class LedgerBusy(RuntimeError):
    """The vault lock could not be taken, so a write that must not be lost was not attempted.

    Raised only for `required=True` callers - the ones whose write is a decision rather than
    telemetry. `record_fired` keeps the boolean: a counter that is one low beats blocking the
    agent before every tool call.
    """


def persist_under_lock(mutate, timeout_s: float, *, required: bool = False) -> bool:
    """Apply `mutate` to a FRESHLY loaded ledger and write it, holding the vault lock.

    Every writer here was a read-modify-write over one JSON file with no lock: the caller loaded
    the ledger, mutated its own copy, and saved it whole, so two tool calls in flight lost one of
    the two updates - a delivery record silently dropped, and the same advisory re-injected for the
    rest of the session. Re-loading INSIDE the lock is what makes the other writer's change
    survive; mutating the caller's copy as well is what keeps the value it already holds correct.

    Returns False when the lock could not be taken in time, so the caller can say nothing was
    persisted rather than assume it was - or raises `LedgerBusy` when `required=True`, because a
    caller recording a DECISION must not report success for a write that never happened.

    Reentrant, because `acquire_lock` is not: `consolidate --apply` takes the vault lock and then
    runs writers that reach this door, and re-taking the lock against our own live pid can only
    spin out the timeout and write nothing. When we already hold it we do the work in place and
    leave the release to whoever opened the critical section - releasing here would hand it to
    another process mid-pass.
    """
    mine = not m.holds_lock()
    if mine and not m.acquire_lock(timeout_s=timeout_s):
        m.log("guards ledger: vault lock busy, nothing persisted this call")
        if required:
            raise LedgerBusy("vault lock busy - nothing was recorded; another writer is active")
        return False
    try:
        fresh = load_guards()
        if mutate(fresh):
            save_guards(fresh)
        return True
    finally:
        if mine:
            m.release_lock()


def record_fired(guard_ids, guards=None, persist=True, session=None) -> None:
    """Bump the fired counters for a set of hits in ONE pass and (at most) one atomic write -
    the telemetry behind `guards list`'s fired= column, distinct from the helped/false-positive
    verdict. Every check surface (the PreToolUse hot path, api.guards_check, the MCP tool)
    funnels through this, so there is a single implementation and no per-hit write amplification."""
    ids = set(guard_ids)
    if not ids:
        return
    guards = load_guards() if guards is None else guards
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    def _bump(rows) -> bool:
        touched = False
        for g in rows:
            if g.get("id") in ids:
                g["fired"] = g.get("fired", 0) + 1
                g["last_fired"] = stamp
            # Record WHICH session it was delivered to, so the same advisory is not
            # re-injected on every matching PreToolUse for the rest of the session. This is
            # delivery, not corroboration: a guard that merely MATCHED in K sessions has
            # earned nothing, and writing these ids into `seen_sessions` (the support list
            # `outcomes` seeds from) let the first feedback of any kind - a false positive
            # included - promote such a guard to blocking (review 2026-09-05). Support
            # sessions come only from feedback; `_mirror_legacy_counters` derives them.
                if session:
                    seen = g.get("delivered_sessions") or []
                    if session not in seen:
                        seen.append(session)
                        g["delivered_sessions"] = seen[-SEEN_SESSIONS_CAP:]
                touched = True
        return touched

    hit = _bump(guards)                 # the caller's own copy, so what it holds stays right
    if hit and persist:
        # persist regardless of who loaded the list: every check surface hands us the
        # ledger it already read (one load per event, critic 2026-07), and none of them
        # writes it back themselves - pass persist=False to batch externally. The write
        # re-reads under the lock so a concurrent tool call's delivery record is not lost.
        persist_under_lock(_bump, FIRED_LOCK_S)


# ── generation from mistakes (sleep-time, off the hot path) ───────────

# Well-known coding anti-patterns: if a mistake's text matches all the keywords, use the precise
# regex that matches the BUGGY construct (not the fix). This lifts the no-LLM generator from
# "coarse code-token" to real repeat-matching on the universal pitfalls, without any model. Each
# regex is ReDoS-safe (validated by safe_pattern before use). The LLM path still handles the
# long tail of project-specific mistakes; this just makes the offline floor genuinely useful.
_FLOAT_MONEY_PAT = (
    r"(?i)(?<![a-z])(?:price|cost|money|amount|total|fee|tax|cents?)(?![a-z])"
    r"[^=\n]{0,9}(?<![!=<>])=(?!=)\s*float\("
    r"|\bfloat\([^)\n]{0,24}(?<![a-z])(?:price|cost|money|amount|total|fee|tax|cents?)(?![a-z])"
)

_ANTIPATTERN_RULES = [
    (("sql", "f-string"), r"execute\s*\(\s*f[\"']"),
    (("sql", "format"), r"""execute\s*\(\s*(?:"[^"]*"|'[^']*')\s*(?:%|\.format\s*\()"""),
    (("float", "money"), _FLOAT_MONEY_PAT),
    (("float", "price"), _FLOAT_MONEY_PAT),
    (("json", "status"), r"\.json\(\)"),
    (("json", "response.ok"), r"\.json\(\)"),
    (("bare", "except"), r"except\s*:"),
    (("mutable", "default"), r"def\s+\w+\([^)]*=\s*(\[\s*\]|\{\s*\})"),
    (("mutat", "iterat"), r"\.(remove|pop|insert|discard)\s*\("),
    (("iterat", "modif"), r"\.(remove|pop|insert|discard)\s*\("),   # the mutating call, not any for-loop
    (("eval",), r"\beval\s*\("),
    (("exec(",), r"\bexec\s*\("),
    (("md5", "password"), r"\bhashlib\.(?:md5|sha1)\s*\("),
    (("shell", "true"), r"shell\s*=\s*True"),
    (("== none",), r"[!=]=\s*None\b"),
    (("isinstance",), r"\btype\s*\([^)]{1,40}\)\s*=="),
    (("os.system",), r"\bos\.system\s*\("),
    (("pickle",), r"pickle\.loads?\s*\("),
    (("yaml", "load"), r"yaml\.load\s*\("),
    (("verify", "false"), r"verify\s*=\s*False"),
    (("open(", "encoding"), r"\b(?:open\s*\([^)]+\)|(?:read|write)_text\s*\([^)]*\))"),
    (("open(", "context manager"), r"\bopen\s*\("),
    (("requests", "timeout"), r"\brequests\.(?:get|post|put|patch|delete|head|request)\s*\("),
    (("datetime.now", "naive"), r"\bdatetime\.now\s*\(\s*\)"),
    (("json.dumps", "ensure_ascii"), r"\bjson\.dumps\s*\("),
    (("cpu", "cuda"), r"(?:\btorch\.device\s*\(\s*['\"]cpu['\"]\s*\)|\.to\s*\(\s*['\"]cpu['\"]\s*\)|\bdevice\s*=\s*['\"]cpu['\"])"),
    (("git", "push", "--force"), r"\bgit\s+push\b[^\n;&|]*\s(?:--force(?!-with-lease)\b|-[a-zA-Z]*f\b)"),
    (("git", "add", "-a"), r"\bgit\s+add\b[^\n;&|]*\s(?:-(?:A|-all)(?=\s|$|[;&|])|\.(?=\s|$|[;&|]))"),
    (("len()", "empty"), r"/\s*len\s*\("),
    # Universal engineering/ops guard rules (V1.2, each paired in guard_exploits_v2.json).
    (("acquire_lock", "finally"), r"\bacquire_lock\s*\("),
    (("pip", "install", "venv"), r"\bpip3?\s+install\b"),
    (("cd", "compound"), r"\bcd\s+[^\n;&|]+&&"),
    (("sleep", "foreground"), r"\bsleep\s+(?:[3-9]\d|\d{3,})\b"),
    (("print", "token"), r"\bprint\s*\([^)\n]*\b(?:token|secret|api_?key|password)\b"),
    (("hardcoded", "key"), r"""['"](?:sk-|AIza|ghp_|AKIA)[A-Za-z0-9_-]{8,}['"]"""),
]

# Optional default scope (path_glob / tool) for anti-pattern rules whose hazard is context-specific.
_ANTIPATTERN_SCOPE = {
    r"\bpip3?\s+install\b": {"tool": "Bash"},
    r"\bcd\s+[^\n;&|]+&&": {"tool": "Bash"},
    r"\bsleep\s+(?:[3-9]\d|\d{3,})\b": {"tool": "Bash"},
}

# Context preconditions: when set, at least one scanned line must match.
_ANTIPATTERN_WHEN = {
    r"\.(remove|pop|insert|discard)\s*\(": r"^\s*(?:async\s+)?for\s+[^\n]+\bin\b[^\n]*:",
}

# Per-line safeguards: suppress only a matching line carrying the safeguard.
_ANTIPATTERN_UNLESS_LINE = {
    r"yaml\.load\s*\(": r"\bLoader\s*=\s*(?:yaml\.)?(?:Safe|CSafe|Base)Loader\b",
    r"\b(?:open\s*\([^)]+\)|(?:read|write)_text\s*\([^)]*\))": r"(?:\bencoding\s*=\s*(?!None\b)|\bopen\s*\([^,\n]+,\s*(?:mode\s*=\s*)?['\"][rwxat+]*b[rwxat+]*['\"])",
    r"\bopen\s*\(": r"\bwith\s+[^\n]*\bopen\s*\(",
    r"\brequests\.(?:get|post|put|patch|delete|head|request)\s*\(": r"\btimeout\s*=\s*(?!None\b)",
    r"\bdatetime\.now\s*\(\s*\)": r"(?:\.astimezone\s*\(|\.date\s*\(\s*\)|\.strftime\s*\(\s*['\"](?![^'\"]*%[HIpMSfzZTcX])[^'\"]*%[Yymd][^'\"]*['\"]\s*\))",
    r"\bjson\.dumps\s*\(": r"(?:\bensure_ascii\s*=\s*False\b|\bprint\s*\(\s*json\.dumps\s*\()",
    r"/\s*len\s*\(": r"(?:/\s*len\s*\(\s*([A-Za-z_]\w*)\s*\)\s+if\s+(?:len\s*\(\s*\1\s*\)|\1\b)[^\n]*\belse\b|max\s*\(\s*1\b|or\s+1\b)",
    r"\bpip3?\s+install\b": r"(?:(?:\.venv|\bvenv)[/\\][^\n]*\bpython(?:\.exe)?\b[^\n]*-m\s+pip\b|\b(?:Scripts[/\\]python|bin/python[\d.]*)[^\n]*-m\s+pip\b)",
    r"\bprint\s*\([^)\n]*\b(?:token|secret|api_?key|password)\b": r"^\s*print\s*\(\s*(?:len|bool)\s*\([^(),]+\)\s*\)\s*$",
}

# Cross-line safeguards: when present on any scanned line, suppress the matching antipattern hit.
_ANTIPATTERN_UNLESS = {
    r"\.json\(\)": r"(?:\braise_for_status\s*\(|\.ok\b|\bstatus_code\s*(?:==|!=|<|>|<=|>=|\bin\b))",
    r"(?:\btorch\.device\s*\(\s*['\"]cpu['\"]\s*\)|\.to\s*\(\s*['\"]cpu['\"]\s*\)|\bdevice\s*=\s*['\"]cpu['\"])": r"\bcuda\.is_available\s*\(",
    r"\.(remove|pop|insert|discard)\s*\(": r"(?:\bfor\s+[^\n]*\bin\s+(?:list|tuple|set)\s*\(|\bfor\s+[^\n]*\bin\s+[^\n]*(?:\.\s*copy\s*\(\s*\)|\[\s*:\s*\]))",
    r"/\s*len\s*\(": r"\bif\s+(?:not\s+[A-Za-z_]\w*\s*:|(?:not\s+)?len\s*\()",
    r"\bacquire_lock\s*\(": r"\bfinally\s*:",
}


def _antipattern_for(note: dict) -> str | None:
    """Match the mistake against the known anti-pattern rules (all keywords present in the
    combined text). Returns the precise buggy-construct regex, or None."""
    blob = f"{note.get('title','')} {note.get('desc','')} {note.get('prevention','')}".lower()
    for keywords, pat in _ANTIPATTERN_RULES:
        if all(kw in blob for kw in keywords) and safe_pattern(pat):
            return pat
    return None


# ── universal cold-start guard pack (weak-PC / cloud-agent, opt-in) ────
# High-precision pitfalls that are almost always a smell, so they are safe to fire on ANY
# project with NO history and NO model behind them. This is the weak-PC / cloud-agent story:
# with `NEVERTWICE_GUARD_PACK=1` the pack is seeded at the next consolidation (or right away
# via `python -m nevertwice.guards pack`), pure stdlib, zero network. Pack guards are advisory and NEVER promote to blocking (they must never box the
# agent in on a heuristic), and self-retire like any guard if they cry wolf. Every pattern here
# is ReDoS-safe (asserted by a test).
_UNIVERSAL_GUARDS = [
    (r"[!=]=\s*None\b", "compare with `is None` / `is not None`, not `==` / `!=`"),
    (r"\btype\s*\([^)]{1,40}\)\s*==", "use isinstance() for type checks, not `type(x) ==`"),
    (r"except\s*:", "catch a specific exception, not a bare `except:`"),
    (r"\beval\s*\(", "eval() on any dynamic input is remote code execution - avoid it"),
    (r"\bexec\s*\(", "exec() on any dynamic input is remote code execution - avoid it"),
    (r"\bos\.system\s*\(", "os.system runs a shell; use subprocess.run([...]) with a list"),
    (r"pickle\.loads?\s*\(", "pickle on untrusted data is remote code execution; prefer json"),
    (r"shell\s*=\s*True", "subprocess with shell=True and a string command is injection-prone"),
    (r"verify\s*=\s*False", "verify=False disables TLS certificate validation"),
    (r"yaml\.load\s*\(", "use yaml.safe_load(); yaml.load can construct arbitrary objects"),
    (r"hashlib\.(md5|sha1)\s*\(", "md5/sha1 are unsafe for passwords/signatures; use a strong KDF"),
]


def universal_pack() -> list[dict]:
    """Build the global cold-start guard pack (advisory, project-wide, non-promoting). Stdlib
    only, no model, no history - instant value on a fresh install or a weak machine."""
    out = []
    for pat, msg in _UNIVERSAL_GUARDS:
        g = make_guard(pat, msg, born_from=["universal-pack"])
        if g:
            g["pack"] = True                     # advisory-only: feedback() never promotes it
            out.append(g)
    return out


def ensure_universal_pack(guards: list[dict]) -> int:
    """Add any missing universal-pack guards to the ledger (idempotent). Returns count added."""
    return sum(1 for g in universal_pack() if register(guards, g))


# Distinctive code-like tokens that make a usable literal pattern, in preference order: a
# backtick-quoted symbol, a dotted call (`torch.device`), a quoted string literal ('cpu'),
# then an assert target. Case-insensitive. Used only when no LLM is up - the LLM path is the
# real generator (it is prompted to match the mistake-REPEAT; this fallback just matches the
# most distinctive code token mentioned, a coarser but safe net).
_CODEISH = re.compile(
    r"`([^`]{2,60})`"                                     # `backtick`
    r"|\b([A-Za-z_][\w]*\.[A-Za-z_][\w.]+)\b"             # dotted.call
    r"|'([A-Za-z_][\w./-]{1,40})'|\"([A-Za-z_][\w./-]{1,40})\""   # 'literal' / "literal"
    r"|\b(assert\s+[A-Za-z_][\w.\(\)\s=<>!]{2,40})",     # assert expr
    re.IGNORECASE)


_FILE_EXTS = frozenset((
    "py", "js", "ts", "tsx", "jsx", "json", "jsonl", "md", "txt",
    "yml", "yaml", "toml", "ini", "cfg", "env", "csv", "sql", "sh",
    "bat", "ps1", "html", "css", "exe", "dll", "log", "lock",
    "sqlite", "db", "xml",
))
_PROHIBIT_RE = re.compile(
    r"\b(?:never|avoid|do\s+not|don['\u2019]t|instead\s+of|not)\s+"
    r"(?!(?:forget|omit|skip|miss|ignore|drop|neglect|fail)\b)(?:\w+\s+){0,2}\Z",
    re.IGNORECASE,
)


def _is_bare_filename(cand: str) -> bool:
    """True for plain filenames like `helper.py` or `secrets.env`, not code calls."""
    if "." not in cand or "(" in cand or " " in cand:
        return False
    return cand.rsplit(".", 1)[-1].lower() in _FILE_EXTS


_CLI_SKIP_VERBS = frozenset((
    "cat", "type", "head", "tail", "more", "less", "print", "echo", "read",
    "open", "forget", "skip", "omit", "miss", "ignore", "drop", "fail",
    "neglect", "use", "run", "call", "do", "make", "set", "get", "the", "this",
    "that", "with", "from", "into", "your", "any", "all",
))
_CLI_PROHIBIT_LIST_RE = re.compile(
    r"\b(?:never|do\s+not|don['\u2019]t|avoid)\s+(?:run(?:ning)?|exec(?:ute|uting)?|invoke|invoking)\s+"
    r"([a-z][a-z0-9_-]{1,20})\s+([a-z][a-z0-9_-]{1,20}(?:\s*/\s*[a-z][a-z0-9_-]{1,20})*)",
    re.IGNORECASE,
)
_CLI_SLASH_FLAG_RE = re.compile(
    r"(?<![/\w.-])([a-z][a-z0-9_-]{2,20})\s+/([A-Za-z][A-Za-z0-9_]{0,8})\b"
)
_CLI_RM_RF_RE = re.compile(
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+(?:[\w./-]+/)?([A-Za-z_][A-Za-z0-9_-]{2,32})\b"
)
_CLI_GIT_BRANCH_RE = re.compile(
    r"\b(?:commit|push|checkout|switch)(?:\s+\w+){0,3}\s+(?:on|to|directly\s+to)?\s*"
    r"(master|main|prod|production|release)\b",
    re.IGNORECASE,
)
_ENV_PAIR_RE = re.compile(
    r"\b([A-Z][A-Z0-9_]{4,})\b[^\n]{0,36}\b(?:without|alone|missing)\b[^\n]{0,36}\b([A-Z][A-Z0-9_]{4,})\b"
)
_SAFEGUARD_FINALLY_RE = re.compile(
    r"\b([A-Za-z_][\w.]{2,40})\s*\(\s*\)\s+[^\n]{0,32}\bwithout\b[^\n]{0,40}\bfinally\b",
    re.IGNORECASE,
)
_CALL_MENTION_RE = re.compile(r"\b([A-Za-z_][\w.]*)\s*\(")


def _infer_path_glob(note: dict) -> str | None:
    """Infer a coarse role-based ``path_glob`` from a mistake note without repo hardcodes."""
    blob = f"{note.get('title', '')} {note.get('desc', '')}".lower()
    if re.search(r"\b(?:on|in|for|from)\s+(?:the\s+)?hook\b|\bhook\s+(?:hot\s+path|stdout|path)\b", blob):
        return "*hook*.py"
    if re.search(r"\btests?\b[^\n]{0,24}\b(?:pinned|leaked|isolated|fixture|sandbox)\b", blob):
        return "*test*.py"
    return None


def _extract_cli_prohibition(note: dict) -> tuple[str, dict] | None:
    """Synthesize a Bash-scoped guard from general CLI prohibitions in a mistake note.

    Explicitly excludes ``cat``/``type``/dotfiles so bare-filename notes stay ignored.
    """
    title = note.get("title", "") or ""
    desc = note.get("desc", "") or ""
    prev = note.get("prevention", "") or ""
    combined = f"{title}\n{desc}\n{prev}"

    # 1. Explicit "never run <cmd> <sub1> / <sub2> / ..." list.
    for mo in _CLI_PROHIBIT_LIST_RE.finditer(f"{prev}\n{title}\n{desc}"):
        cmd = mo.group(1).lower()
        if cmd in _CLI_SKIP_VERBS or cmd.startswith("."):
            continue
        subs = [s.strip().lower() for s in mo.group(2).split("/") if s.strip()]
        subs = [s for s in subs if s and s not in _CLI_SKIP_VERBS and not s.startswith(".")]
        if not subs:
            continue
        sub_alt = "|".join(re.escape(s) for s in subs)
        pat = rf"\b{re.escape(cmd)}\s+(?:{sub_alt})\b" if len(subs) > 1 else rf"\b{re.escape(cmd)}\s+{sub_alt}\b"
        if safe_pattern(pat):
            return pat, {"tool": "Bash"}

    # 2. Destructive recursive delete of a named directory (e.g. `rm -rf <dir>`).
    mo = _CLI_RM_RF_RE.search(f"{title}\n{desc}")
    if mo:
        target = mo.group(1)
        if target.lower() not in _CLI_SKIP_VERBS:
            pat = rf"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\b[^\n]*\b{re.escape(target)}\b"
            if safe_pattern(pat):
                return pat, {"tool": "Bash"}

    # 3. Single-slash CLI switch mistake (e.g. MSYS path-mangled `<cmd> /PID`).
    if re.search(r"//[A-Za-z]", prev):
        for mo in _CLI_SLASH_FLAG_RE.finditer(f"{title}\n{desc}"):
            cmd, flag = mo.group(1).lower(), mo.group(2)
            if cmd in _CLI_SKIP_VERBS or cmd.startswith("."):
                continue
            pat = rf"\b{re.escape(cmd)}\s+/[A-Za-z]"
            if safe_pattern(pat):
                return pat, {"tool": "Bash"}

    # 4. Direct commit/push/checkout on a protected branch name.
    mo = _CLI_GIT_BRANCH_RE.search(f"{title}\n{desc}")
    if mo and re.search(r"\bgit\b|\bbranch\b|\bcommit\b|\bpush\b", combined, re.IGNORECASE):
        br = re.escape(mo.group(1).lower())
        pat = rf"\bgit\s+(?:checkout|switch)\s+{br}\b|\bgit\s+push\s+\S+\s+{br}\b"
        if safe_pattern(pat):
            return pat, {"tool": "Bash"}

    return None


def _extract_safeguarded_call(note: dict) -> tuple[str, dict] | None:
    """Synthesize a guard with an automatic ``unless`` / ``unless_line`` safeguard."""
    title = note.get("title", "") or ""
    desc = note.get("desc", "") or ""
    prev = note.get("prevention", "") or ""
    text = f"{title}\n{desc}"
    path_glob = _infer_path_glob(note)

    # 1. Paired uppercase env/config invariants: `ENV_A without ENV_B`.
    mo = _ENV_PAIR_RE.search(text)
    if mo:
        env_a, env_b = mo.group(1), mo.group(2)
        if env_a != env_b:
            alt_helpers = re.findall(r"\b([A-Za-z_]\w*\.[A-Za-z_]\w*)\s*\(\s*\)", prev)
            unless_parts = [re.escape(env_b)] + [re.escape(h) for h in alt_helpers[:2]]
            pat = rf"\b{re.escape(env_a)}\b"
            if safe_pattern(pat):
                opts = {"unless": rf"\b(?:{'|'.join(unless_parts)})\b"}
                if path_glob:
                    opts["path_glob"] = path_glob
                return pat, opts

    # 2. Resource call requiring `finally:` block.
    mo = _SAFEGUARD_FINALLY_RE.search(text)
    if mo:
        fn = mo.group(1)
        if not _is_bare_filename(fn):
            pat = rf"\b{re.escape(fn)}\s*\("
            if safe_pattern(pat):
                opts = {"unless": r"\bfinally\s*:"}
                if path_glob:
                    opts["path_glob"] = path_glob
                return pat, opts

    # 3. Context-scoped `hook` hot-path call warnings (e.g. `time.sleep`, `print`).
    if path_glob == "*hook*.py":
        for mo in _CALL_MENTION_RE.finditer(f"{title} {desc}"):
            fn = mo.group(1)
            if fn.lower() in _CLI_SKIP_VERBS and fn.lower() != "print":
                continue
            if _is_bare_filename(fn):
                continue
            if fn == "print" and re.search(r"\bstdout\b|\bjson\b", text, re.IGNORECASE):
                pat = r"\bprint\s*\("
                if safe_pattern(pat):
                    return pat, {
                        "path_glob": path_glob,
                        "unless_line": r"(?:\bjson\.dumps\s*\(|\bfile\s*=\s*sys\.stderr\b)",
                    }
            if "." in fn:
                pat = rf"\b{re.escape(fn)}\s*\("
                if safe_pattern(pat):
                    return pat, {"path_glob": path_glob}

    return None


def _deterministic_spec(note: dict) -> tuple[str, dict] | None:
    """Return ``(pattern, opts)`` from rules, general synthesizers, or code-token fallback."""
    rule = _antipattern_for(note)
    if rule:
        sc = _ANTIPATTERN_SCOPE.get(rule) or {}
        return rule, {
            "path_glob": sc.get("path_glob"),
            "tool": sc.get("tool"),
            "when": _ANTIPATTERN_WHEN.get(rule),
            "unless": _ANTIPATTERN_UNLESS.get(rule),
            "unless_line": _ANTIPATTERN_UNLESS_LINE.get(rule),
        }
    syn = _extract_safeguarded_call(note)
    if syn:
        return syn
    cli_syn = _extract_cli_prohibition(note)
    if cli_syn:
        return cli_syn
    pat = _deterministic_token_pattern(note)
    if pat:
        return pat, {"path_glob": _infer_path_glob(note)}
    return None


_BUGGY_CLAUSE_RE = re.compile(r"\bBuggy:\s*`([^`]{3,90})`")
_NON_BUG_CLAUSE_RE = re.compile(r"\b(?:Fix:\s*\+?|Cmd:)\s*`[^`]*`")


def _deterministic_token_pattern(note: dict) -> str | None:
    """Fallback: lift the most distinctive buggy code token from the mistake.

    For ``code-episodic`` notes whose ``desc`` holds structured ``Buggy: `...` `` /
    ``Fix: + `...` `` / ``Cmd: `...` `` clauses, prefer ``Buggy:`` directly and scrub
    ``Fix:``/``Cmd:`` clauses before general scanning so guards never invert onto fixes.
    """
    desc = note.get("desc", "") or ""
    bug_mo = _BUGGY_CLAUSE_RE.search(desc)
    if bug_mo:
        bug_cand = bug_mo.group(1).strip()
        if bug_cand and len(bug_cand) >= 3 and not _is_bare_filename(bug_cand):
            pat = re.escape(bug_cand)
            if safe_pattern(pat):
                return pat
    for fname in ("desc", "title", "prevention"):
        text = note.get(fname, "") or ""
        is_prev = fname == "prevention"
        if fname == "desc":
            text = _NON_BUG_CLAUSE_RE.sub(" ", text)
        best = None
        for mobj in _CODEISH.finditer(text):
            cand = next((g for g in mobj.groups() if g), "").strip()
            if not cand or _is_bare_filename(cand):
                continue
            if is_prev and not mobj.group(5):
                prefix = re.split(r"[.;\n]", text[max(0, mobj.start() - 48):mobj.start()])[-1]
                if not _PROHIBIT_RE.search(prefix):
                    continue
            if best is None or len(cand) > len(best):
                best = cand
        if best and len(best) >= 3:
            pat = re.escape(best)
            if safe_pattern(pat):
                return pat
    return None


def _deterministic_pattern(note: dict) -> str | None:
    """A no-LLM fallback returning just the pattern string (kept for callers/tests)."""
    spec = _deterministic_spec(note)
    return spec[0] if spec else None


_GEN_PROMPT = """You convert a past coding MISTAKE into a guard that fires when an agent is about to repeat it. Output ONLY JSON: {{"pattern": "<a SHORT safe Python regex matching the about-to-be-written code/command that would repeat the mistake>", "message": "<one sentence: the risk + what to do instead>"}}. The regex must be specific (avoid matching unrelated code), under 120 chars, with NO nested quantifiers. If you cannot make a precise pattern, output {{"pattern": "", "message": ""}}.

MISTAKE: {title}
WHAT HAPPENED: {desc}
PREVENTION: {prevention}
"""


def propose_from_mistake(note: dict, *, use_llm: bool = True) -> dict | None:
    """Turn one mistake-note meta into an advisory guard. Tries the LLM (specific regex +
    message) and falls back to a deterministic literal pattern. Returns None if neither
    yields a safe pattern. Off the hot path - called at consolidation."""
    project = note.get("project")
    if use_llm and m.llm_available() and not m.is_local_only(project):
        try:
            res = m.generate_json(_GEN_PROMPT.format(
                title=note.get("title", ""), desc=(note.get("desc") or "")[:400],
                prevention=(note.get("prevention") or "")[:400]), project=project)
        except Exception:
            res = {}
        pat = (res or {}).get("pattern", "").strip()
        msg = (res or {}).get("message", "").strip()
        if pat and msg and safe_pattern(pat):
            return make_guard(pat, msg, project=project, born_from=[note.get("stem", "")])
    # deterministic fallback
    spec = _deterministic_spec(note)
    if spec:
        pat, opts = spec
        msg = (note.get("prevention") or note.get("title") or "past mistake")[:200]
        return make_guard(pat, f"past mistake: {msg}", project=project,
                          path_glob=opts.get("path_glob"), tool=opts.get("tool"),
                          born_from=[note.get("stem", "")],
                          when=opts.get("when"),
                          unless=opts.get("unless"),
                          unless_line=opts.get("unless_line"))
    return None


def generate_from_vault(project=None, *, min_recurrence=1, limit=None, use_llm=True) -> int:
    """Build guards from the vault's mistake notes (highest-recurrence first) and add any new
    ones to the ledger. Returns how many guards this call actually WROTE - not how many it
    minted, which is the same number only while nothing else writes the ledger meanwhile.
    Idempotent (dedup by id). This is the sleep-time pass; the hot-path `check()` only ever
    reads the resulting ledger."""
    notes = m._iter_project_notes(m.slug_project(project)) if project else m._iter_all_notes()
    mistakes = [n for n in notes if n.get("ntype") == "mistake"
                and n.get("recurrence", 1) >= min_recurrence
                and (n.get("prevention") or n.get("desc"))]
    mistakes.sort(key=lambda n: -n.get("recurrence", 1))
    if limit:
        mistakes = mistakes[:limit]
    guards = load_guards()
    known = {g["id"] for g in guards}
    added = 0
    if os.environ.get("NEVERTWICE_GUARD_PACK", "").strip() not in ("", "0", "false", "no"):
        added += ensure_universal_pack(guards)        # opt-in cold-start pack (weak-PC / no model)
    for n in mistakes:
        if any(n.get("stem", "") in g.get("born_from", []) for g in guards):
            continue                                  # already distilled this mistake
        g = propose_from_mistake(n, use_llm=use_llm)
        # F6, per unit of work: consolidate --apply runs this whole loop under the vault lock
        # and one call can cost ~33 s on the Ollama fallback, so a store with a large
        # undistilled backlog crosses the LOCK_STALE_S*10 ceiling and a concurrent hook
        # reclaims a lock whose holder is still working. refresh_lock() is a no-op when we
        # do not hold the lock, so the hot-path and CLI callers are unaffected.
        m.refresh_lock()
        if register(guards, g):
            added += 1
    if added:
        # This pass loads the ledger, spends up to ~33 s per mistake in the model, and used to
        # save its own snapshot whole - so its write window was the WHOLE loop (6105 s for a
        # 185-mistake backlog) and every decision recorded inside it, a promotion or a retire
        # or a delivery record, was overwritten on the way out. Merge only what this pass
        # minted into a freshly loaded ledger instead; `register` dedups by id, so nothing
        # this pass added is lost and nothing another writer recorded is.
        minted = [g for g in guards if g["id"] not in known]
        landed = [0]

        def _merge(rows) -> bool:
            # What LANDED, not what the snapshot would have added: the merge runs against the
            # ledger as it is at write time, so another writer can install part of this pass's
            # work while this pass is still in the model, and `register` refuses that id by
            # returning False. Counting `added` reported guards this call did not add.
            landed[0] = sum(1 for g in minted if register(rows, g))
            return landed[0] > 0

        if not persist_under_lock(_merge, GENERATE_LOCK_S):
            # Idempotent by construction: nothing was written, so say so rather than report a
            # count that is only in memory. The next pass regenerates these from the notes.
            m.log(f"guards: {added} generated but not persisted (vault lock busy)")
            return 0
        return landed[0]
    return added


# ── CLI ───────────────────────────────────────────────────────────────

def _print_hits(hits, *, why=False, text="", project=None, deep=False, as_json=False):
    """Render the hits. `why=True` renders the full WhyFired object through
    `why_fired.render`, which the MCP surface also calls - one formatter, so the two cannot
    drift into giving different answers to the same question (GOAL D3)."""
    if as_json:
        import json
        wf = _sibling("why_fired")
        print(json.dumps(wf.explain_hits(hits, text, project=project, deep=deep)
                         if (wf and hits) else hits, indent=2, ensure_ascii=False))
        return
    if not hits:
        print("ok - no guard fires for this action.")
        return
    wf = _sibling("why_fired") if why else None
    explained = (wf.explain_hits(hits, text, project=project, deep=deep)
                 if wf is not None else [])
    if explained:
        for entry in explained:
            print(wf.render(entry))
    else:
        for h in hits:
            tag = "BLOCK" if h["status"] == "blocking" else "warn "
            print(f"  [{tag}] ({h['id']}) {h['message']}")
        if why and wf is None:
            print("  (--why is unavailable: why_fired.py is not present in this install)")
    if any(h["status"] == "blocking" for h in hits):
        print("  → a blocking guard fired. Comply, or override: "
              "guards feedback <id> false_positive --reason \"...\"")


def main():
    argv = sys.argv[1:]
    if not argv:
        print("usage: guards check <text> [--why] [--json] [--deep] | list | "
              "feedback <id> <helped|false_positive> [--reason ..] | "
              "generate [--project P] [--limit N] | pack [--count]")
        return
    cmd = argv[0]
    if cmd == "pack" and "--count" in argv:
        # read-only: the size of the shipped pack, for the evidence register. `pack` alone
        # installs it into the live ledger, which is not something a claim's command may do.
        print(len(_UNIVERSAL_GUARDS))
        # `--out FILE` writes what was printed. Printing it was enough for a person and not for
        # the register: `tools/remeasure.py --restore` reads a value through a pointer into an
        # artifact, and with nothing on disk this number has been restored BY HAND at four
        # campaigns in a row, each time by someone reading stdout (audit 2026-09-22).
        if "--out" in argv:
            i = argv.index("--out")
            if i + 1 >= len(argv):
                print("--out needs a path", file=sys.stderr)
                return
            import json as _json                                        # noqa: PLC0415
            _p = Path(argv[i + 1])
            _p.parent.mkdir(parents=True, exist_ok=True)
            _p.write_text(_json.dumps({"universal_pack_size": len(_UNIVERSAL_GUARDS),
                                       "patterns": [p for p, _m in _UNIVERSAL_GUARDS]},
                                      indent=1, ensure_ascii=False),
                          encoding="utf-8", newline="\n")
            print("wrote", _p)
        return
    if cmd == "pack":
        # Report what LANDED, not what a snapshot would have added: the merge runs against the
        # ledger as it is at write time, so another writer may have installed part of the pack
        # between the two.
        landed = [0]

        def _install(rows) -> bool:
            landed[0] = ensure_universal_pack(rows)
            return landed[0] > 0

        if not persist_under_lock(_install, GENERATE_LOCK_S):
            print("vault lock busy - the pack was not installed; try again.", file=sys.stderr)
            return 1
        print(f"universal guard pack: {landed[0]} added, {len(_UNIVERSAL_GUARDS)} total "
              f"(advisory, global) → {_ledger_path()}")
        return
    if cmd == "check":
        text = argv[1] if len(argv) > 1 and not argv[1].startswith("--") else ""
        project = m.argval(argv, "project")
        hits = check(text, project=project, path=m.argval(argv, "path"),
                     tool=m.argval(argv, "tool"))
        _print_hits(hits, why="--why" in argv, text=text, project=project,
                    deep="--deep" in argv, as_json="--json" in argv)
    elif cmd == "list":
        guards = load_guards()
        live = [g for g in guards if g["status"] != "retired"]
        print(f"{len(live)} live guard(s) ({len(guards)} total incl. retired):")
        _outcomes = _sibling("outcomes")
        for g in sorted(guards, key=lambda x: (x["status"], -x["fired"])):
            earned = ""
            if _outcomes is not None:
                s = _outcomes.summary(g)
                p, o = s["precision"], s["override_rate"]
                # `fired` stays on the line but never enters `earned`: how often a pattern
                # matched is not evidence that the warning was worth reading.
                earned = (f" prec={p['point']}[{p['low']}-{p['high']}]"
                          if p["point"] is not None else " prec=-")
                earned += f" override={o['point']}" if o["point"] is not None else " override=-"
                earned += (f" sessions={s['distinct_sessions']['support']}+"
                           f"/{s['distinct_sessions']['against']}-")
            print(f"  ({g['id']}) [{g['status']:14}] fired={g['fired']}{earned}"
                  f"  {g['message'][:60]}")
    elif cmd == "feedback":
        gid = argv[1] if len(argv) > 1 else ""
        outcome = argv[2] if len(argv) > 2 else ""
        try:
            g = feedback(gid, outcome, reason=m.argval(argv, "reason"))
        except LedgerBusy as e:
            # The lifecycle write is `required`, so a busy lock raises rather than let any
            # surface report a decision that was not written. For a person at a terminal the
            # answer is that sentence and an exit code to retry on - not a traceback.
            print(f"vault lock busy - {gid} was NOT updated: {e}", file=sys.stderr)
            return 1
        print(f"updated {gid}: status={g['status']} corroborations={g['corroborations']} "
              f"fp={g['false_positives']}" if g else f"no such guard: {gid}")
    elif cmd == "generate":
        lim = m.argval(argv, "limit")
        n = generate_from_vault(m.argval(argv, "project"),
                                limit=int(lim) if lim else None)
        print(f"added {n} new guard(s) → {_ledger_path()}")
    else:
        print(f"unknown command: {cmd}")


def already_delivered(guard: dict, session: str | None) -> bool:
    """True when this guard already fired for this session.

    Callers use it to stay silent on a repeat. A guard that has said its piece once has
    said it; repeating the same advisory on every matching tool call in a session is pure
    token cost with no new information. Read from `delivered_sessions`, never from the
    support list: the two mean different things (see `record_fired`).
    """
    if not session:
        return False
    return session in (guard.get("delivered_sessions") or ())


def forget_delivery(session: str | None, guards=None, persist=True) -> int:
    """Drop `session` from every guard's delivery record; returns how many changed.

    PreCompact calls this: compaction wipes an advisory out of the agent's context, so a
    suppression keyed on the session id would keep the guard silent for the rest of the
    session precisely when its warning is no longer in front of the agent.
    """
    if not session:
        return 0
    guards = load_guards() if guards is None else guards

    def _drop(rows) -> int:
        n = 0
        for g in rows:
            seen = g.get("delivered_sessions") or []
            if session in seen:
                g["delivered_sessions"] = [s for s in seen if s != session]
                n += 1
        return n

    changed = _drop(guards)             # the caller's own copy
    if changed and persist:
        persist_under_lock(_drop, FORGET_LOCK_S)
    return changed


# The guard is the LAST statement in the file on purpose: run as a script it used to
# sit above `already_delivered`/`forget_delivery`, so `main()` ran in a module whose
# last two functions did not exist yet - a NameError waiting for the first command
# that reached them. `sys.exit` and not a bare call: every non-zero return here is a
# write that did NOT happen (a busy vault lock), and a return value main() drops is an
# exit code of 0 - a script branching on $? reads "written" from a run that wrote nothing.
if __name__ == "__main__":
    sys.exit(main())
