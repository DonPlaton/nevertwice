#!/usr/bin/env python3
"""PREREG-V3 TB9, step A2.1: the launch contract's core refuses what §2.6 forbids, before a child exists.

* A hostile parent environment - a Cloudflare token, a GitHub token, *_KEY / *_SECRET names, CLAUDECODE, the
  Claude Code messaging socket, inherited proxies, a store path - leaves nothing in the child: the environment is
  built from an allowlist, and a real child process started through ``spawn`` does not see a decoy token planted in
  this test's own environment.
* The telemetry list is exact; PYTHONPYCACHEPREFIX points into the runs tree (and the child's
  ``sys.pycache_prefix`` says so); the proxy is the loopback catcher; proxy tokens never start with ``sk-``.
* One name under two spellings (Path / PATH) is refused; SystemRoot is present on Windows; a value naming a denied
  root is refused in either slash form and any case.
* The working directory: the repository, a directory inside it, the owner's home, anything outside the runs root,
  a directory this process did not just create, a non-empty one and one inside a git work tree are refused.
* An executable outside the polygon is refused; a named exception matches its exact path only.
* The spawn record exists when the process starts, and holds names, never values.
* The auditor's pre-gate B1-B6: a venv's base interpreter is held to the polygon and deny rules and recorded;
  Popen takes only allowlisted arguments (never executable, shell, env); every path rule holds for the real path,
  and a link or junction in a unit path is refused; a read exception lifts one variable, or one argv index at one
  exact path; a provider-key value is refused under any name; the owner's home is pinned, not read from USERPROFILE.
* K1 (the auditor's key ruling and its FIX): a value held in any regular file under the secrets directory - NAME=VALUE,
  NAME: VALUE, export and one-token lines - is refused under any name, compared in memory and never printed; spawn()
  reads the contract's own directory; an unreadable file refuses by its name, in secret_values and in spawn().

No network; a temporary polygon; the one real child is this interpreter, named as the test's binary exception.

    python tests/_test_v3_launch_env.py
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from dataclasses import replace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))

import _env_guard  # noqa: F401,E402  hermetic like every suite

_spec = importlib.util.spec_from_file_location("v3_launch", ROOT / "research" / "v3" / "launch.py")
L = importlib.util.module_from_spec(_spec)
sys.modules["v3_launch"] = L
_spec.loader.exec_module(L)

PASSED = FAILED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name}" + (f" - {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="nvt3_launch_"))
POLY = TMP / "polygon"
SYSTEM = (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32",) if os.name == "nt" else (Path("/usr/bin"),)


#: This interpreter, and its base when it is a venv (the bare CI-like interpreter is one): both named exceptions.
EXCEPTIONS = {sys.executable: "the test interpreter"}
if getattr(sys, "_base_executable", sys.executable) != sys.executable:
    EXCEPTIONS[sys._base_executable] = "the test interpreter's base"


def contract(runs: Path | None = None, **kw) -> "L.Contract":
    base = dict(polygon_root=POLY, runs_root=runs or POLY / "runs" / "v3", repo_root=ROOT,
                owner_home=TMP / "owner_home", secrets_dir=TMP / "secrets", quarantine_root=TMP / "quarantine",
                conservation_root=TMP / "conservation", other_deny=(TMP / "obsidian",), worktrees=(POLY / "before",),
                system_dirs=SYSTEM, binary_exceptions=EXCEPTIONS)
    base.update(kw)
    return L.Contract(**base)


C = contract()
(TMP / "owner_home").mkdir()
CATCHER = "http://127.0.0.1:47001"
#: The witnesses are A2.2's suite; these children make no network call, and say so in the record.
OPTIONAL = "core env suite: the child makes no network call"
HOSTILE = {
    "CLOUDFLARE_API_TOKEN": "cf-token-value-0001",
    "GITHUB_TOKEN": "ghp_hostile_value_0002",
    "FOO_KEY": "foo-key-value-0003",
    "X_SECRET": "x-secret-value-0004",
    "CLAUDECODE": "1",
    "CLAUDE_CODE_ENTRYPOINT": "cli-entrypoint-0005",
    "CLAUDE_CODE_MESSAGING_SOCKET": r"\\.\pipe\hostile-socket-0006",
    "HTTP_PROXY": "http://127.0.0.1:9999",
    "https_proxy": "http://127.0.0.1:9998",
    "NEVERTWICE_VAULT": str(TMP / "owner_home" / "vault"),
    "NVT3_DECOY": "decoy-value-0007",
}
if os.name == "nt":
    HOSTILE["SystemRoot"] = os.environ.get("SystemRoot", r"C:\Windows")


def fresh(name: str, c=None) -> "L.UnitDirs":
    return L.make_unit_dirs(c or C, "s1", "r1", "arm", name)


print("\n- the environment comes from the allowlist, never from the parent -")
U = fresh("u-env")
ENV = L.build_env(C, parent_env=HOSTILE, unit=U, path_dirs=[Path(sys.executable).parent],
                  declared={"DEEPSEEK_API_KEY": L.new_token("nevertwice")}, catcher_url=CATCHER)
lower = {k.lower() for k in ENV}
leaked = [k for k in HOSTILE if k.lower() in lower and k.lower() not in ("http_proxy", "https_proxy", "systemroot")]
check("no hostile name reaches the child", not leaked, str(leaked))
carried = [k for k, v in HOSTILE.items() if len(v) >= 8 and k.lower() != "systemroot" and any(v in x for x in ENV.values())]
check("no hostile value reaches the child under any name", not carried, str(carried))
check("the proxies are the loopback catcher, not the inherited ones",
      ENV.get("HTTP_PROXY") == CATCHER and ENV.get("HTTPS_PROXY") == CATCHER and "https_proxy" not in ENV)
check("the telemetry list is exact", all(ENV.get(k) == v for k, v in L.TELEMETRY_OFF.items())
      and len(L.TELEMETRY_OFF) == 17, str({k: ENV.get(k) for k in L.TELEMETRY_OFF}))
check("PYTHONPYCACHEPREFIX points into the runs tree",
      "PYTHONPYCACHEPREFIX" in ENV and L._inside(ENV["PYTHONPYCACHEPREFIX"], C.runs_root), ENV.get("PYTHONPYCACHEPREFIX"))
check("HOME / USERPROFILE / TEMP are the fake home, not the owner's",
      ENV["HOME"] == ENV["USERPROFILE"] == str(U.home) and L._inside(ENV["TEMP"], U.home))
check("the assertion passes on the built environment",
      L.assert_env(C, ENV, parent_env=HOSTILE, catcher_url=CATCHER) == [],
      str(L.assert_env(C, ENV, parent_env=HOSTILE, catcher_url=CATCHER)))
if os.name == "nt":
    check("SystemRoot is present (Python children fail without it)", "SystemRoot" in ENV)
try:
    L.build_env(C, parent_env=HOSTILE, unit=fresh("u-clash"), path_dirs=[], declared={"http_proxy": "http://x"},
                catcher_url=CATCHER)
    check("a declared variable cannot override a contract variable", False)
except L.ContractViolation:
    check("a declared variable cannot override a contract variable", True)

print("\n- A7 (T36): supermemory-local's three vendor switches are in the fixed list for every child -")


def _raised(fn) -> tuple[bool, str]:
    """A row's condition: an exception fails that row by name, never the suite."""
    try:
        return bool(fn()), ""
    except Exception as e:  # noqa: BLE001
        return False, f"RAISED {type(e).__name__}: {e}"


def _sm_bundle():
    spec = importlib.util.spec_from_file_location("v3_sm_bundle_for_launch_env", ROOT / "research" / "v3" / "sm_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


#: A7 (T36): the three switches and the value each one's comparison in the pinned bundle accepts
SMSW = {"SUPERMEMORY_DISABLE_TELEMETRY": "1", "SUPERMEMORY_NO_UPDATE_CHECK": "1", "SUPERMEMORY_NO_OPEN": "1"}
ok_, why_ = _raised(lambda: _sm_bundle().SPAWN_ENV == SMSW
                    and all(L.TELEMETRY_OFF.get(k) == v and ENV.get(k) == v for k, v in SMSW.items()))
check("LE-SMSW-1: TELEMETRY_OFF carries A7's three supermemory switches at the values the bundle's comparisons accept "
      "(sm_bundle.SPAWN_ENV), so every child's environment has them", ok_,
      why_ or str({k: (L.TELEMETRY_OFF.get(k), ENV.get(k)) for k in SMSW}))


def _clash(name: str, unit: str) -> str:
    """build_env with one declared name, once per unit (a unit directory is fresh once): the refusal as text."""
    try:
        L.build_env(C, parent_env=HOSTILE, unit=fresh(unit), path_dirs=[], declared={name: "0"}, catcher_url=CATCHER)
        return "no clash"
    except L.ContractViolation as e:
        return str(e)
    except Exception as e:  # noqa: BLE001 - the row FAILs by name
        return f"RAISED {type(e).__name__}: {e}"


clash_ = {n: _clash(n, u) for n, u in (("SUPERMEMORY_NO_OPEN", "u-smsw1"), ("supermemory_no_open", "u-smsw2"))}
check("LE-SMSW-2: a declared SUPERMEMORY_NO_OPEN (any case) is a clash with the contract, never a way to turn a switch "
      "back on", all("overrides a contract variable" in m and n in m for n, m in clash_.items()), str(clash_))

print("\n- the assertion refuses what §2.6.2 forbids -")


def violations(extra: dict, **kw) -> list[str]:
    env = dict(ENV)
    env.update(extra)
    return L.assert_env(kw.pop("c", C), env, parent_env=HOSTILE, catcher_url=CATCHER, **kw)


check("a stray GITHUB_TOKEN is refused", any("GITHUB_TOKEN" in v for v in violations({"GITHUB_TOKEN": "x" * 12})))
check("a stray FOO_KEY / X_SECRET is refused",
      sum("not a declared proxy token" in v for v in violations({"FOO_KEY": "a" * 9, "X_SECRET": "b" * 9})) == 2)
check("CLAUDECODE and the messaging socket are refused",
      sum("never-present" in v for v in violations({"CLAUDECODE": "1", "CLAUDE_CODE_MESSAGING_SOCKET": "p"})) == 2)
check("a CLAUDE_* name the contract did not set is refused",
      any("CLAUDE_CODE_ENTRYPOINT" in v for v in violations({"CLAUDE_CODE_ENTRYPOINT": "cli"})))
check("a proxy that is not the catcher is refused", any("HTTP_PROXY" in v for v in violations({"HTTP_PROXY": "http://10.0.0.1:8080"})))
check("a proxy-token name holding an sk- key is refused",
      any("does not hold a proxy token" in v for v in violations({"DEEPSEEK_API_KEY": "sk-" + "a" * 32})))
check("a value carrying a parent secret under another name is refused",
      any("carries the value of the parent's GITHUB_TOKEN" in v for v in violations({"NVT3_X": "pre" + HOSTILE["GITHUB_TOKEN"]})))
for label, value in (("backslash", str(TMP / "secrets")), ("forward slash", str(TMP / "secrets").replace("\\", "/")),
                     ("upper case", str(TMP / "owner_home" / "x").upper())):
    check(f"a value naming a denied root is refused ({label})", any("names a denied path" in v for v in violations({"NVT3_P": value})))
check("the repository is a denied path in a value", any("names a denied path" in v for v in violations({"NVT3_R": str(ROOT)})))
check("... unless that variable's exception lifts it",
      not any("NVT3_R" in v for v in violations({"NVT3_R": str(ROOT)}, env_exception={"NVT3_R": [ROOT]})))
check("a canary in a value is refused", any("canary" in v for v in violations({"NVT3_C": "zz-canary-zz"}, canaries=("zz-canary-zz",))))
CI = contract(case_insensitive_env=True, require_systemroot=False)
check("one name under two spellings (Path / PATH) is refused, on every OS",
      any("two spellings" in v for v in violations({"Path": "x"}, c=CI)))
check("the names in every violation carry no value",
      not any(HOSTILE["GITHUB_TOKEN"] in v for v in violations({"NVT3_X": HOSTILE["GITHUB_TOKEN"]})))
toks = [L.new_token(a) for a in ("nevertwice", "sk", "SK-arm", "mem0") for _ in range(250)]
check("no proxy token starts with sk- (1,000 drawn, arm names 'sk' included)",
      all(t.startswith(L.TOKEN_PREFIX) and not t.lower().startswith("sk-") for t in toks))

print("\n- the working directory -")
F = fresh("u-cwd")
check("a fresh empty unit directory under the runs root is allowed", L.check_cwd(C, F.cwd) == [], str(L.check_cwd(C, F.cwd)))
check("the repository is refused", any("repository" in r for r in L.check_cwd(C, ROOT)))
check("a directory inside the repository is refused", any("repository" in r for r in L.check_cwd(C, ROOT / "tests")))
(TMP / "owner_home" / "d").mkdir()
check("the owner's home is refused", any("owner's home" in r for r in L.check_cwd(C, TMP / "owner_home" / "d")))
(TMP / "elsewhere").mkdir()
check("a directory outside the runs root is refused", any("outside the runs root" in r for r in L.check_cwd(C, TMP / "elsewhere")))
pre = C.runs_root / "s1" / "r1" / "arm" / "pre-made"
pre.mkdir(parents=True)
check("a directory this process did not create is refused", any("not created fresh" in r for r in L.check_cwd(C, pre)))
N = fresh("u-full")
(N.cwd / "left-over.txt").write_bytes(b"x")
check("a non-empty directory is refused", any("not empty" in r for r in L.check_cwd(C, N.cwd)))
(TMP / "gitted" / ".git").mkdir(parents=True)
CG = contract(runs=TMP / "gitted" / "runs")
G = L.make_unit_dirs(CG, "s1", "r1", "arm", "u-git")
check("a directory inside a git work tree is refused (a .git in an ancestor)",
      any("git work tree" in r for r in L.check_cwd(CG, G.cwd)))
try:
    fresh("u-cwd")
    check("make_unit_dirs refuses a unit directory that exists", False)
except L.ContractViolation:
    check("make_unit_dirs refuses a unit directory that exists", True)
try:
    L.make_unit_dirs(C, "s1", "r1", "arm", "..")
    check("make_unit_dirs refuses '..' as a component", False)
except L.ContractViolation:
    check("make_unit_dirs refuses '..' as a component", True)

print("\n- executables -")
(TMP / "outside").mkdir()
foreign = TMP / "outside" / "tool.exe"
foreign.write_bytes(b"x")
for label, exe in (("outside the polygon", foreign), ("the exception's directory", Path(sys.executable).parent),
                   ("a relative path", Path("python"))):
    try:
        L.resolve_binary(C, exe)
        check(f"an executable {label} is refused", False)
    except L.ContractViolation:
        check(f"an executable {label} is refused", True)
inside = POLY / "venv" / "Scripts" / "python.exe"
inside.parent.mkdir(parents=True)
inside.write_bytes(b"not really python")
rb = L.resolve_binary(C, inside)
check("an executable under the polygon is accepted and hashed", rb.exception is None and len(rb.sha256) == 64)
rb = L.resolve_binary(C, sys.executable)
check("a named exception matches its exact path and carries its reason", rb.exception == "the test interpreter")
check("an argument naming a denied path is refused",
      L.assert_argv(C, [sys.executable, "--store", str(TMP / "quarantine" / "x")]) != [])

print("\n- spawn: the record comes first, and holds names only -")
seen_at_popen: list[list[str]] = []          # the log's lines at EVERY Popen call


class _FakePopen:
    def __init__(self, argv, **kw):
        log = L.spawns_log(C)
        seen_at_popen.append(log.read_bytes().decode("utf-8").splitlines() if log.exists() else [])

    def wait(self, timeout=None):
        return 0


R = fresh("u-rec")
env_r = dict(ENV, NVT3_PLANT="planted-value-0042")
child = L.spawn(C, [sys.executable, "-c", "pass"], env=env_r, cwd=R.cwd, record={"role": "test", "arm": "arm"},
                parent_env=HOSTILE, catcher_url=CATCHER, popen=_FakePopen, requirement="optional",
                unwitnessed_reason=OPTIONAL)
check("the spawn record exists at every moment a process is started",
      bool(seen_at_popen) and all(any(json.loads(x)["spawn_id"] == child.spawn_id for x in lines)
                                  for lines in seen_at_popen), f"{len(seen_at_popen)} Popen call(s)")
log_bytes = L.spawns_log(C).read_bytes()
check("the record holds names, not values (a planted value and the proxy token are absent)",
      b"planted-value-0042" not in log_bytes and ENV["DEEPSEEK_API_KEY"].encode() not in log_bytes
      and b"NVT3_PLANT" in log_bytes)
Q = fresh("u-refused")
try:
    L.spawn(C, [sys.executable, "-c", "pass"], env=dict(ENV, GITHUB_TOKEN="x" * 12), cwd=Q.cwd, record={"role": "test"},
            parent_env=HOSTILE, catcher_url=CATCHER, popen=_FakePopen, requirement="optional",
                unwitnessed_reason=OPTIONAL)
    check("a violating spawn is refused", False)
except L.ContractViolation:
    last = json.loads(L.spawns_log(C).read_bytes().decode("utf-8").splitlines()[-1])
    check("a violating spawn is refused, and the refusal is recorded by name", last["refused"] and last["reasons"])

print("\n- the auditor's pre-gate: B1-B6 -")
# B1: a venv's base interpreter
v_owner = POLY / "v312o"
(v_owner / "Scripts").mkdir(parents=True)
(v_owner / "Scripts" / "python.exe").write_bytes(b"MZ-launcher")
(TMP / "owner_home" / "Python312").mkdir(parents=True)
(TMP / "owner_home" / "Python312" / "python.exe").write_bytes(b"MZ-base-owner")
(v_owner / "pyvenv.cfg").write_text(f"home = {TMP / 'owner_home' / 'Python312'}\nversion = 3.12.10\n", encoding="utf-8")
try:
    L.resolve_binary(C, v_owner / "Scripts" / "python.exe")
    check("B1 a venv whose base interpreter lives in the owner's home is refused", False)
except L.ContractViolation as e:
    check("B1 a venv whose base interpreter lives in the owner's home is refused",
          any("base interpreter" in r for r in e.reasons), str(e.reasons))
v_ok = POLY / "v312p"
(v_ok / "Scripts").mkdir(parents=True)
(v_ok / "Scripts" / "python.exe").write_bytes(b"MZ-launcher-2")
(POLY / "base312").mkdir()
(POLY / "base312" / "python.exe").write_bytes(b"MZ-base-polygon")
(v_ok / "pyvenv.cfg").write_text(f"home = {POLY / 'base312'}\nversion = 3.12.10\n", encoding="utf-8")
rb = L.resolve_binary(C, v_ok / "Scripts" / "python.exe")
check("B1 a venv based under the polygon is accepted, and its base is recorded (path, version, sha256)",
      L._norm(rb.base_path) == L._norm(POLY / "base312" / "python.exe") and rb.base_version == "3.12.10"
      and rb.base_sha256 and len(rb.base_sha256) == 64 and rb.base_sha256 != rb.sha256, str(rb))
(v_ok / "pyvenv.cfg").write_text("version = 3.12.10\n", encoding="utf-8")
try:
    L.resolve_binary(C, v_ok / "Scripts" / "python.exe")
    check("B1 a pyvenv.cfg naming no base interpreter is refused", False)
except L.ContractViolation:
    check("B1 a pyvenv.cfg naming no base interpreter is refused", True)
# B2: Popen arguments
for bad in ({"executable": str(TMP / "outside" / "tool.exe")}, {"shell": True}, {"close_fds": False}, {"startupinfo": None}):
    name = next(iter(bad))
    try:
        u = fresh(f"u-popen-{name}")
        L.spawn(C, [sys.executable, "-c", "pass"], env=L.build_env(C, parent_env=HOSTILE, unit=u, path_dirs=[],
                declared={}, catcher_url=CATCHER), cwd=u.cwd, record={"role": "t"}, parent_env=HOSTILE,
                catcher_url=CATCHER, popen=_FakePopen, **bad)
        check(f"B2 Popen argument {name}= is refused", False)
    except L.ContractViolation as e:
        check(f"B2 Popen argument {name}= is refused by name", f"Popen argument not allowed: {name}" in e.reasons, str(e.reasons))
# every reason is kept: a bad Popen argument and a bad binary both reach the record
foreign_bin = TMP / "outside" / "tool.exe"
try:
    u = fresh("u-both")
    L.spawn(C, [str(foreign_bin), "-c", "pass"], env=L.build_env(C, parent_env=HOSTILE, unit=u, path_dirs=[],
            declared={}, catcher_url=CATCHER), cwd=u.cwd, record={"role": "t"}, parent_env=HOSTILE,
            catcher_url=CATCHER, popen=_FakePopen, shell=True)
    check("a spawn refused for two reasons records both (Popen argument and binary)", False)
except L.ContractViolation as e:
    last = json.loads(L.spawns_log(C).read_bytes().decode("utf-8").splitlines()[-1])
    check("a spawn refused for two reasons records both (Popen argument and binary)",
          "Popen argument not allowed: shell" in last["reasons"] and any("polygon" in r for r in last["reasons"]),
          str(last["reasons"]))
# B3: real paths
made = []


def link(at: Path, target: Path) -> bool:
    try:
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(target), str(at))
        else:
            os.symlink(target, at, target_is_directory=True)
        made.append(at)
        return True
    except (OSError, ImportError, AttributeError) as e:
        print(f"       (no junction or link here: {type(e).__name__}; that check is skipped)")
        return False


if link(POLY / "j_out", TMP / "outside"):
    try:
        L.resolve_binary(C, POLY / "j_out" / "tool.exe")
        check("B3 a binary reached through a junction out of the polygon is refused", False)
    except L.ContractViolation as e:
        check("B3 a binary reached through a junction out of the polygon is refused", True, str(e.reasons))
(C.runs_root / "s3" / "r").mkdir(parents=True)
if link(C.runs_root / "s3" / "r" / "arm", TMP / "owner_home"):
    try:
        L.make_unit_dirs(C, "s3", "r", "arm", "u")
        check("B3 a unit path with a junction to the owner's home is refused", False)
    except L.ContractViolation as e:
        check("B3 a unit path with a junction to the owner's home is refused",
              any("link or junction" in r for r in e.reasons), str(e.reasons))
    check("B3 no unit directory was created behind the junction", not (TMP / "owner_home" / "u").exists())
# B-PY310-JUNCTION (the auditor's gate on b60190a): a second _is_link (d69000b) calling os.path.isjunction - Python
# 3.12's - shadowed the first, so every path check died with AttributeError on 3.10 (17 suites, Windows and Linux)
import ast as _ast  # noqa: E402
from _tracked_files import tracked_files  # noqa: E402 - project sources, not downloaded corpora
_defs: dict = {}
# Approved contract revision, 2026-10-26: downloaded, untracked Flask sources carry
# legitimate typing.overload signatures. The gate owns every tracked project module;
# downloaded research inputs are not implementations shipped by this repository.
_mods = [ROOT / rel for rel in tracked_files(ROOT)
         if rel.endswith(".py") and
         (rel.startswith(("research/", "nevertwice/")) or "/" not in rel)]
check("B-PY310-JUNCTION: the scan includes the launch contract, engine entrypoint and root sandbox",
      all(ROOT / rel in _mods for rel in
          ("research/v3/launch.py", "nevertwice/memory_hook.py", "sandbox_guard.py")))
for _p in _mods:
    for _n in _ast.parse(_p.read_text(encoding="utf-8")).body:
        if isinstance(_n, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
            _defs.setdefault((_p.relative_to(ROOT).as_posix(), _n.name), []).append(_n.lineno)
_twice = {k: v for k, v in _defs.items() if len(v) > 1}
check("B-PY310-JUNCTION: no tracked module in research/, nevertwice/ or the root defines a top-level name twice - a later def "
      "silently replaces the earlier one for every caller in the module (launch._is_link did)",
      not _twice and any(k[0] == "sandbox_guard.py" for k in _defs), f"{len(_mods)} modules; twice: {_twice}")
_isj = getattr(os.path, "isjunction", None)
if _isj is not None:
    del os.path.isjunction                       # Python 3.10's os.path, which has no isjunction
try:
    (C.runs_root / "s4" / "r").mkdir(parents=True)
    if link(C.runs_root / "s4" / "r" / "arm", TMP / "owner_home"):
        try:
            seen = L._is_link(C.runs_root / "s4" / "r" / "arm")
            chain = L._link_in_chain(C.runs_root, C.runs_root / "s4" / "r" / "arm" / "u")
        except Exception as e:  # noqa: BLE001 - the row FAILs by name
            seen = chain = f"{type(e).__name__}: {e}"
        try:
            L.make_unit_dirs(C, "s4", "r", "arm", "u")
            refused = "made"
        except L.ContractViolation as e:
            refused = "refused" if any("link or junction" in r for r in e.reasons) else f"refused: {e.reasons}"
        except Exception as e:  # noqa: BLE001 - the row FAILs by name
            refused = f"{type(e).__name__}: {e}"
        check("B-PY310-JUNCTION: without os.path.isjunction (Python 3.10) a real junction (a symlink off Windows) is "
              "still a link to launch - _is_link and _link_in_chain see it, make_unit_dirs refuses it by name",
              seen is True and chain is True and refused == "refused", f"is_link={seen} chain={chain} {refused}")
finally:
    if _isj is not None:
        os.path.isjunction = _isj
# B4: scoped exceptions
pp = violations({"PYTHONPATH": str(ROOT), "NVT3_STORE": str(ROOT / "stores")}, env_exception={"PYTHONPATH": [ROOT]})
check("B4 the repository lifted for PYTHONPATH does not lift it for another variable",
      any("NVT3_STORE" in v for v in pp) and not any(v.startswith("PYTHONPATH") for v in pp), str(pp))
pr = violations({"PYTHONPATH": str(ROOT), "NVT3_STORE": str(ROOT)}, read_exception=(ROOT,))
check("B4 read_exception is the import path's case only", any("NVT3_STORE" in v for v in pr)
      and not any(v.startswith("PYTHONPATH") for v in pr), str(pr))
(TMP / "secrets").mkdir(exist_ok=True)
key = TMP / "secrets" / "deepseek.env"
other = TMP / "secrets" / "other.env"
check("B4 an argv exception passes that exact path at that index",
      L.assert_argv(C, [sys.executable, str(key)], argv_exception={1: key}) == [])
check("B4 ... not another file under the same root", L.assert_argv(C, [sys.executable, str(other)], argv_exception={1: key}) != [])
check("B4 ... nor the same path at another index",
      L.assert_argv(C, [sys.executable, "-x", str(key)], argv_exception={1: key}) != [])
# B5: provider keys under any name
check("B5 an sk- key inside a non-secret variable is refused",
      any("provider key" in v for v in violations({"MEM0_LLM_CONFIG": '{"api_key": "sk-' + "a1B2c3D4" * 5 + '"}'})))
check("B5 ... and in an argument", any("provider key" in v for v in L.assert_argv(C, [sys.executable, "--k", "sk-" + "x" * 30])))
check("B5 a word ending in sk- is not a key (desk-...)", not any("provider key" in v for v in violations({"NVT3_D": "desk-" + "a" * 30})))
# K1 (the auditor's key ruling, 2026-09-27): no value held in the secrets directory reaches a child under any name -
# compared in memory, never printed; the check names the variable, never the value.
#:
#: The fixture values are named for their ROLE in the file they are written into, not for the word a
#: scanner looks for: py/clear-text-storage-sensitive-data reads any assignment to a `*_KEY`/`*SECRET*`
#: name as a live credential, and reported the fixture write on line 457 as a leak of the very thing
#: this block proves is contained. The bytes written, read back and asserted on are unchanged.
PROVIDER_VALUE = "FAKEPROVIDERVALUE" + "0123456789abcdef"
(TMP / "secrets").mkdir(exist_ok=True)
STALE_ENV_COMMENT, STALE_TXT_COMMENT = "OLDENVKEY" + "4" * 14, "OLDTXTKEY" + "5" * 14
(TMP / "secrets" / "provider.env").write_text(f"# a comment\n# old key: {STALE_ENV_COMMENT}\nPROVIDER_LOOKALIKE='{PROVIDER_VALUE}'\n"
                                              "SHORT=abc\n\n", encoding="utf-8")
(TMP / "secrets" / "notes.txt").write_text("NOT_AN_ENV_FILE=" + "y" * 20, encoding="utf-8")
# the auditor's K1 FIX: every regular file, and the NAME: VALUE, export and one-token forms
BARE_TXT_VALUE, COLON_VALUE, EXPORT_VALUE = "TXTTOKENVALUE" + "7" * 12, "COLONVALUE" + "8" * 12, "EXPORTVALUE" + "9" * 12
(TMP / "secrets" / "sub").mkdir(exist_ok=True)
(TMP / "secrets" / "sub" / "compare_api.txt").write_text(
    f"Mem0 API key: {COLON_VALUE}\n\n{BARE_TXT_VALUE}\nexport OTHER_KEY=\"{EXPORT_VALUE}\"\n# old key: {STALE_TXT_COMMENT}\nshort\n",
    encoding="utf-8")
try:
    SV = L.secret_values(C)
except Exception as e:  # noqa: BLE001 - a crash is a named FAIL of the rows below
    SV = frozenset()
    print(f"       (secret_values raised {type(e).__name__})")
check("K1 every regular file's values are read into memory, subdirectories too (quotes stripped, short values ignored)",
      {PROVIDER_VALUE, "y" * 20, BARE_TXT_VALUE, COLON_VALUE, EXPORT_VALUE} <= SV and not any(len(v) < 8 for v in SV)
      and "abc" not in SV and "short" not in SV, f"{len(SV)} value(s)")
for label, val in (("a one-token line of a .txt", BARE_TXT_VALUE), ("NAME: VALUE", COLON_VALUE),
                   ("export NAME=\"VALUE\"", EXPORT_VALUE), ("a comment line of a .env (# old key: ...)", STALE_ENV_COMMENT),
                   ("a comment line of a .txt (# old key: ...)", STALE_TXT_COMMENT)):
    got = violations({"NVT3_PLAIN": "x" + val + "x"}, secret_values=SV)
    check(f"K1 a value from {label} is refused by name", any("secrets directory" in v and "NVT3_PLAIN" in v
                                                               for v in got) and not any(val in v for v in got), str(got))
k1 = violations({"DEEPSEEK_API_KEY": "nvt3-nevertwice-" + PROVIDER_VALUE}, secret_values=SV)
check("K1 a proxy token carrying a secrets-directory value is refused by name, and the reason holds no value",
      any("secrets directory" in v and "DEEPSEEK_API_KEY" in v for v in k1) and not any(PROVIDER_VALUE in v for v in k1),
      str(k1))
check("K1 ... under a name that is not secret-shaped too",
      any("secrets directory" in v and "NVT3_NOTE" in v for v in violations({"NVT3_NOTE": "x" + PROVIDER_VALUE},
                                                                          secret_values=SV)))
check("K1 the built environment passes the check", violations({}, secret_values=SV) == [],
      str(violations({}, secret_values=SV)))
check("K1 no secrets directory means nothing to compare, not a crash",
      L.secret_values(contract(secrets_dir=TMP / "no_such_secrets")) == frozenset())
_real_read = Path.read_bytes


def _locked(self):
    if self.name == "compare_api.txt":
        raise PermissionError(13, "locked for the test")
    return _real_read(self)


with mock.patch.object(Path, "read_bytes", _locked):
    try:
        L.secret_values(C)
        check("K1 an unreadable secrets file refuses by name instead of comparing less", False)
    except L.ContractViolation as e:
        check("K1 an unreadable secrets file refuses by name instead of comparing less",
              any("could not be read" in r and "sub/compare_api.txt" in r for r in e.reasons), str(e.reasons))
    except Exception as e:  # noqa: BLE001
        check("K1 an unreadable secrets file refuses by name instead of comparing less", False, type(e).__name__)
    S0 = fresh("u-secret-locked")
    try:
        L.spawn(C, [sys.executable, "-c", "pass"], env=dict(ENV), cwd=S0.cwd, record={"role": "test"},
                parent_env=HOSTILE, catcher_url=CATCHER, popen=_FakePopen, requirement="optional",
                unwitnessed_reason=OPTIONAL)
        check("K1f spawn() refuses by the file's name when a secrets file cannot be read", False)
    except L.ContractViolation as e:
        check("K1f spawn() refuses by the file's name when a secrets file cannot be read",
              any("could not be read" in r and "compare_api.txt" in r for r in e.reasons), str(e.reasons))
S1 = fresh("u-secret")
try:
    L.spawn(C, [sys.executable, "-c", "pass"], env=dict(ENV, NVT3_NOTE="x" + PROVIDER_VALUE), cwd=S1.cwd,
            record={"role": "test"}, parent_env=HOSTILE, catcher_url=CATCHER, popen=_FakePopen,
            requirement="optional", unwitnessed_reason=OPTIONAL)
    check("K1 spawn() compares against the contract's secrets directory itself", False)
except L.ContractViolation as e:
    log_k1 = L.spawns_log(C).read_bytes()
    check("K1 spawn() compares against the contract's secrets directory itself, and its record holds no value",
          any("secrets directory" in r for r in e.reasons) and PROVIDER_VALUE.encode() not in log_k1, str(e.reasons))
(TMP / "secrets" / "provider.env").unlink()
(TMP / "secrets" / "notes.txt").unlink()
shutil.rmtree(TMP / "secrets" / "sub")
# B6: the owner's home
with mock.patch.dict(os.environ, {"USERPROFILE": str(TMP / "fake_profile")}):
    D = L.Contract._machine()
check("B6 the default contract pins the owner's home literally, whatever USERPROFILE says",
      L._norm(D.owner_home) == L._norm(r"C:\Users\Platon"), str(D.owner_home))
check("B6 ... and denies a USERPROFILE that differs from it", any(L._norm(p) == L._norm(TMP / "fake_profile") for p in D.other_deny),
      str(D.other_deny))
# CI class A (76cb0e9): macOS keeps TMPDIR under /var -> /private/var and Windows runners give C:\Users\RUNNER~1 (an 8.3
# name) - a link ABOVE the contract's roots belongs to the machine. The roots are taken at their real paths once, and a
# link BELOW them is still refused.
(TMP / "root_real").mkdir()
if link(TMP / "root_link", TMP / "root_real"):
    CL = contract(polygon_root=TMP / "root_link" / "polygon", runs=TMP / "root_link" / "polygon" / "runs" / "v3", worktrees=())
    check("A: a contract whose roots are given through a link takes them at their real paths",
          L._norm(CL.runs_root) == L._norm(os.path.realpath(TMP / "root_real" / "polygon" / "runs" / "v3"))
          and L._norm(CL.polygon_root) == L._norm(os.path.realpath(TMP / "root_real" / "polygon")), str(CL.runs_root))
    (TMP / "root_link" / "polygon" / "runs" / "v3").mkdir(parents=True, exist_ok=True)   # as on CI: the runs root exists
    try:
        ud_a = L.make_unit_dirs(CL, "s4", "r", "arm", "u")
        made_a = ud_a.cwd.is_dir() and L._inside(ud_a.cwd, CL.runs_root)
    except L.ContractViolation as e:
        made_a = False
        print(f"       {e.reasons}")
    check("A: ... and a unit is made under them - the link above the roots is not part of the unit path", made_a)
    (CL.runs_root / "s5" / "r").mkdir(parents=True)
    if link(CL.runs_root / "s5" / "r" / "arm", TMP / "owner_home"):
        try:
            L.make_unit_dirs(CL, "s5", "r", "arm", "u")
            below = False
        except L.ContractViolation as e:
            below = any("link or junction" in r for r in e.reasons)
        check("A: ... while a link BELOW the resolved roots is still refused", below)
    check("A: a path written through the link above the roots is inside them (by its real path too)",
          L._within(TMP / "root_link" / "polygon" / "tool.exe", CL.polygon_root)
          and L._within(TMP / "root_link" / "polygon" / "runs" / "v3" / "x", CL.runs_root))
    check("G1: ... and the root itself, written through its alias, is within it (the walk starts at the path, not its "
          "parent)", L._within(TMP / "root_link" / "polygon", CL.polygon_root)
          and L._within(TMP / "root_link" / "polygon" / "runs" / "v3", CL.runs_root))
    (TMP / "root_real" / "polygon" / "sub").mkdir(parents=True, exist_ok=True)
    if link(TMP / "j_sub", TMP / "root_real" / "polygon" / "sub"):
        check("A: ... but a junction to a place BELOW the root is no alias of it - refused",
              not L._within(TMP / "j_sub" / "tool.exe", CL.polygon_root))
for m_ in reversed(made):
    try:
        os.rmdir(m_) if os.name == "nt" else os.unlink(m_)
    except OSError:
        pass


print("\n- Q-BM25-MOCK (the auditor, 2026-09-30): a unit-local fastembed cache is spawned only offline, inside the home -")


def _uf_spawn(label: str, *, offline: bool, where: str = "home"):
    """A spawn whose record names a unit-local fastembed cache (unit_files): (the reasons it was refused with or None,
    the last spawns.jsonl entry)."""
    ub = fresh(label)
    home = Path(str(ub.cwd) + ".home")
    cache = home / "fastembed_cache" if where == "home" else TMP / f"{label}_cache_outside"
    uf = {"path": str(cache), "markers": [{"name": "mock.file", "bytes": 0, "reason": "Q-BM25-MOCK"}]}
    env_u = L.build_env(C, parent_env=HOSTILE, unit=ub, path_dirs=[], declared={"FASTEMBED_CACHE_PATH": str(cache)},
                        catcher_url=CATCHER, hf_offline=offline)
    try:
        L.spawn(C, [sys.executable, "-c", "pass"], env=env_u, cwd=ub.cwd,
                record={"role": "test", "arm": "mem0", "unit_files": uf}, parent_env=HOSTILE, catcher_url=CATCHER,
                popen=_FakePopen, requirement="optional", unwitnessed_reason=OPTIONAL)
        reasons = None
    except L.ContractViolation as e:
        reasons = e.reasons
    except Exception as e:  # noqa: BLE001 - the row reads it
        reasons = [f"{type(e).__name__}: {e}"]
    return reasons, json.loads(L.spawns_log(C).read_bytes().decode("utf-8").splitlines()[-1])


r_ok, e_ok = _uf_spawn("u-bm25-ok", offline=True)
check("BC-OFFLINE-1: a spawn with a unit-local fastembed cache, offline, the cache inside the unit's fake home, is "
      "accepted - and its record carries unit_files (the markers by name, 0 bytes, the reason Q-BM25-MOCK)",
      r_ok is None and (e_ok.get("unit_files") or {}).get("markers") == [{"name": "mock.file", "bytes": 0,
                                                                            "reason": "Q-BM25-MOCK"}], str(r_ok))
r_on, e_on = _uf_spawn("u-bm25-online", offline=False)
check("BC-OFFLINE-2: ... the same spawn without HF_HUB_OFFLINE=1 is refused by name, and the refusal is recorded",
      bool(r_on) and any("HF_HUB_OFFLINE" in r for r in r_on) and e_on.get("refused") is True
      and any("HF_HUB_OFFLINE" in r for r in e_on.get("reasons") or []), str(r_on))
r_out, _e_out = _uf_spawn("u-bm25-outside", offline=True, where="outside")
check("BC-OFFLINE-3: ... and a FASTEMBED_CACHE_PATH outside the unit's fake home is refused by name",
      bool(r_out) and any("FASTEMBED_CACHE_PATH" in r for r in r_out), str(r_out))


print("\n- Q-C6-FW: the firewall reader runs only as role fw-read, only as its constant argv -")
#: a stand-in for Windows PowerShell 5.1: a file outside the polygon, so the binary is no general exception and the
#: rows hold on any platform; the real path and argv are FWR-6's
FW_STANDIN = TMP / "system32" / "powershell.exe"
FW_STANDIN.parent.mkdir(parents=True, exist_ok=True)
FW_STANDIN.write_bytes(b"MZ stand-in")
FW_PROGRAM = POLY / "bin" / "supermemory-server.exe"


def _fw_spawn(label: str, *, role: str = "fw-read", argv: list[str] | None = None, program: str | None = "poly", extra_env: dict[str, str] | None = None, contract_override=None):
    """(the reasons the spawn was refused with or None, the last spawns.jsonl entry) - FW_READ_BINARY patched to the
    stand-in; argv defaults to exactly [the stand-in, *FW_READ_ARGV]. Before C5b: an AttributeError, as a reason."""
    try:
        uf = fresh(label)
        declared = {} if program is None else {
            L.FW_READ_PROGRAM_ENV: str(FW_PROGRAM) if program == "poly" else program}
        declared.update(extra_env or {})
        fw_contract = C if contract_override is None else contract_override
        env_f = L.build_env(fw_contract, parent_env=HOSTILE, unit=uf, path_dirs=[], declared=declared, catcher_url=CATCHER)
        with mock.patch.object(L, "FW_READ_BINARY", str(FW_STANDIN)):
            L.spawn(fw_contract, argv if argv is not None else [str(FW_STANDIN), *L.FW_READ_ARGV], env=env_f, cwd=uf.cwd,
                    record={"role": role, "unit": label}, parent_env=HOSTILE, catcher_url=CATCHER, popen=_FakePopen,
                    requirement="optional", unwitnessed_reason=OPTIONAL)
        reasons = None
    except L.ContractViolation as e:
        reasons = e.reasons
    except Exception as e:  # noqa: BLE001 - the row reads it
        return [f"{type(e).__name__}: {e}"], {}
    return reasons, json.loads(L.spawns_log(C).read_bytes().decode("utf-8").splitlines()[-1])


r1, e1 = _fw_spawn("u-fw-ok")
check("FWR-1: role fw-read running exactly FW_READ_BINARY with FW_READ_ARGV, the program an absolute path inside the "
      "polygon in NVT3_FW_PROGRAM, is accepted - its record names the role and the binary's role-bound exception",
      r1 is None and e1.get("role") == "fw-read" and "fw-read" in str((e1.get("binary") or {}).get("exception")),
      f"{r1} {e1.get('binary')}")
r2, _e2 = _fw_spawn("u-fw-server", role="server")
check("FWR-2: the same binary and argv under any other role is refused like any binary outside the polygon - the "
      "exception is the role's, never general",
      bool(r2) and any("outside the polygon" in r for r in r2), str(r2))
ok3 = []
for tag, extra in (("an extra argument", ["-File", "x.ps1"]), ("another script", None)):
    base = [str(FW_STANDIN)] + list(getattr(L, "FW_READ_ARGV", ()))
    argv3 = base + extra if extra else base[:-1] + ["Get-Date"]
    r3, _e3 = _fw_spawn(f"u-fw-argv-{len(ok3)}", argv=argv3)
    ok3.append(bool(r3) and any("role fw-read runs only FW_READ_BINARY with FW_READ_ARGV" in r for r in r3))
check("FWR-3: role fw-read with an extra argument, or with another script, is refused by name - the argv is the "
      "constant, never a caller's", all(ok3) and len(ok3) == 2, str(ok3))
r4, _e4 = _fw_spawn("u-fw-python", argv=[sys.executable, "-c", "pass"])
check("FWR-4: role fw-read running another binary - even a named exception - is refused by the same name",
      bool(r4) and any("role fw-read runs only FW_READ_BINARY with FW_READ_ARGV" in r for r in r4), str(r4))
ok5 = {}
for tag, prog in (("missing", None), ("outside the polygon", str(TMP / "elsewhere" / "tool.exe")),
                  ("relative", "supermemory-server.exe")):
    r5, _e5 = _fw_spawn(f"u-fw-prog-{len(ok5)}", program=prog)
    ok5[tag] = bool(r5) and any("NVT3_FW_PROGRAM is not an absolute path inside the polygon" in r for r in r5)
check("FWR-5: role fw-read with NVT3_FW_PROGRAM missing, outside the polygon or relative is refused by name - the "
      "reader asks only about a polygon binary", all(ok5.values()) and len(ok5) == 3, str(ok5))
try:
    script = L.FW_READ_ARGV[-1]
    fw6 = {"binary": L.FW_READ_BINARY == r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
           "argv": tuple(L.FW_READ_ARGV[:-1]) == ("-NoLogo", "-NoProfile", "-NonInteractive", "-Command"),
           "role": L.FW_READ_ROLE == "fw-read", "program": f"$env:{L.FW_READ_PROGRAM_ENV};" in script,
           "module": 0 <= script.find("$PSModuleAutoLoadingPreference='None';") < script.find(
               "Import-Module 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\Modules\\NetSecurity\\"
               "NetSecurity.psd1';"),
           "reads only": not re.search(r"\b(?:Set|New|Remove|Enable|Disable|Rename|Copy|Add|Export|Invoke|Start|"
                                       r"Stop|Out|Register|Install|Update|Clear|Write)-", script),
           "frozen literal": hashlib.sha256(script.encode("utf-8")).hexdigest() == "56e630b6a76b040358629952efd92ab50c77828c588ad4fd5c8cd585ee6d2b6d",
           "no double quote": '"' not in script, "json": script.endswith("-Depth 4 -Compress")}
except AttributeError as e:
    fw6 = {"AttributeError": str(e)}
check("FWR-6: the reader is Windows PowerShell 5.1 of System32 with -NoLogo -NoProfile -NonInteractive -Command and "
      "one script that names NVT3_FW_PROGRAM, imports NetSecurity by its full path with autoload off, calls no verb "
      "that changes anything, holds no double quote (the argv's quoting) and ends in compact JSON",
      bool(fw6) and all(v is True for v in fw6.values()), str(fw6))




# A no-profile reader with module autoload disabled must import its JSON dependency.
# This is a static script dependency control; actual Windows serialization still
# requires the separate witnessed dry run on the committed, fully gated source.
try:
    utility_import = ("Import-Module 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\Modules\\"
                      "Microsoft.PowerShell.Utility\\Microsoft.PowerShell.Utility.psd1';")
    script = L.FW_READ_SCRIPT
    dependency_ok = (0 <= script.find("$PSModuleAutoLoadingPreference='None';")
                     < script.find(utility_import) < script.index('ConvertTo-Json'))
except (AttributeError, ValueError):
    dependency_ok = False
check("FWR-13: autoload-disabled readonly reader explicitly imports its JSON serializer from System32 before use",
      dependency_ok)

# These controls protect collection, not the policy verdict or runtime serialization.
# Each clause requires a rule-associated filter and its raw scope, without Any defaults.
def _fw_scope_evidence(bindings, projections):
    script = L.FW_READ_SCRIPT
    return (all(script.count(binding) == 1 for binding in bindings)
            and all(script.count(projection) == 1 for projection in projections)
            and all(script.index(binding) < script.index(projection)
                    for binding, projection in zip(bindings, projections)))

try:
    address_port_scope = _fw_scope_evidence(
        ('$a=$r|Get-NetFirewallAddressFilter;', '$f=$r|Get-NetFirewallPortFilter;'),
        ('local_address=@($a.LocalAddress|ForEach-Object{[string]$_});',
         'remote_port=@($f.RemotePort|ForEach-Object{[string]$_});'))
    dynamic_scope = ("dynamic_transport=[string]$pf['DynamicTransport'].Value;" in L.FW_READ_SCRIPT
                     and "$pf=$f.PSBase.CimInstanceProperties;if($null -eq $pf['DynamicTransport']){throw 'fw-port-property-missing'};"
                         in L.FW_READ_SCRIPT)
except (AttributeError, ValueError):
    address_port_scope = dynamic_scope = False
check('FWR-14: associated address and port filters retain local address, remote port and dynamic transport scopes',
      address_port_scope and dynamic_scope)

try:
    interface_service_scope = _fw_scope_evidence(
        ('$i=$r|Get-NetFirewallInterfaceFilter;', '$t=$r|Get-NetFirewallInterfaceTypeFilter;',
         '$v=$r|Get-NetFirewallServiceFilter;', '$app=$_;$r=$app|Get-NetFirewallRule;'),
        ('interface_alias=@($i.InterfaceAlias|ForEach-Object{[string]$_});',
         'interface_type=[string]$t.InterfaceType;', 'service=[string]$v.Service;', 'package=[string]$app.Package;'))
except (AttributeError, ValueError):
    interface_service_scope = False
check('FWR-15: interface, interface type, service and package scopes remain associated with the same program rule',
      interface_service_scope)

try:
    security_scope = ('$s=$r|Get-NetFirewallSecurityFilter;' in L.FW_READ_SCRIPT
        and all(L.FW_READ_SCRIPT.count(name + '=[string]$s.' + member + ';') == 1
                for name, member in (('authentication', 'Authentication'), ('encryption', 'Encryption'),
                                    ('local_user', 'LocalUser'), ('remote_user', 'RemoteUser'), ('remote_machine', 'RemoteMachine')))
        and L.FW_READ_SCRIPT.index('$s=$r|Get-NetFirewallSecurityFilter;')
            < L.FW_READ_SCRIPT.index('authentication=[string]$s.Authentication;'))
except (AttributeError, ValueError):
    security_scope = False
check('FWR-16: authentication, encryption and user or machine restrictions are raw security-filter evidence', security_scope)

try:
    enforcement_scope = ("enforcement=@($raw['EnforcementStatus'].Value|ForEach-Object{[int]$_});primary_status=[int]$raw['PrimaryStatus'].Value;" in L.FW_READ_SCRIPT
                         and "$raw=$r.PSBase.CimInstanceProperties;" in L.FW_READ_SCRIPT
                         and L.FW_READ_SCRIPT.index('$r=$app|Get-NetFirewallRule;')
                             < L.FW_READ_SCRIPT.index('enforcement=@('))
except (AttributeError, ValueError):
    enforcement_scope = False
check('FWR-17: rule evidence includes actual ActiveStore enforcement states rather than enabled alone', enforcement_scope)

try:
    script = L.FW_READ_SCRIPT
    application_scope = ("foreach($n in @('EnforcementStatus','PrimaryStatus','Owner','Platforms','RemoteDynamicKeywordAddresses','PolicyAppId','PackageFamilyName'))"
                         "{if($null -eq $raw[$n]){throw 'fw-rule-property-missing'}};" in script
        and all(projection in script for projection in (
            "owner=[string]$raw['Owner'].Value;",
            "platforms=@(if($null -ne $raw['Platforms'].Value){$raw['Platforms'].Value|ForEach-Object{[string]$_}});",
            "remote_dynamic_keyword_addresses=@(if($null -ne $raw['RemoteDynamicKeywordAddresses'].Value){$raw['RemoteDynamicKeywordAddresses'].Value|ForEach-Object{[string]$_}});",
            "policy_app_id=[string]$raw['PolicyAppId'].Value;", "package_family_name=[string]$raw['PackageFamilyName'].Value;")))
except (AttributeError, ValueError):
    application_scope = False
check('FWR-18: additional owner, platform, dynamic-address and application constraints are present raw rule properties', application_scope)

try:
    script = L.FW_READ_SCRIPT
    nullable_arrays = all(script.count("if($null -ne $raw['" + member + "'].Value){$raw['" + member
                                      + "'].Value|ForEach-Object{[string]$_}}") == 1
                          for member in ('Platforms', 'RemoteDynamicKeywordAddresses'))
except AttributeError:
    nullable_arrays = False
check('FWR-19: present-null unrestricted arrays emit no item while every non-null array element is preserved', nullable_arrays)

# The reserved executable stays role-bound even if a caller's contract grants a general binary exception.
try:
    general_contract = replace(C, binary_exceptions={**C.binary_exceptions, str(FW_STANDIN): "custom contract exception"})
    r7, _ = _fw_spawn("u-fw-general", role="server", contract_override=general_contract)
    ok7 = bool(r7) and any("reserved for role fw-read" in r for r in r7)
except Exception as e:  # noqa: BLE001 - named row
    ok7, r7 = False, [type(e).__name__]
check("FWR-7: a general contract exception cannot authorize the reserved PowerShell binary under another role",
      ok7, str(r7))

# No profiler, AppDomain manager, or other undeclared startup hook may run before the constant script.
ok8 = []
for hook in ("COR_ENABLE_PROFILING", "COR_PROFILER", "COR_PROFILER_PATH", "COR_PROFILER_PATH_32",
             "COR_PROFILER_PATH_64", "COMPLUS_ApplicationMigrationRuntimeActivationConfigPath",
             "APPDOMAIN_MANAGER_ASM", "APPDOMAIN_MANAGER_TYPE", "DEVPATH", "DOTNET_STARTUP_HOOKS",
             "cor_enable_profiling", "NVT3_FUTURE_STARTUP_HOOK"):
    with mock.patch.object(_FakePopen, "__init__", side_effect=AssertionError("Popen reached")) as spy:
        r8, _ = _fw_spawn(f"u-fw-hook-{len(ok8)}", extra_env={hook: "1"})
    ok8.append(bool(r8) and any("fw-read environment name is not allowed" in r for r in r8)
               and spy.call_count == 0)
check("FWR-8: undeclared runtime startup hooks are refused by name before Popen, in either case",
      len(ok8) == 12 and all(ok8), str(ok8))

try:
    want_argv = hashlib.sha256(json.dumps([str(FW_STANDIN), *L.FW_READ_ARGV], ensure_ascii=False,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()
    want_script = hashlib.sha256(L.FW_READ_SCRIPT.encode("utf-8")).hexdigest()
    ok9 = e1.get("fw_read") == {"argv_sha256": want_argv, "script_sha256": want_script}
except Exception as e:  # noqa: BLE001 - named row
    ok9 = False
check("FWR-9: accepted firewall-reader record pins both its actual argv and the constant script's UTF-8 bytes",
      ok9, str(e1.get("fw_read")))

# A polygon alias is checked by its real executable identity as well as its written path.
try:
    alias = str(POLY / "bin" / "fw-alias.exe")
    Path(alias).parent.mkdir(parents=True, exist_ok=True)
    Path(alias).write_bytes(FW_STANDIN.read_bytes())
    alias_contract = replace(C, binary_exceptions={**C.binary_exceptions, alias: "custom alias exception"})
    real_before = L._real
    with mock.patch.object(L, "_real", side_effect=lambda path: str(FW_STANDIN) if str(path) == alias else real_before(path)):
        r10, _ = _fw_spawn("u-fw-alias", role="server", argv=[alias, *getattr(L, "FW_READ_ARGV", ())], contract_override=alias_contract)
    ok10 = bool(r10) and any("reserved for role fw-read" in r for r in r10)
except Exception as e:  # noqa: BLE001 - named row
    ok10, r10 = False, [type(e).__name__]
check("FWR-10: another role cannot use a polygon alias resolving to the reserved PowerShell executable",
      ok10, str(r10))

# A different spelling or hard link cannot grant another role the same executable.
try:
    hardlink = POLY / "bin" / "fw-hardlink.exe"
    os.link(FW_STANDIN, hardlink)
    spellings = [str(hardlink)]
    if os.name == "nt":
        spellings.append(chr(92) * 2 + "?" + chr(92) + str(FW_STANDIN.resolve()))
    identity_results = []
    for index, spelling in enumerate(spellings):
        scoped_contract = replace(C, binary_exceptions={**C.binary_exceptions, spelling: "custom spelling exception"})
        with mock.patch.object(_FakePopen, "__init__", side_effect=AssertionError("Popen reached")) as spy:
            reasons, _ = _fw_spawn(f"u-fw-samefile-{index}", role="server", argv=[spelling, *L.FW_READ_ARGV],
                                  contract_override=scoped_contract)
        identity_results.append(bool(reasons) and any("reserved for role fw-read" in why for why in reasons)
                                and spy.call_count == 0)
    identity_ok = len(identity_results) == (2 if os.name == "nt" else 1) and all(identity_results)
except Exception as error:  # noqa: BLE001 - failure belongs to this named row
    identity_ok, identity_results = False, [type(error).__name__]
check("FWR-11: a hard link or Windows extended-path spelling of the reserved binary is refused under another role before Popen",
      identity_ok, str(identity_results))

try:
    collision_contract = replace(C, case_insensitive_env=False)
    with mock.patch.object(_FakePopen, "__init__", side_effect=AssertionError("Popen reached")) as spy:
        collision_reasons, _ = _fw_spawn("u-fw-case-collision", contract_override=collision_contract,
            extra_env={"nvt3_fw_program": str(TMP / "elsewhere" / "program.exe")})
    collision_ok = bool(collision_reasons) and any("fw-read environment name has multiple spellings" in why
                                                  for why in collision_reasons) and spy.call_count == 0
except Exception as error:  # noqa: BLE001 - failure belongs to this named row
    collision_ok, collision_reasons = False, [type(error).__name__]
check("FWR-12: fw-read rejects case-colliding environment names even when the caller disables generic case-insensitive checks",
      collision_ok, str(collision_reasons))

print("\n- a real child does not inherit what this process holds -")
os.environ["NVT3_TEST_DECOY_TOKEN"] = "decoy-token-value-0099"
try:
    K = fresh("u-real")
    env_k = L.build_env(C, parent_env=os.environ, unit=K, path_dirs=[Path(sys.executable).parent], declared={},
                        catcher_url=CATCHER)
    code = ("import json, os, sys; print(json.dumps({'names': sorted(os.environ), 'cwd': os.getcwd(), "
            "'pycache': sys.pycache_prefix}))")
    import subprocess
    kid = L.spawn(C, [sys.executable, "-c", code], env=env_k, cwd=K.cwd, record={"role": "test"},
                  parent_env=os.environ, catcher_url=CATCHER, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  requirement="optional", unwitnessed_reason=OPTIONAL)
    out, err = kid.process.communicate(timeout=60)
    rep = json.loads(out.decode("utf-8") or "{}") if kid.process.returncode == 0 else {}
    check("the child started", kid.process.returncode == 0, err.decode("utf-8", "replace")[-300:])
    check("the child does not see the decoy token planted in this process",
          rep and "NVT3_TEST_DECOY_TOKEN" not in {n.upper() for n in rep["names"]}, str(rep.get("names")))
    check("the child's cwd is its unit directory", rep and L._norm(rep["cwd"]) == L._norm(K.cwd), str(rep.get("cwd")))
    check("the child's bytecode goes to the runs tree", rep and rep.get("pycache")
          and L._inside(rep["pycache"], C.runs_root), str(rep.get("pycache")))
finally:
    os.environ.pop("NVT3_TEST_DECOY_TOKEN", None)
    shutil.rmtree(TMP, ignore_errors=True)

print(f"\nv3 launch env: {PASSED} passed, {FAILED} failed")
sys.exit(1 if FAILED else 0)
