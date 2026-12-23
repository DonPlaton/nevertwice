#!/usr/bin/env python3
"""One-command installer for Nevertwice.

    python install.py                 # wire hooks + create the store (safe, idempotent)
    python install.py --ollama        # also pull the local models (bge-m3, qwen3)
    python install.py --tasks         # also register the safety-net jobs (Task Scheduler on
                                      #   Windows, crontab on macOS/Linux)
    python install.py --profile research   # turn on the Brain layer (research/general/coding)
    python install.py --print         # dry-run: show what would change, write nothing

What it does (all idempotent, re-runnable):
  1. Create the memory store dir (default ~/.nevertwice; honours NEVERTWICE_HOME).
  2. Merge the Claude Code hooks into ~/.claude/settings.json - backing the file up
     first - so SessionStart / UserPromptSubmit / SessionEnd / PreCompact run the
     engine, and PreToolUse runs the active-memory guard before a code-writing tool
     (Edit/Write/Bash) - silent unless a past mistake is about to repeat. Existing
     hooks from other tools are preserved.
  3. Print the MCP-client snippet (Cursor / Claude Desktop / Cline / Zed).
  4. (--ollama) pull bge-m3 + qwen3.  (--tasks) register the scheduled tasks.
     (--profile) persist NEVERTWICE_PROFILE so the opt-in Brain layer turns on.
     On macOS/Linux --tasks installs three `# nevertwice`-tagged crontab jobs; on
     Windows it registers per-user scheduled tasks. Both are idempotent.
  5. Close with the options the user has: profiles, and how to bring in projects
     they already have - so a first-time install is self-explanatory.

Uses the current interpreter (sys.executable); no hard-coded paths.
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

try:                                       # never crash printing on a non-UTF-8 (e.g. cp1251) console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PKG = Path(__file__).resolve().parent / "nevertwice"
HOOK = PKG / "memory_hook.py"
MCP = PKG / "mcp_server.py"
#: The interpreter THIS run is using - for the MCP snippet, the scheduled-task/cron wrappers
#: and the startup banner, none of which are a wired hook command and none of which should be
#: silently rebased (see HOOK_PYTHON below).
PYTHON = sys.executable.replace("\\", "/")

#: `hookwire` is stdlib-only and has no sibling imports, precisely so this line can run before
#: `nevertwice/hosts.py` - which itself imports the engine - exists to be imported. It is the
#: ONE definition of "which settings.json", "which shim path" and "which command string" - two
#: definitions of the first is how a test pointed the uninstall at a temporary file while the
#: installer, reading only Path.home(), wrote five hooks into the owner's real settings.json
#: (2026-09-23, restored from the installer's own backup).
sys.path.insert(0, str(PKG))
import hookwire  # noqa: E402

SETTINGS = hookwire.settings_path()
#: Beside settings.json, never inside the clone being wired - deleting the clone that installed
#: the shim must not delete the shim along with it.
SHIM = hookwire.shim_path(SETTINGS)
#: The interpreter a wired HOOK command runs under. Ordinarily the same as `PYTHON`; rebased
#: only when that interpreter itself lives inside THIS clone (a venv created in the checkout),
#: since such an interpreter would vanish along with the clone - defeating the whole point of a
#: shim meant to survive that. `mcp_snippet()` deliberately keeps using `PYTHON`: the MCP
#: server already lives inside the clone regardless of which interpreter is named, and a
#: rebased interpreter may be missing packages this venv installed.
#: `HOOK_PYTHON_WARNING` is `None` unless `hook_python` could not find ANY interpreter outside
#: the clone at all - `wire_hooks()` prints it loudly rather than refusing to install.
HOOK_PYTHON, HOOK_PYTHON_WARNING = hookwire.hook_python(sys.executable, PKG.parent)
HOOK_PYTHON = HOOK_PYTHON.replace("\\", "/")
# event -> matcher. "" matches all; PreToolUse is scoped to code-writing tools so the guard
# hook (active memory, axis A) only spawns before an edit/command, never on a Read/Grep.
EVENTS = {
    "SessionStart": "",
    "UserPromptSubmit": "",
    "SessionEnd": "",
    "PreCompact": "",
    "PreToolUse": "Edit|Write|MultiEdit|NotebookEdit|Bash",
}
DRY = "--print" in sys.argv


def _cmd() -> str:
    return hookwire.hook_command(HOOK_PYTHON, SHIM, HOOK)


def store_dir() -> Path:
    explicit = (os.environ.get("NEVERTWICE_HOME") or os.environ.get("NEVERTWICE_VAULT")
                or os.environ.get("ANAMNESIS_HOME") or os.environ.get("ANAMNESIS_VAULT"))
    if explicit:
        return Path(os.path.expanduser(explicit))
    new, old = Path.home() / ".nevertwice", Path.home() / ".anamnesis"
    # v1 installs keep their existing store in place - we never relocate user data silently
    return old if (old.exists() and not new.exists()) else new


# Derived / machine-local files: regenerated every run, so they are gitignored -
# cross-machine sync then only ever merges real memory (typed notes, Context,
# Sessions), never these (audit H4). Index.md and User/profile.md are rebuilt each
# session; .processed_sessions.json is per-machine processing state.
_GITIGNORE_LINES = [
    ".lock", ".lock.guard", "*.tmp", "*.bak", "*.prev", "__pycache__/", "*.pyc",
    ".prompt_recall/", ".logs/",
    ".embeddings_cache.json", ".embeddings_meta.json",
    ".embeddings_cache.json.journal*",
    "telemetry.json*",
    ".index.sqlite", ".index.sqlite-wal", ".index.sqlite-shm",
    ".processed_sessions.json",
    "graph.json", "status.txt", "health.txt", "savings.json",
    "eval_results.json", "temporal_graph.json", "contradiction_candidates.json",
    "Index.md", "User/profile.md",
]


def ensure_gitignore(d: Path) -> None:
    """Create/extend the store's .gitignore so derived & machine-local files stay
    out of git (audit H4). Idempotent: only missing lines are appended; an
    existing user .gitignore is preserved."""
    gi = d / ".gitignore"
    existing = ""
    if gi.exists():
        try:
            existing = gi.read_text(encoding="utf-8")
        except OSError:
            existing = ""
    present = {ln.strip() for ln in existing.splitlines()}
    missing = [ln for ln in _GITIGNORE_LINES if ln not in present]
    if not missing:
        return
    if DRY:
        print(f"  would add {len(missing)} line(s) to .gitignore")
        return
    header = "" if existing else ("# Nevertwice store - derived/local files "
                                  "(regenerated; kept out of git for clean sync)\n")
    body = (existing.rstrip() + "\n" if existing.strip() else "") + header + \
        "\n".join(missing) + "\n"
    gi.write_text(body, encoding="utf-8")
    print(f"  + .gitignore ({len(missing)} line(s))")


def ensure_store() -> None:
    d = store_dir()
    print(f"[store] {d}")
    if DRY:
        ensure_gitignore(d)
        return
    d.mkdir(parents=True, exist_ok=True)
    if not (d / ".git").exists() and shutil.which("git"):
        subprocess.run(["git", "init", "-q"], cwd=str(d), capture_output=True)
        print("[store] git initialised")
    ensure_gitignore(d)


def _our_hook_entries(groups: list):
    """Every hook dict in these groups that points at one of OUR packaged scripts - matched by
    path suffix (`hookwire.is_ours`), not the bare filename. A filename-substring match would
    also claim (and silently repoint) a foreign or pre-rename script that happens to be called
    memory_hook.py, like a hand-rolled ~/.claude/scripts copy (critic 2026-07). Old installs of
    THIS package always contain the package dir in the path, so re-installs still adopt their
    stale entries - including pre-shim installs, which this repoints onto the shim."""
    for g in groups or []:
        for h in g.get("hooks", []):
            if hookwire.is_ours(h):
                yield h


def _warn_if_shim_inside_clone() -> None:
    """The shim is only load-bearing outside the clone it was written by; if
    NEVERTWICE_CLAUDE_SETTINGS happens to point somewhere inside this checkout, deleting the
    checkout would delete the shim right along with the engine it exists to survive losing."""
    clone_root = PKG.parent.resolve()
    try:
        shim_resolved = SHIM.resolve()
    except OSError:
        return
    if shim_resolved == clone_root or clone_root in shim_resolved.parents:
        print(f"  ! warning: the shim at {SHIM} resolves INSIDE this clone ({clone_root}) - "
              "deleting the clone would delete the shim too, defeating its purpose. Check "
              "NEVERTWICE_CLAUDE_SETTINGS.")


def wire_hooks() -> None:
    print(f"[hooks] {SETTINGS}")
    try:
        _cmd()
    except ValueError as exc:
        # The command Claude Code will run is a `python -c "<payload>"` string wrapped in one
        # double-quoted shell token; a path containing a quote/backtick/`$` cannot be made safe
        # inside it (`hookwire._c_safe`). Refuse BEFORE writing the shim or touching
        # settings.json - a hook command that is safe to read and unsafe to run is worse than
        # no hook at all.
        print(f"  ! refusing to wire: {exc}")
        return
    if not SETTINGS.parent.exists():
        # ~/.claude is absent: this machine has no Claude Code. Wiring still creates it and
        # is harmless, but say so plainly so a Cursor/Codex/other user isn't misled into
        # thinking they are now set up for their editor (they wire via MCP / the watch daemon).
        print("  note: ~/.claude not found - Claude Code doesn't look installed here.")
        print("        For Cursor / Cline / Codex / Zed, wire the MCP server or run the watch")
        print("        daemon instead - see docs/INTEGRATIONS.md. (Wiring the hooks anyway is safe.)")
    if HOOK_PYTHON != PYTHON:
        print(f"  note: wiring the base interpreter {HOOK_PYTHON} - this run's own "
              f"({PYTHON}) lives inside the clone and would vanish along with it")
    if HOOK_PYTHON_WARNING:
        print(f"  ! WARNING: {HOOK_PYTHON_WARNING}")
    _warn_if_shim_inside_clone()
    verb = hookwire.write_shim(SETTINGS, (PKG / "hook_shim.py").read_bytes(), dry_run=DRY)
    print(f"[shim] {SHIM} ({verb}, v{hookwire.SHIM_VERSION})")
    settings = {}
    if SETTINGS.exists():
        try:
            settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            print(f"  ! could not parse settings.json ({exc}); aborting hook wiring")
            return
    hooks = settings.setdefault("hooks", {})
    added = updated = 0
    for ev, matcher in EVENTS.items():
        groups = hooks.setdefault(ev, [])
        ours = list(_our_hook_entries(groups))
        if ours:
            # a bare substring match used to report "already present" even when the hook
            # pointed at a MOVED/stale copy, so a reinstall never repointed it (code-review
            # 2026-07). Update the command in place - never append a second hook beside a
            # stale one (that would double-fire every event).
            for h in ours:
                if h.get("command") != _cmd():
                    h["command"] = _cmd()
                    updated += 1
            continue
        groups.append({"matcher": matcher,
                       "hooks": [{"type": "command", "command": _cmd()}]})
        added += 1
    if added == 0 and updated == 0:
        print("  = all hooks already present and current")
        return
    if DRY:
        print(f"  would add {added} / repoint {updated} hook(s); command: {_cmd()}")
        return
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    if SETTINGS.exists():
        bak = SETTINGS.with_name(
            f"settings.json.bak-nevertwice-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(SETTINGS, bak)
        print(f"  backup → {bak.name}")
    # atomic: a crash mid-write must not leave settings.json corrupt (the backup exists,
    # but recovery shouldn't be needed for a routine install)
    tmp = SETTINGS.with_name(SETTINGS.name + ".tmp-nevertwice")
    tmp.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, SETTINGS)
    if added:
        print(f"  + added {added} hook(s)")
    if updated:
        print(f"  ~ repointed {updated} stale hook command(s) → {_cmd()}")


def mcp_snippet() -> None:
    cfg = {"mcpServers": {"nevertwice": {
        "command": PYTHON, "args": [str(MCP).replace("\\", "/")]}}}
    print("[mcp] add to your MCP client (Cursor / Claude Desktop / Cline / Zed):")
    print("\n".join("    " + l for l in json.dumps(cfg, indent=2).splitlines()))


def pull_models() -> None:
    if not shutil.which("ollama"):
        print("[ollama] not found on PATH - skip (install from https://ollama.com)")
        return
    # Embedder + extraction model defaults, read from the package so install never
    # drifts from the runtime defaults (audit L-b).
    sys.path.insert(0, str(PKG))
    try:
        import memory_hook as _m
        models = (_m.EMBED_MODEL, _m.OLLAMA_MODEL)
    except Exception:
        models = ("bge-m3", "qwen3:8b")
    for model in models:
        print(f"[ollama] pull {model}")
        if not DRY:
            subprocess.run(["ollama", "pull", model])


# Periodic jobs: catch-up (4h), health (hourly), consolidation (weekly Sun 03:00).
_JOBS = [("process_now.py", "", "0 */4 * * *"),
         ("health_check.py", "", "0 * * * *"),
         ("consolidate_memory.py", "--apply", "0 3 * * 0")]
_CRON_MARK = "# nevertwice"


def register_tasks() -> None:
    if os.name == "nt":
        _register_tasks_windows()
    else:
        _register_tasks_cron()


def _register_tasks_windows() -> None:
    sys.path.insert(0, str(PKG))
    import manage_tasks
    targets = {"Nevertwice_Catchup": "process_now.py",
               "Nevertwice_Health": "health_check.py",
               "Nevertwice_Consolidate": "consolidate_memory.py --apply"}
    for spec in manage_tasks.TASKS:
        script = targets.get(spec["name"], "process_now.py")
        if not DRY:
            # escape % so cmd.exe never expands a %VAR%-shaped substring in a path
            # (e.g. a profile dir containing '%') when the scheduler runs the .bat
            _py = str(PYTHON).replace("%", "%%")
            _sc = str(PKG / script.split()[0]).replace("%", "%%")
            spec["bat"].write_text(
                f'@echo off\r\n"{_py}" "{_sc}" '
                f'{" ".join(script.split()[1:])}\r\n', encoding="utf-8")
    print("[tasks] registering Windows scheduled tasks")
    if not DRY:
        manage_tasks.cmd_register(force=True)


def _existing_crontab() -> tuple[list[str], str]:
    """The user's current crontab lines, and a reason when they could not be read.

    `crontab -l` exits non-zero for two entirely different reasons and prints nothing on stdout
    for both: the user has no crontab yet, which is fine and means an empty list, or it could not
    be read - no Full Disk Access on macOS, a locked spool, a hardened container, a missing user
    entry. The first version of this code read `current.stdout or ""` and never looked at the exit
    code, so both cases produced an empty list, and the `crontab -` below - which REPLACES the
    crontab rather than appending to it - wrote this project's three jobs over whatever the person
    had. That is data loss on a developer's own machine, on the documented first-run path, in the
    half of `register_tasks` that cannot execute on Windows, where all of this project's suites run.

    "No crontab yet" is recognised by the message every implementation prints for it. Anything
    else is refused: an installer that cannot read what it is about to replace has no business
    replacing it.
    """
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if r.returncode == 0:
        return r.stdout.splitlines(), ""
    err = (r.stderr or "").strip()
    if "no crontab for" in err.lower():
        return [], ""
    return [], err or f"`crontab -l` exited {r.returncode} and said nothing"


def _register_tasks_cron() -> None:
    """Idempotently install the periodic jobs into the user's crontab (POSIX).
    Each line is tagged `# nevertwice` so re-running replaces, never duplicates."""
    if not shutil.which("crontab"):
        print("[cron] `crontab` not found - add these lines to your scheduler manually:")
        for script, args, sched in _JOBS:
            print(f"    {sched} {PYTHON} {PKG / script} {args}".rstrip())
        return
    log = store_dir() / ".logs" / "cron.log"
    new = [f'{sched} {PYTHON} "{PKG / script}" {args} >> "{log}" 2>&1 {_CRON_MARK}'.replace("  ", " ")
           for script, args, sched in _JOBS]
    existing, problem = _existing_crontab()
    if problem:
        # Refusing is the whole point. `crontab -` REPLACES the crontab; writing our three lines
        # after failing to read the user's is how an installer deletes someone's scheduled
        # backups on its own documented first run.
        print(f"[cron] could not read the current crontab: {problem}")
        print("[cron] refusing to write, because `crontab -` replaces what is already there and "
              "what is already there could not be read. Add these lines yourself:")
        for l in new:
            print("    " + l)
        return
    kept = [l for l in existing if _CRON_MARK not in l]
    merged = "\n".join(kept + new).strip() + "\n"
    print("[cron] installing 3 jobs (tagged # nevertwice):")
    for l in new:
        print("    " + l)
    if not DRY:
        (store_dir() / ".logs").mkdir(parents=True, exist_ok=True)
        p = subprocess.run(["crontab", "-"], input=merged, text=True)
        print("  + crontab updated" if p.returncode == 0 else "  ! crontab update failed")


def detect_backends() -> None:
    """Show the zero-config backend auto-detection: what extraction + recall will
    use right now, with no env edits. Read straight from the runtime so install and
    runtime can never disagree (audit L-b). If NOTHING is configured, say so loudly -
    a silent success here is the top first-run surprise (make the degraded state obvious)."""
    sys.path.insert(0, str(PKG))
    try:
        import memory_hook as _m
        print("[backends] auto-detected (zero config - override in .env only if you want to):")
        print(_m.backend_report())
        no_llm = not _m.llm_available()
        no_embed = (_m.EMBED_PROVIDER == "ollama") and not _m.embedder_available()
        if no_llm or no_embed:
            print("\n  !! HEADS UP: running in DEGRADED mode.")
            if no_llm:
                print("     - No extractor. Sessions are SAVED and retried, but no new lessons are")
                print("       distilled until a backend appears. Fix: `python install.py --ollama`")
                print("       (installs Ollama models), or add one cloud key to .env (see .env.example).")
            if no_embed:
                print("     - No embedder. Recall falls back to lexical full-text search (still works,")
                print("       just less semantic). Fix: start Ollama with bge-m3 pulled.")
            print("     Nothing is broken - this is the honest fallback. Re-run this installer any time.")
    except Exception as exc:                       # detection is best-effort, never fatal
        print(f"[backends] detection skipped ({type(exc).__name__})")


def configure_profile() -> str | None:
    """Honour `--profile <name[,name]>`: persist NEVERTWICE_PROFILE into the package
    .env that the hook already loads, so the opt-in Brain layer turns on for this
    install. Validated against the known profiles; upserts (never clobbers other keys).
    Returns the active profile string, or None when the flag is absent/invalid."""
    if "--profile" not in sys.argv:
        return None
    i = sys.argv.index("--profile")
    raw = sys.argv[i + 1] if i + 1 < len(sys.argv) else ""
    valid = {"coding", "research", "general"}
    parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
    if not parts or any(p not in valid for p in parts):
        print(f"[profile] --profile expects a comma-list of {sorted(valid)}; got {raw!r} - skipped")
        return None
    value = ",".join(dict.fromkeys(parts))         # dedup, preserve order
    env_override = os.environ.get("NEVERTWICE_ENV_FILE")
    envf = Path(env_override) if env_override else (PKG / ".env")
    kept = []
    if envf.exists():
        kept = [l for l in envf.read_text(encoding="utf-8").splitlines()
                if not l.strip().startswith("NEVERTWICE_PROFILE=")]
    if DRY:
        print(f"[profile] would set NEVERTWICE_PROFILE={value} in {envf}")
        return value
    envf.parent.mkdir(parents=True, exist_ok=True)
    tmp_env = envf.with_name(f"{envf.name}.tmp-{os.getpid()}")
    tmp_env.write_text("\n".join(kept + [f"NEVERTWICE_PROFILE={value}"]) + "\n", encoding="utf-8")
    os.replace(tmp_env, envf)
    print(f"[profile] NEVERTWICE_PROFILE={value} → {envf.name}")
    return value


def print_next_steps(profile: str | None) -> None:
    """The closing message: spell out the choices a new user actually has - which
    profile is active and how to change it, and how to bring in projects they already
    have - so onboarding never leaves the Brain layer or backfill undiscovered."""
    active = profile or "coding"
    brain_on = any(p in active for p in ("research", "general"))
    print("\n--- Your options " + "-" * 47)
    print("Profiles -- how much Nevertwice remembers (active now: %s):" % active)
    print("  coding (default)    lean operational memory: mistakes, patterns, decisions")
    print("  research / general  + an opt-in Brain layer: a self-wiring knowledge graph")
    print("                      (papers, methods, datasets, ...) with per-entity cards and")
    print("                      timelines. Pull-only -- never enlarges the token budget.")
    if not brain_on:
        print("  -> doing research? re-run:  python install.py --profile research")
        print("     (or set NEVERTWICE_PROFILE=research in your .env) to switch the Brain layer on.")
    print("\nBring in projects you already have:")
    print("  * Every new session is captured automatically from now on.")
    print("  * Past Claude Code sessions backfill on the catch-up sweep (no action needed).")
    print("  * Seed a rich card for a big existing project right now:")
    print("        python -m nevertwice.bootstrap_contexts /path/to/project")
    print("  * Want guards from day one (before any history)? Seed the universal pack:")
    print("        python -m nevertwice.guards pack")
    print("\nLearn more:  docs/CONFIG.md (all tunables) and docs/BRAIN_LAYER_DESIGN.md (Brain layer)")
    print("-" * 64)


def uninstall() -> int:
    """Remove exactly the hook entries this installer added - and nothing the user wrote.

    The hooks point at `nevertwice/memory_hook.py` inside THIS checkout, under the interpreter
    that ran the installer. Delete the checkout (or `pip uninstall` and the clone with it) while
    they are still wired, and every hook command fails: `python <missing file>` exits 2, and
    Claude Code treats exit 2 from PreToolUse and UserPromptSubmit as a BLOCK - every edit, every
    command and every prompt refused, with no way left to ask the agent to repair
    settings.json. That was the likeliest failure of the launch in the third premortem
    (2026-09-23), and the reversible uninstall that prevents it existed in `nevertwice.hosts`
    with nothing a person could run to reach it. So: `python install.py --uninstall`, BEFORE
    removing the package or the clone. `--print` shows what would go and writes nothing.
    """
    sys.path.insert(0, str(PKG))
    import hosts                                       # noqa: PLC0415 - the one definition of "ours"
    result = hosts.get("claude-code").uninstall(dry_run=DRY)
    removed = result.get("removed") or []
    print(f"Nevertwice uninstall ({'DRY-RUN' if DRY else 'apply'})")
    print(f"  settings: {hosts.get('claude-code').settings_path()}")
    if removed:
        print(f"  {'would remove' if DRY else 'removed'} {len(removed)} hook entr"
              f"{'y' if len(removed) == 1 else 'ies'}:")
        for entry in removed:
            print(f"    {entry}")
    else:
        print(f"  {result.get('detail') or 'no nevertwice hook entries found'}")
    # The adapter reports the shim's own removal through `changed` (never through `removed`,
    # which is hook ENTRIES) - print it separately so it is not read as a sixth hook entry.
    shim_changed = [c for c in (result.get("changed") or [])
                    if c.replace("\\", "/").lower().endswith("nevertwice/hook_shim.py")]
    if shim_changed:
        print(f"  {'would remove' if DRY else 'removed'} the shim: {shim_changed[0]}")
    if not DRY and removed:
        print("\nDone. The package and the checkout can now be removed safely; "
              "restart your agent so the hook list reloads.")
    return 0 if result.get("ok") else 1


#: Every flag this installer understands. Anything else is refused BEFORE anything is written: an
#: unknown flag used to be ignored and the full install ran, so `--unistall` (or `--uninstall`
#: given to an installer too old to know it) wired hooks instead of removing them.
KNOWN_FLAGS = {"--print", "--profile", "--uninstall", "--ollama", "--tasks"}


def _unknown_flags(argv: list[str]) -> list[str]:
    out, skip = [], False
    for arg in argv:
        if skip:                      # the value after --profile
            skip = False
            continue
        if arg == "--profile":
            skip = True
        if arg not in KNOWN_FLAGS:
            out.append(arg)
    return out


def main() -> int:
    unknown = _unknown_flags(sys.argv[1:])
    if unknown:
        print(f"install.py: unknown argument(s) {unknown} - nothing was written.\n"
              f"  known: {', '.join(sorted(KNOWN_FLAGS))}", file=sys.stderr)
        return 2
    if "--uninstall" in sys.argv:
        return uninstall()
    print(f"Nevertwice installer ({'DRY-RUN' if DRY else 'apply'}) - python {PYTHON}\n")
    ensure_store()
    wire_hooks()
    profile = configure_profile()
    if "--ollama" in sys.argv:
        pull_models()
    if "--tasks" in sys.argv:
        register_tasks()
    print()
    detect_backends()
    print()
    mcp_snippet()
    print_next_steps(profile)
    print("\nDone. Restart your agent so the new hooks load."
          + ("  (dry-run - nothing was written)" if DRY else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
