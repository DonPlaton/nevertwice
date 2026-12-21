# -- engine part 3 of 8: the advisory lock, gardening, the processed-session DB, transcripts, the model and embedder calls, the scale index --
#
# This file is not a module. It is a contiguous slice of the engine's body, executed by
# `_engine.py` into `memory_hook`'s own `globals()` along with the other parts, in order.
#
# Why a slice and not a module. The engine's contract IS its namespace: some eighty names are
# rebound on `memory_hook` by the suites and by `_rebase_vault`, and a function only ever sees
# the globals of the module it was DEFINED in. Move a function into a real module and its reads
# of `VAULT`, `GUARD_ENFORCE` or `EARLIER_MAX_CHARS` go to that module's dictionary while every
# rebind keeps landing on `memory_hook` - the suite that sets the name stays green and checks
# nothing. Executing the parts into one dictionary keeps the namespace a single object, so the
# split is a change to the FILES and to nothing else.
#
# Lines 2004-3484 of the pre-split `_engine.py`, whose body these parts reproduce byte for byte
# (sha256 bddf5d32a8883f0fdcfbd420de58e66fc9151be1ef05c696dedb44eefd0ac40f). Order is
# load-bearing: module-level code below runs after every earlier part and before every later
# one. `tests/_engine_source.py` reconstructs the whole body from these files.
#<<<ENGINE-PART-BODY>>>
# ── Advisory lock (sentinel file, race-safe via O_EXCL) ───────────────

def _pid_alive(pid: int) -> bool:
    """Best-effort liveness check for a lock-holder PID, cross-platform. Returns True when
    uncertain so we never steal a lock from a process that might be alive.

    POSIX (macOS/Linux): `os.kill(pid, 0)` - ESRCH means dead, EPERM means alive-but-not-ours
    (still alive). Windows: OpenProcess. Without the POSIX branch a crashed holder's lock could
    only be reclaimed by the age guard (up to LOCK_STALE_S), wedging every writer on Mac/Linux
    for minutes after a crash."""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True                    # signal delivered → alive
        except ProcessLookupError:
            return False                   # ESRCH → no such process (safe to reclaim)
        except PermissionError:
            return True                    # EPERM → exists, owned by another user
        except OSError:
            return True                    # uncertain → don't steal
    try:
        import ctypes
        PROCESS_QUERY_LIMITED = 0x1000
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED, False, pid)
        if not h:
            return False  # no such process
        k.CloseHandle(h)
        return True
    except Exception:
        return True


import _thread as _vault_threads

_LOCK_THREAD_OWNERS = {}
_LOCK_THREAD_GATE = _vault_threads.allocate_lock()


def _vault_lock_after_fork() -> None:
    """Fork inherits lock bytes, but the owning parent thread cannot unlock them."""
    global _LOCK_THREAD_GATE, _LOCK_THREAD_OWNERS
    _LOCK_THREAD_GATE = _vault_threads.allocate_lock()
    _LOCK_THREAD_OWNERS = {}


if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_vault_lock_after_fork)


def _lock_thread_can_touch(lock: Path) -> bool:
    owner = _LOCK_THREAD_OWNERS.get(lock)
    return owner is None or owner == (os.getpid(), _vault_threads.get_ident())


def _lock_file() -> Path:
    # Derived from VAULT at CALL time, never snapshotted at import: an import-time
    # `VAULT / ".lock"` constant diverges from a VAULT that tests (or embedders of the
    # library) repoint after import - the mkdir then targets the new vault while the
    # lock opens inside the old, missing one (FileNotFoundError on any fresh box).
    return VAULT / ".lock"


def _lock_gate_file() -> Path:
    # Machine-local coordination belongs with the existing service files,
    # outside canonical memory and its golden/Git snapshots. Never unlink it.
    directory = VAULT / ".logs"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / ".lock.guard"


def acquire_lock(timeout_s: float = 30, *, strict_io: bool = False) -> bool:
    try:
        VAULT.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        if strict_io:
            raise
        log(f"vault lock: store unreachable ({type(e).__name__}: {e})")
        return False
    lock = _lock_file()
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with _LOCK_THREAD_GATE:
            if _acquire_vault_lease(lock, strict_io=strict_io):
                return True
        time.sleep(LOCK_RETRY_S)
    return False


def try_acquire_lock() -> bool:
    """Attempt the existing vault lock once, without sleeping on contention."""
    if not _LOCK_THREAD_GATE.acquire(blocking=False):
        return False
    try:
        return _acquire_vault_lease(_lock_file())
    finally:
        _LOCK_THREAD_GATE.release()


def _acquire_vault_lease(lock: Path, *, strict_io: bool = False) -> bool:
    """Attempt the cross-process gate while holding the thread gate."""
    acquired = False
    try:
        with _store_state.FileGate(_lock_gate_file(), strict_io=strict_io):
            acquired = _acquire_gated_lock(lock)
    except OSError as exc:
        # Gate cleanup can fail after the PID lock has been granted. Keep that
        # ownership visible so the caller releases the lock in its finally block.
        if strict_io and not acquired and not isinstance(exc, _store_state.GateBusy):
            raise
    return acquired


def _acquire_gated_lock(lock: Path) -> bool:
    """Create or reclaim while every cooperating process holds the same gate."""
    while True:
        try:
            fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            age = time.time() - lock.stat().st_mtime
            try:
                holder = int((lock.read_text() or "0").strip() or 0)
            except (ValueError, OSError):
                holder = 0
            reclaim = ((not _pid_alive(holder)) if holder > 0 else age > LOCK_STALE_S) or age > LOCK_STALE_S * 10
            if not reclaim:
                return False
            # The gate closes the stale-read/rename gap: another new owner cannot
            # be published between this liveness check and this rename.
            stale = lock.with_name(f"{lock.name}.stale.{os.getpid()}")
            os.replace(lock, stale)
            try:
                stale.unlink(missing_ok=True)
            except OSError:
                pass
            continue
        try:
            payload = str(os.getpid()).encode("ascii")
            if os.write(fd, payload) != len(payload):
                raise OSError("incomplete lock PID write")
        except BaseException:
            # Still under the gate; no cooperating process can own this file yet.
            os.close(fd)
            lock.unlink(missing_ok=True)
            raise
        else:
            os.close(fd)
        try:
            holder = (lock.read_text() or "").strip()
        except OSError:
            # Exclusive creation succeeded, and both gates still exclude other writers.
            lock.unlink(missing_ok=True)
            raise
        if holder != str(os.getpid()):
            return False
        _LOCK_THREAD_OWNERS[lock] = (os.getpid(), _vault_threads.get_ident())
        return True


def _lock_holder_pid() -> str | None:
    """The pid the lock file records: "" when there is no file or it is empty, None when it
    holds something that is not a pid.

    One reader for the three that ask - `holds_lock`, `release_lock`, `refresh_lock`. Each
    called a bare `read_text()` under `except OSError`, and `UnicodeDecodeError` is a
    ValueError, not an OSError: a lock file holding bytes the platform codec cannot decode
    (the cp1251 default on Windows/RU, the same trap already fixed for stdin) escaped all
    three. The cost is not a bad log line - `guards.persist_under_lock` opens with
    `mine = not holds_lock()`, so every serialised ledger write died there before attempting
    anything, and died as a UnicodeDecodeError rather than the `LedgerBusy` each surface
    catches. `acquire_lock` writes only ASCII, so such a file has an outside cause: a write
    cut short, a syncing folder, another tool.

    Three answers, not two, because the doors that ask mean different things by them. "" is
    an ABSENT or EMPTY file, which `release_lock` and `refresh_lock` tolerate for the reason
    written beside them: a holder can crash between creating the file and writing its pid.
    None is a file that is there and is not a pid - not ours, and not to be touched. Folding
    the second onto the first put a file that is neither empty nor ours into the tolerant
    branch, so a process holding no lock UNLINKED it: two writers in one critical section,
    which is the failure the ownership rules exist to prevent, reached through a different
    door than the stale-steal of review 2026-08. The stale ceiling frees such a file, which
    is what that ceiling is for.

    A rule in one place rather than three patches, so the fourth reader gets it.
    """
    try:
        text = (_lock_file().read_text(encoding="utf-8", errors="replace") or "").strip()
    except OSError:
        return ""                    # absent, or unreadable at the OS level: as before
    if not text:
        return ""
    return text if text.isdigit() else None


def holds_lock() -> bool:
    """Does this caller hold the vault lock right now?

    `acquire_lock` is not reentrant - it spins out its timeout against our own live pid - so a
    writer reached from inside a holder (the guard-generating pass under `consolidate --apply`)
    must take the lock only when it does not already have it, and must not release a critical
    section it did not open. Strict on purpose: a missing or unreadable lock is not ours, unlike
    `release_lock`/`refresh_lock`, which tolerate an empty file to stay compatible with a holder
    that crashed between create and pid-write.
    """
    with _LOCK_THREAD_GATE:
        return _lock_thread_can_touch(_lock_file()) and _lock_holder_pid() == str(os.getpid())


def release_lock():
    lock = _lock_file()
    with _LOCK_THREAD_GATE:
        if not _lock_thread_can_touch(lock):
            return
        try:
            if not lock.exists():
                _LOCK_THREAD_OWNERS.pop(lock, None)
                return
            with _store_state.FileGate(_lock_gate_file(), timeout_s=5):
                held = _lock_holder_pid()
                if held is None or held not in ("", str(os.getpid())):
                    return
                lock.unlink(missing_ok=True)
                _LOCK_THREAD_OWNERS.pop(lock, None)
        except OSError as exc:
            log(f"vault lock release deferred: {type(exc).__name__}: {exc}")


def refresh_lock() -> None:
    """Refresh only our own PID lock, under the same short coordination gate."""
    lock = _lock_file()
    with _LOCK_THREAD_GATE:
        if not _lock_thread_can_touch(lock):
            return
        try:
            if not lock.exists():
                return
            with _store_state.FileGate(_lock_gate_file(), timeout_s=5):
                held = _lock_holder_pid()
                if held is None or held not in ("", str(os.getpid())):
                    return
                os.utime(lock, None)
        except OSError as exc:
            log(f"vault lock refresh deferred: {type(exc).__name__}: {exc}")


# ── Gardening: archive old session notes, prune old DB entries ────────

def prune_processed_db(db: dict, days: int | None = None) -> int:
    # Resolved HERE, not in the signature: a default argument is evaluated once at
    # def time, so a module constant frozen there stops answering to the module.
    days = PRUNE_DB_AFTER_DAYS if days is None else days
    cutoff = datetime.now() - timedelta(days=days)
    pruned = 0
    stamped = 0
    for sid in list(db.keys()):
        entry = db[sid]
        if not isinstance(entry, dict):  # corrupt/legacy value - drop it
            del db[sid]
            pruned += 1
            continue
        try:
            t = datetime.fromisoformat(entry.get("processed_at", ""))
            # a tz-suffixed stamp (hand-edit / foreign writer) parses AWARE; comparing
            # it against the naive cutoff raised TypeError OUTSIDE the guard, and the
            # poisoned entry then wedged every finalize permanently (review 2026-08)
            if t.tzinfo is not None:
                t = t.astimezone().replace(tzinfo=None)
            stale = t < cutoff
        except (ValueError, TypeError):
            # No parseable date, so this entry cannot be aged out on evidence it does not
            # carry - and `continue` made it immortal, so the records that outlive a store are
            # exactly the ones nothing can reason about, in the DB the hook reads before every
            # session. Give it today's: kept this pass, ordinary from here on.
            entry["processed_at"] = datetime.now().isoformat(timespec="seconds")
            stamped += 1
            continue
        if stale:
            del db[sid]
            pruned += 1
    if pruned or stamped:
        save_processed(db)
        log(f"Pruned {pruned} old DB entries (>{days}d)"
            + (f"; dated {stamped} entry(ies) that carried none" if stamped else ""))
    return pruned


# ── Two-generation JSON state files (<name> + <name>.bak) ─────────────
# The shared shape of every state file that must survive a truncated write: processed-DB,
# embed meta, ingest watermarks, guards ledger, anticipate state. Each carried its own copy
# of this pair until the 2026-08 cleanup; both now live in `store_state.py` (GOAL E4) and are
# re-exported here, because these two names are imported by name across the package.

_load_json_generations = _store_state._load_json_generations
_save_json_generations = _store_state._save_json_generations


# ── Processed-sessions DB ─────────────────────────────────────────────

def load_processed() -> dict:
    """Falls back to the .bak generation if the primary file is missing or
    corrupt. Without this fallback a single truncated write made every session
    look unprocessed → reprocess storm with mass duplicate notes (audit F1/F30)."""
    return _load_json_generations(PROCESSED_DB, "processed-DB") or {}


def save_processed(db: dict):
    VAULT.mkdir(parents=True, exist_ok=True)
    _save_json_generations(PROCESSED_DB, json.dumps(db, ensure_ascii=False, indent=2))


def mark_processed(db: dict, session_id: str, transcript_path: str,
                   size: int | None = None):
    """Record a session as processed. `size` is the transcript's byte size AT THE
    MOMENT ITS CONTENT WAS READ (not at mark time - it may have grown during
    extraction); it is what lets _transcript_grew detect a post-compaction tail.
    None → best-effort stat now (callers that never re-visit, e.g. untracked cwd)."""
    entry = {
        "transcript": transcript_path,
        "processed_at": datetime.now().isoformat(timespec="seconds"),
    }
    if size is None and transcript_path:
        try:
            size = os.path.getsize(transcript_path)
        except OSError:
            size = None                      # file unreadable NOW - record no watermark
    # `if size:` (falsy-zero) never recorded a 0-byte watermark, so a session first
    # seen with an empty transcript could NEVER re-trigger once it grew - the whole
    # session's knowledge was permanently lost (review 2026-08). Store 0 explicitly;
    # _transcript_grew treats any recorded size, including 0, as the growth baseline.
    if size is not None:
        entry["bytes"] = int(size)
    db[session_id] = entry
    save_processed(db)


def _transcript_grew(entry, path) -> bool:
    """True when a processed transcript has grown past the byte size recorded at
    processing time. This is how the pipeline sees the post-compaction half of a
    long session: PreCompact processes the transcript-so-far and marks the sid,
    the session continues under the SAME id, and the blanket 'already processed'
    skip silently lost everything after the first compaction - on exactly the
    longest, richest sessions (review 2026-08). Legacy entries without `bytes`
    never re-trigger (no mass re-mining on upgrade)."""
    if not isinstance(entry, dict) or "bytes" not in entry:
        return False                         # legacy entry: no watermark, never re-trigger
    try:
        rec = int(entry.get("bytes") or 0)
        # Any growth counts (REMINE_MIN_GROWTH_BYTES defaults to 1). The re-mine reads
        # only the appended region, so a small tail costs one small extraction, and an
        # empty body is caught before any model call. Skipping it lost the tail for good.
        return (os.path.getsize(path) - rec) >= max(1, REMINE_MIN_GROWTH_BYTES)
    except (OSError, ValueError, TypeError):
        return False


# ── Transcript reading ────────────────────────────────────────────────

# Defense-in-depth: scrub common secret shapes BEFORE the transcript reaches
# Ollama or any written note, so a pasted key can't leak into the (Obsidian-
# Sync'd) vault (audit C2). Not full DLP - high-confidence patterns only.
# key=value / key: value form - redact the value, keep the key (group sub)
_SECRET_KV = _lazy_re(
    r'(?i)(api[_-]?key|secret[_-]?access[_-]?key|access[_-]?key[_-]?id|'
    r'secret[_-]?key|private[_-]?key|client[_-]?secret|secret|password|'
    r'passwd|access[_-]?token|token)'
    r'(\s*["\']?\s*[:=]\s*["\']?)([^\s"\',]{8,})')
# connection string - redact only the password between user: and @, keep host/db
_SECRET_CONN = _lazy_re(
    r'(?i)((?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?)://[^:\s/@]+:)'
    r'([^@\s/]{3,})(@)')
# full-redact, high-confidence token shapes (no entropy heuristics → no false
# positives on legitimate hashes/ids in code) - audit M1/I-14
_SECRET_PATTERNS = [
    re.compile(r'-----BEGIN[\s\S]{1,4000}?-----END[ A-Z]*-----'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{20,}'),       # OpenAI/Anthropic/OpenRouter sk-…
    re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}'),  # GitHub
    re.compile(r'\bglpat-[A-Za-z0-9_\-]{20,}'),   # GitLab PAT
    re.compile(r'\bAKIA[0-9A-Z]{16}\b'),          # AWS access key id
    re.compile(r'\bAIza[0-9A-Za-z_\-]{30,}'),     # Google API key (legacy)
    re.compile(r'\bAQ\.[A-Za-z0-9_\-]{20,}'),     # Google AI Studio key (new)
    re.compile(r'\bya29\.[A-Za-z0-9_\-]{20,}'),   # Google OAuth access token
    re.compile(r'\bcsk-[A-Za-z0-9]{20,}'),        # Cerebras
    re.compile(r'\bgsk_[A-Za-z0-9]{20,}'),        # Groq
    re.compile(r'\bhf_[A-Za-z0-9]{20,}'),         # HuggingFace
    re.compile(r'\bnpm_[A-Za-z0-9]{30,}'),        # npm
    re.compile(r'\b[rs]k_(?:live|test)_[A-Za-z0-9]{16,}'),  # Stripe
    re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{10,}'),  # Slack
    re.compile(r'https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,}'),
    re.compile(r'https://discord(?:app)?\.com/api/webhooks/[0-9]+/[A-Za-z0-9_\-]{20,}'),
    re.compile(r'\b\d{8,10}:[A-Za-z0-9_\-]{35,}\b'),  # Telegram bot token
    re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}'),  # Authorization: Bearer …
    re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}'),  # JWT
]


def redact_secrets(text: str) -> str:
    if not text:
        return text
    out = _SECRET_KV.sub(r'\1\2[REDACTED]', text)        # key=value → keep key
    out = _SECRET_CONN.sub(r'\1[REDACTED]\3', out)       # conn string → keep host
    for pat in _SECRET_PATTERNS:
        out = pat.sub('[REDACTED]', out)
    return out


_SYSREM_RE = _lazy_re(r"<system-reminder>.*?</system-reminder>", re.S)


def strip_injected_boilerplate(body: str, min_len: int = 200, min_repeats: int = 3) -> str:
    """Remove harness-injected scaffolding before extraction: <system-reminder> blocks,
    and any paragraph of >= min_len chars that repeats VERBATIM >= min_repeats times
    (injected global instructions - CLAUDE.md, 'Active Projects' rosters - are re-sent
    with every turn, so they dominate the transcript without being session content).
    Repeated blocks keep their FIRST occurrence, so genuinely-quoted config is still
    visible once. This is the mechanical half of the anti-confabulation defense; the
    extraction prompt's boilerplate RULE is the semantic half (review 2026-08: a live
    extractor credited one project's work to an unrelated project whose name occurred
    only in per-turn instruction boilerplate)."""
    body = _SYSREM_RE.sub(" ", body or "")
    paras = body.split("\n\n")
    if len(paras) < min_repeats:
        return body
    counts: dict = {}
    for para in paras:
        if len(para) >= min_len:
            counts[para] = counts.get(para, 0) + 1
    seen: set = set()
    out = []
    for para in paras:
        if len(para) >= min_len and counts.get(para, 0) >= min_repeats:
            if para in seen:
                continue                    # drop the 2nd..Nth verbatim copy
            seen.add(para)
        out.append(para)
    return "\n\n".join(out)


def truncate_smart(text: str, max_chars: int) -> str:
    """Keep head (project setup) + tail (final decisions) - middle is least useful."""
    if len(text) <= max_chars:
        return text
    sep = "\n\n[...middle of the transcript trimmed...]\n\n"
    head_cap = TRUNCATE_HEAD_CHARS or int(max_chars * TRUNCATE_HEAD_FRAC)
    head_len = min(head_cap, max_chars - len(sep) - 100)
    if head_len <= 0:
        # Distinguish "the user asked for tail-only" (HEAD_FRAC=0 → honor it: keep
        # the END, where the final decisions live) from "max_chars is too tiny for
        # a split" (fall back to a head slice). The old blanket `text[:max_chars]`
        # returned the exact INVERSE of a requested tail-only split, with no
        # truncation marker (review 2026-08).
        if head_cap <= 0 and max_chars > len(sep) + 100:
            return sep.lstrip() + text[-(max_chars - len(sep)):]
        return text[:max_chars]
    tail_len = max_chars - head_len - len(sep)
    return text[:head_len] + sep + text[-tail_len:]


def _iter_events(path: str, from_byte: int = 0, *, before_byte: int | None = None):
    """Yield parsed events from a JSONL transcript (resilient to partial lines).

    `from_byte` mines only the region added since a recorded watermark. Re-reading a
    grown transcript from zero is what forks a session's notes: `truncate_smart` keeps a
    head+tail window anchored to EOF, so growth slides the tail, the extractor sees a
    different document, invents different titles, and the slug-keyed absorb misses - the
    old notes are then retired as superseded by their own rename. Reading only the new
    region removes the slide at its source.
    """
    if not path or not Path(path).exists():
        return
    try:
        # errors="replace": one bad byte in a transcript must degrade (per-line
        # JSON parse skips the mojibake line), never raise UnicodeDecodeError -
        # which is a ValueError, slips past `except OSError`, and crashed the hook
        # mid-sweep, aborting every later session in the batch (audit A1).
        with open(path, encoding="utf-8", errors="replace") as f:
            if from_byte > 0:
                # Seek by BYTES but resume on a line boundary: a watermark can land
                # mid-line, and half a JSON object is not an event. Whether it landed
                # mid-line has to be CHECKED, not assumed - the watermark is recorded as
                # the file size after a completed write, so the common case is that it sits
                # exactly on a newline, and discarding unconditionally threw away the first
                # complete event of every re-mine. Measured 2026-09-02: eight events lost
                # across eight growth stages, one per trigger, silently.
                f.buffer.seek(max(0, from_byte - 1))
                mid_line = f.buffer.read(1) != b"\n"        # buffer now sits at from_byte
                if mid_line:
                    f.readline()           # discard the partial remainder of that line
            lines = f if before_byte is None else iter(f.readline, "")
            for line in lines:
                if before_byte is not None and f.tell() > before_byte:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    evt = json.loads(line)
                except json.JSONDecodeError:
                    continue
                # A line can be valid JSON and still not be an event: `[1, 2]`, `"text"`, `null`
                # and `7` all decode cleanly, and the first consumer to call `.get()` on one
                # raises AttributeError - which is not an OSError, so it escaped this function's
                # own guard and aborted `sweep_unprocessed` at `read_session_meta`, BEFORE its
                # per-candidate try, skipping every session sorted behind the bad transcript.
                # That is the outcome this function's comment above says it prevents, reached by
                # the shape rather than the bytes (T1 review 2026-09-19).
                if isinstance(evt, dict):
                    yield evt
    except OSError as e:
        log(f"Transcript read error: {e}")


def _evt_meta(evt: dict) -> tuple:
    """Pluck (cwd, timestamp) out of an event - either is may be None."""
    cwd = evt.get("cwd") or (evt.get("metadata") or {}).get("cwd")
    ts = evt.get("timestamp") or (evt.get("snapshot") or {}).get("timestamp")
    return cwd, ts


def read_session_meta(path: str) -> dict:
    """Short-circuit pass: first cwd + first timestamp. Used by sweep."""
    cwd = ts = None
    for evt in _iter_events(path):
        ec, et = _evt_meta(evt)
        cwd = cwd or ec
        ts = ts or et
        if cwd and ts:
            break
    return {"cwd": cwd, "timestamp": ts}


def _tool_result_line(block: dict, cap: int) -> str:
    """Keep a bounded observation as data, without inventing a user assertion."""
    content = block.get("content")
    if not isinstance(content, str) or not content.strip():
        return ""
    content = redact_secrets(content)
    call_id = block.get("tool_use_id")
    call_id = redact_secrets(call_id)[:80] if isinstance(call_id, str) and call_id else "unknown"
    error = block.get("is_error")
    error = error if type(error) is bool else None

    def encode(text: str, truncated: bool) -> str:
        value = json.dumps({"tool_use_id": call_id, "is_error": error,
                            "content": text, "truncated": truncated}, ensure_ascii=False)
        # splitlines recognizes these separators even inside a JSON string. Escape
        # '<' too, so quoted system-reminder text cannot control boilerplate removal.
        return (value.replace("\x85", "\\u0085").replace("\u2028", "\\u2028")
                .replace("\u2029", "\\u2029").replace("<", "\\u003c"))

    whole = encode(content, False)
    if len(whole) <= cap:
        return "tool: " + whole
    if len(encode("", True)) > cap:
        return ""
    # JSON true is shorter than false: a full string that fits only with true
    # must not be reported as truncated without actually removing anything.
    low, high = 0, min(len(content) - 1, cap)
    while low < high:
        middle = (low + high + 1) // 2
        if len(encode(content[:middle], True)) <= cap:
            low = middle
        else:
            high = middle - 1
    return "tool: " + encode(content[:low], True)


def _user_lines(content, cap: int) -> list[str]:
    if isinstance(content, str):
        return [f"USER: {content[:cap]}"] if content.strip() else []
    if isinstance(content, list):
        lines = []
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                lines.append(f"USER: {block.get('text', '')[:cap]}")
            elif block.get("type") == "tool_result":
                line = _tool_result_line(block, cap)
                if line:
                    lines.append(line)
        return lines
    return []


def _assistant_lines(content, cap: int) -> list[str]:
    if not isinstance(content, list):
        return []
    out = []
    for c in content:
        if not isinstance(c, dict):
            continue
        kind = c.get("type")
        if kind == "text":
            txt = c.get("text", "").strip()
            if txt:
                out.append(f"ASSISTANT: {txt[:cap]}")
        elif kind == "tool_use":
            inp = json.dumps(c.get("input", {}), ensure_ascii=False)
            out.append(f"TOOL[{c.get('name','')}]: {inp[:cap]}")
    return out


def _format_event(evt: dict, cap: int) -> list[str]:
    msg = evt.get("message", {})
    if evt.get("type") == "user":
        return _user_lines(msg.get("content", ""), cap)
    if evt.get("type") == "assistant":
        return _assistant_lines(msg.get("content", []), cap)
    return []


def read_transcript(path: str, from_byte: int = 0, *,
                    include_source_fragments: bool = False, source_root=None) -> dict:
    """Single full pass - returns {body, cwd, timestamp}.

    Body lines are individually capped at MAX_MESSAGE_CHARS so one giant paste
    cannot starve the rest; the global budget is then applied by truncate_smart.
    """
    lines: list[str] = []
    fragments: list[dict] = []
    source_reader = _sibling("source_fragments") if include_source_fragments else None
    tool_files: dict = {}
    file_results: list = []

    def scrub(text: str) -> str:
        return redact_secrets(_SYSREM_RE.sub(" ", text))

    cwd = ts = None
    cap = MAX_MESSAGE_CHARS
    for evt in _iter_events(path, from_byte):
        ec, et = _evt_meta(evt)
        cwd = cwd or ec
        ts = ts or et
        lines.extend(_format_event(evt, cap))
        if source_reader is not None:
            if source_root is not None:
                for call_id, file_ref in source_reader.tool_file_targets(
                        evt, cwd=ec or source_root, root=source_root, redact=scrub):
                    tool_files[call_id] = None if call_id in tool_files else file_ref
            rows = source_reader.project_event_fragments(
                evt, redact=scrub, max_source_chars=cap, max_fragment_chars=512)
            if source_root is not None:
                for row in rows:
                    if row["role"] == "tool" and row["tool_use_id"]:
                        raw = evt["message"]["content"][row["block_index"]]["tool_use_id"]
                        file_results.append((raw, raw in tool_files, row))
            fragments.extend(rows)
    earlier_files = {}
    if from_byte > 0 and file_results:
        missing = {raw for raw, _, _ in file_results if raw not in tool_files}
        if missing:
            # A result can arrive after the watermark while its tool call is in
            # the acknowledged prefix. Read only call metadata, only at capture.
            for evt in _iter_events(path, before_byte=from_byte):
                for call_id, file_ref in source_reader.tool_file_targets(
                        evt, cwd=evt.get("cwd") or source_root, root=source_root, redact=scrub):
                    if call_id in missing:
                        earlier_files[call_id] = None if call_id in earlier_files else file_ref
    for raw, call_precedes, row in file_results:
        file_ref = tool_files.get(raw) if call_precedes else earlier_files.get(raw)
        if file_ref:
            row["artifact"] = file_ref
    if from_byte > 0:
        # A re-mine reads the tail, but the session started where the FILE starts. Taking
        # the timestamp from the first event after the watermark re-dated a session that
        # crossed midnight: a new date, a new session stem, typed notes filed under the
        # wrong day, and the same-session absorb missing its own earlier notes - the fork
        # the delta read exists to prevent, reintroduced one level up (review 2026-09-05).
        head = read_session_meta(path)
        cwd = head.get("cwd") or cwd
        ts = head.get("timestamp") or ts
    result = {"body": "\n".join(lines), "cwd": cwd, "timestamp": ts}
    if include_source_fragments:
        result["source_fragments"] = fragments
    return result


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (ValueError, TypeError):
        return None


# ── Ollama ────────────────────────────────────────────────────────────

_OLLAMA_DOWN = False  # set on a connectivity/timeout error this run (audit F29)
_CLOUD_DEAD = False   # set when the active cloud backend exhausts this run → skip
#: Backend usage this run. fallback_refused / breaker_skips move only under NEVERTWICE_CLOUD_FALLBACK=0 (PREREG-V3
#: TB3(a)); they start at 0 so a record always carries a measured value.
_LLM_STATS = {"cloud": 0, "ollama": 0, "fail": 0, "fallback_refused": 0, "breaker_skips": 0}
#: Why the LAST `_json_api_call` gave up, as a stable slug - None after a success. The caller that
#: decides whether a failure is the CONTENT's (a runaway answer cut by the output cap, an
#: unparsable answer: retrying the same text is unlikely to help, so retries are bounded) or the
#: TRANSPORT's (backend down, HTTP error: the session must wait, never be parked) reads it here.
_LLM_LAST = {"failure": None}
#: Failure slugs attributable to the answer itself rather than to the backend being unreachable.
CONTENT_FAILURES = frozenset({"truncated", "unparsable", "empty", "blocked"})


def _parse_capped(raw: str, capped: bool, label: str):
    """Parse a JSON answer, knowing whether it stopped at the output cap (B1).

    A capped answer whose JSON is whole - the model closed the object and then padded, which
    `format: json` invites - is used and counted `capped`. A capped answer whose JSON is cut is a
    failure named for the cap and counted `truncated`: a bare "parse failed" is how the runaway
    looked before, and nobody could tell it from a malformed answer. An uncapped answer that does
    not parse raises, as before, into `_json_api_call`'s parse-failure branch."""
    try:
        parsed = json.loads(_strip_json_fence(raw))
    except json.JSONDecodeError:
        if not capped:
            raise
        _LLM_STATS["truncated"] = _LLM_STATS.get("truncated", 0) + 1
        _LLM_LAST["failure"] = "truncated"
        return "fail", (f"answer cut by the output cap ({EXTRACT_NUM_PREDICT} tokens) - "
                        f"its JSON is incomplete; counted as truncated")
    if capped:
        _LLM_STATS["capped"] = _LLM_STATS.get("capped", 0) + 1
        log(f"{label}: answer reached the output cap ({EXTRACT_NUM_PREDICT} tokens) with its JSON "
            f"whole - used, counted as capped")
    return "ok", parsed if isinstance(parsed, dict) else {}


def _record_usage(data: dict) -> None:
    """Add one response's reported token counts to this run's totals, in whichever shape it
    came in.

    The sleep-time judge spends a budget in TOKENS, because that is the unit the price is
    quoted in, and it charges each verdict the difference these counters moved across the
    call. Only `call_ollama` ever moved them: Gemini and the OpenAI-compatible backends return
    their counts in the same body the extractor already parses, and nobody read them. So every
    cloud verdict fell through to `TOKENS_PER_PAIR_EST = 415` - the documented estimate - and a
    run reporting "38,180 of 100,000 tokens" was reporting 92 x 415 with no measurement in it.
    `estimated_calls` was the honest half and was equal to `judged` on every cloud run.

    Recorded before the response's shape is checked, exactly as the Ollama path does it: a
    provider bills for an answer it then truncated or blocked, and a counter that only counts
    the calls that went well understates what was spent.

    An absent block adds nothing, which keeps "the backend did not say" distinguishable from
    "the backend said zero" - the estimate stays the fallback for providers that really are
    silent, rather than becoming the path.
    """
    if not isinstance(data, dict):
        return
    gem = data.get("usageMetadata")
    if isinstance(gem, dict):                                # Gemini generateContent
        _LLM_STATS["prompt_tokens"] = (_LLM_STATS.get("prompt_tokens", 0)
                                       + int(gem.get("promptTokenCount") or 0))
        _LLM_STATS["eval_tokens"] = (_LLM_STATS.get("eval_tokens", 0)
                                     + int(gem.get("candidatesTokenCount") or 0)
                                     + int(gem.get("thoughtsTokenCount") or 0))
        return
    oai = data.get("usage")
    if isinstance(oai, dict):                                # Cerebras, Groq, DeepSeek
        _LLM_STATS["prompt_tokens"] = (_LLM_STATS.get("prompt_tokens", 0)
                                       + int(oai.get("prompt_tokens") or 0))
        _LLM_STATS["eval_tokens"] = (_LLM_STATS.get("eval_tokens", 0)
                                     + int(oai.get("completion_tokens") or 0))


def ollama_alive(timeout_s: float = 4) -> bool:
    """Cheap liveness ping so the hook fails loudly instead of silently
    dropping a session when Ollama is down / reloading a model (audit F29)."""
    # deferred: keep the guard/recall hot path free of this import cost (perf audit A2)
    import urllib.error
    import urllib.request
    try:
        with urllib.request.urlopen(OLLAMA_TAGS_URL, timeout=timeout_s) as r:
            return getattr(r, "status", 200) == 200
    except Exception:
        return False


def _json_api_call(url: str, body: bytes, headers: dict, *, timeout: float,
                   retries: int, backoff: float, label: str, extract,
                   transient_http: tuple = (), cloud: bool = True,
                   http_error_log=None) -> dict:
    """The one HTTP/JSON retry loop behind every LLM backend - Ollama, Gemini and
    the OpenAI-compatible providers each carried a drifting copy until the 2026-08
    cleanup. `extract(data, last)` maps the decoded response to ("ok", dict) /
    ("retry", None) (transient empty answer - backoff unless `last`) /
    ("fail", msg). Network errors retry with linear backoff; HTTP statuses in
    `transient_http` too. On giving up the backend is marked dead for the rest of
    the run (_CLOUD_DEAD, or _OLLAMA_DOWN when cloud=False) so later calls don't
    burn more timeouts. Always returns a dict ({} on any failure)."""
    # deferred: keep the guard/recall hot path free of this import cost (perf audit A2)
    import urllib.error
    import urllib.request
    global _CLOUD_DEAD, _OLLAMA_DOWN
    _LLM_LAST["failure"] = None
    for attempt in range(retries + 1):
        last = attempt >= retries
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read())
            status, out = extract(data, last)
            if status == "ok":
                _LLM_LAST["failure"] = None
                return out
            if status == "retry" and not last:
                time.sleep(backoff * (attempt + 1))
                continue
            if out:
                log(f"{label}: {out}")
            _LLM_LAST["failure"] = _LLM_LAST["failure"] or "empty"
            return {}
        except urllib.error.HTTPError as e:
            msg = ""
            try:
                msg = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            if e.code in transient_http and not last:
                time.sleep(backoff * (attempt + 1))
                continue
            if http_error_log is not None:
                http_error_log(e, msg)
            else:
                log(f"{label} HTTP {e.code}: {_scrub_for_log(msg)}")
            if cloud and e.code in (401, 403, 429, 500, 503):
                _CLOUD_DEAD = True  # bad key or exhausted transient - skip rest of run
            _LLM_LAST["failure"] = "http"
            return {}
        except (urllib.error.URLError, TimeoutError) as e:
            if not last:
                time.sleep(backoff * (attempt + 1))
                continue
            if cloud:
                _CLOUD_DEAD = True
            else:
                _OLLAMA_DOWN = True
            log(f"{label} unreachable after {attempt + 1} tries "
                f"({_scrub_for_log(url)}): {getattr(e, 'reason', e)}")
            _LLM_LAST["failure"] = "transport"
            return {}
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            log(f"{label} parse failed: {e}")
            _LLM_LAST["failure"] = "unparsable"
            return {}
        except Exception as e:
            log(f"{label} error: {type(e).__name__}: {e}")
            _LLM_LAST["failure"] = "error"
            return {}
    return {}


def extract_temperature() -> float:
    """The extraction temperature every backend sends: NEVERTWICE_EXTRACT_TEMP, default 0.2.

    Read per call, so a benchmark can pin extraction deterministically (a stand sets it to 0); the
    default keeps the live hook's behaviour. Until stage D only the Ollama body read it and the cloud
    bodies hardcoded 0.2, so a stand that pinned it changed the local backend alone.
    """
    raw = os.environ.get("NEVERTWICE_EXTRACT_TEMP", "0.2")
    try:
        return float(raw)
    except ValueError:
        # A malformed value must not raise out of the extraction call (it used to): logged, and the default used. A
        # stand reads extract_temperature() back after import and refuses a value other than the one it declared.
        log(f"NEVERTWICE_EXTRACT_TEMP={raw[:20]!r} is not a number - using 0.2")
        return 0.2


_FALLBACK_OFF = ("0", "false", "off", "no")


def cloud_fallback_enabled_value(value: str | None) -> bool:
    """What NEVERTWICE_CLOUD_FALLBACK means: 0 / false / off / no (any case, trimmed) turn the local fallback off;
    unset, empty or anything else keep the shipped behaviour."""
    return (value or "").strip().lower() not in _FALLBACK_OFF


def cloud_fallback_enabled() -> bool:
    """Read per call (PREREG-V3 TB3(a)). Off: a failed cloud call, or a cloud the per-run breaker already marked dead,
    returns {} and is counted - it is never replaced by local Ollama, because a v3 run pins one LLM per stand."""
    return cloud_fallback_enabled_value(os.environ.get("NEVERTWICE_CLOUD_FALLBACK"))


def call_ollama(prompt: str) -> dict:
    payload = json.dumps({
        "model": OLLAMA_MODEL,
        "prompt": prompt,
        "format": "json",
        "stream": False,
        "think": False,  # qwen3.x "thinking" mode leaks structured output
        "options": {"temperature": extract_temperature(), "num_ctx": 16384,
                    "num_predict": EXTRACT_NUM_PREDICT},     # B1: a runaway answer stops at the cap
    }).encode("utf-8")

    def _extract(data, last):
        # the price in the market's units: prompt and answer tokens of every call this run (K8)
        _LLM_STATS["prompt_tokens"] = _LLM_STATS.get("prompt_tokens", 0) + int(data.get("prompt_eval_count") or 0)
        _LLM_STATS["eval_tokens"] = _LLM_STATS.get("eval_tokens", 0) + int(data.get("eval_count") or 0)
        raw = (data.get("response") or "").strip()
        if not raw:
            return "fail", "returned empty response"
        return _parse_capped(raw, data.get("done_reason") == "length", "Ollama")

    def _http_err(e, body):
        # A real HTTP response - never retried. 404 / "model not found" means the
        # tag was never pulled - give the exact fix instead of a bare HTTP code
        # (the #1 first-run stumble, launch audit).
        if e.code == 404 or "not found" in body.lower():
            log(f"Ollama model {OLLAMA_MODEL!r} not found - run: ollama pull {OLLAMA_MODEL} "
                f"(or set NEVERTWICE_MODEL / a cloud key)")
        else:
            log(f"Ollama HTTP {e.code} {e.reason} | {_scrub_for_log(body)}")

    return _json_api_call(OLLAMA_URL, payload, {"Content-Type": "application/json"},
                          timeout=OLLAMA_TIMEOUT, retries=OLLAMA_RETRIES,
                          backoff=OLLAMA_RETRY_BACKOFF, label="Ollama",
                          extract=_extract, cloud=False, http_error_log=_http_err)


# ── Gemini primary backend + unified generate_json (Gemini → Ollama) ──

def call_gemini(prompt: str) -> dict:
    """Gemini generateContent in JSON mode. Returns {} on any failure so the
    caller can fall back to Ollama. Retries transient 503/429/500/timeout."""
    url = GEMINI_URL.format(model=_safe_model_seg(GEMINI_MODEL))   # SSRF guard on the model seg
    body = json.dumps({
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": extract_temperature(),
                             "responseMimeType": "application/json",
                             "maxOutputTokens": EXTRACT_NUM_PREDICT},   # B1
    }).encode("utf-8")
    # key in a header, never the URL, so it can't leak via HTTPError.url / logs
    headers = {"Content-Type": "application/json",
               "x-goog-api-key": provider_key("gemini")}

    def _extract(data, last):
        _record_usage(data)                      # what this call cost, in the market's units
        cands = data.get("candidates") or []
        if not cands:
            block = (data.get("promptFeedback") or {}).get("blockReason")
            if block:
                _LLM_LAST["failure"] = "blocked"
                return "fail", f"blocked: {block}"   # deterministic content block - don't retry
            if not last:                             # transient empty-candidates - retry (audit B1)
                return "retry", None
            return "fail", f"no candidates ({str(data)[:120]})"
        fin = cands[0].get("finishReason", "STOP")
        parts = (cands[0].get("content") or {}).get("parts") or []
        txt = "".join(p.get("text", "") for p in parts
                      if isinstance(p, dict)).strip()
        if not txt:
            if not last:
                return "retry", None
            return "fail", f"empty text (finishReason={fin})"
        if fin and fin not in ("STOP", "MAX_TOKENS"):  # SAFETY etc. - log for diagnosability
            log(f"Gemini finishReason={fin} - response may be truncated")
        return _parse_capped(txt, fin == "MAX_TOKENS", "Gemini")

    return _json_api_call(url, body, headers, timeout=GEMINI_TIMEOUT,
                          retries=GEMINI_RETRIES, backoff=GEMINI_RETRY_BACKOFF,
                          label="Gemini", extract=_extract,
                          transient_http=(500, 503, 429))


def _call_openai_chat(prompt: str, base_url: str, api_key: str, model: str,
                      label: str, extra: dict | None = None) -> dict:
    """OpenAI-compatible chat completion in JSON mode (Cerebras, Groq). Returns
    {} on any failure so the caller falls back to Ollama. Browser UA because
    Cerebras sits behind Cloudflare. Retries transient 503/429/500/timeout."""
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
        "temperature": extract_temperature(),
        "max_tokens": EXTRACT_NUM_PREDICT,                   # B1
        **(extra or {}),                                     # a backend's own documented fields
    }).encode("utf-8")
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {api_key}", "User-Agent": _UA}

    def _extract(data, last):
        _record_usage(data)                      # what this call cost, in the market's units
        choices = data.get("choices") or []
        if not choices:
            if not last:
                return "retry", None
            return "fail", f"no choices ({str(data)[:120]})"
        msg = choices[0].get("message") or {}
        txt = (msg.get("content") or "").strip()
        fin = choices[0].get("finish_reason")
        if not txt:
            if not last:
                return "retry", None
            return "fail", f"empty content (finish_reason={fin})"
        if fin and fin not in ("stop", "length"):
            log(f"{label} finish_reason={fin}")
        return _parse_capped(txt, fin == "length", label)

    return _json_api_call(base_url, body, headers, timeout=GEMINI_TIMEOUT,
                          retries=GEMINI_RETRIES, backoff=GEMINI_RETRY_BACKOFF,
                          label=label, extract=_extract,
                          transient_http=(500, 503, 429))


def call_cerebras(prompt: str) -> dict:
    return _call_openai_chat(prompt, CEREBRAS_URL, provider_key("cerebras"),
                             CEREBRAS_MODEL, "Cerebras")


def call_groq(prompt: str) -> dict:
    return _call_openai_chat(prompt, GROQ_URL, provider_key("groq"), GROQ_MODEL, "Groq")


#: DeepSeek documents thinking as ON by default (effort high; read 2026-09-26), switched off only by
#: this body field. With it on, reasoning tokens count against B1's output cap and the JSON answer is
#: cut - every DeepSeek-backend user extracted that way. The Ollama path sends think:false for the
#: same reason (stage D, PREREG-V3 TB3(b)). Only DeepSeek documents the field; Groq and Cerebras are
#: not sent it.
DEEPSEEK_THINKING_OFF = {"thinking": {"type": "disabled"}}


def call_deepseek(prompt: str) -> dict:
    return _call_openai_chat(prompt, DEEPSEEK_URL, provider_key("deepseek"),
                             DEEPSEEK_MODEL, "DeepSeek", extra=DEEPSEEK_THINKING_OFF)


def call_cloud(prompt: str) -> dict:
    """Dispatch to the configured cloud backend (ACTIVE_CLOUD)."""
    if ACTIVE_CLOUD == "cerebras":
        return call_cerebras(prompt)
    if ACTIVE_CLOUD == "groq":
        return call_groq(prompt)
    if ACTIVE_CLOUD == "gemini":
        return call_gemini(prompt)
    if ACTIVE_CLOUD == "deepseek":
        return call_deepseek(prompt)
    return {}


def generate_json(prompt: str, project: str | None = None) -> dict:
    """Unified extraction: the configured cloud backend first (fast, off-GPU),
    local Ollama fallback on any cloud failure. A per-run circuit breaker skips a
    cloud backend already known down this run. Projects in LOCAL_ONLY_PROJECTS
    NEVER touch the cloud. Returns {} if no backend produced output.

    NEVERTWICE_CLOUD_FALLBACK=0 (PREREG-V3 TB3(a)) refuses only the FALLBACK: a failed cloud call or a dead breaker
    returns {} and is counted (fail + fallback_refused / breaker_skips); the cloud's own failure slug is kept, so a
    content failure is still bounded and a transport failure still waits. Ollama as the primary backend (no cloud
    key, or a local-only project) is unchanged."""
    local_only = is_local_only(project)
    cloud_on = bool(cloud_key()) and ACTIVE_CLOUD != "none"
    if cloud_on and not local_only and not cloud_fallback_enabled():
        if _CLOUD_DEAD:
            _LLM_STATS["fail"] += 1
            _LLM_STATS["breaker_skips"] += 1
            _LLM_LAST["failure"] = "cloud_dead"
            return {}
        res = call_cloud(prompt)
        if res:
            _LLM_STATS["cloud"] += 1
            return res
        _LLM_STATS["fail"] += 1
        _LLM_STATS["fallback_refused"] += 1
        log(f"Cloud ({ACTIVE_CLOUD}) failed - no local fallback (NEVERTWICE_CLOUD_FALLBACK=0)")
        return {}
    if cloud_on and not _CLOUD_DEAD and not local_only:
        res = call_cloud(prompt)
        if res:
            _LLM_STATS["cloud"] += 1
            return res
        log(f"Cloud ({ACTIVE_CLOUD}) failed - falling back to local Ollama")
    if not local_only and _OLLAMA_DOWN and cloud_on:
        # Ollama already failed this run and a cloud backend is primary - don't
        # burn another timeout; leave this session for a later retry.
        _LLM_STATS["fail"] += 1
        return {}
    res = call_ollama(prompt)
    if res:
        _LLM_STATS["ollama"] += 1
    else:
        _LLM_STATS["fail"] += 1
    return res


def extraction_ceiling_s() -> float:
    """Worst-case wall clock of ONE `generate_json` call, derived from this module's own
    timeouts rather than written into a comment somewhere.

    Anything that holds the vault lock across an extraction needs this number to say what its
    hold can cost: `watch` bounds its mining LOOP by wall clock, but the check runs before a
    transcript is started, so the hold is that budget plus however long the extraction already
    running takes - and the only honest bound on that term is this one. A call that times out
    everywhere pays the cloud chain and then the Ollama chain in series, each with its retries
    and its linear backoff (`_json_api_call` sleeps `backoff * (attempt + 1)` between tries).
    Both cloud backends share the GEMINI_* timeout constants, so one term covers either.
    """
    def _chain(timeout: float, retries: int, backoff: float) -> float:
        tries = max(1, int(retries) + 1)
        return timeout * tries + backoff * sum(range(1, tries))

    local = _chain(OLLAMA_TIMEOUT, OLLAMA_RETRIES, OLLAMA_RETRY_BACKOFF)
    if not (cloud_key() and ACTIVE_CLOUD != "none"):
        return float(local)
    return float(_chain(GEMINI_TIMEOUT, GEMINI_RETRIES, GEMINI_RETRY_BACKOFF) + local)


def llm_available() -> bool:
    """A backend exists if a cloud key is configured (per-call failures fall
    back) or local Ollama is up."""
    return (bool(cloud_key()) and ACTIVE_CLOUD != "none") or ollama_alive()


def llm_backend_desc() -> str:
    if cloud_key() and ACTIVE_CLOUD != "none":
        return (f"{ACTIVE_CLOUD}:{_CLOUD_MODELS.get(ACTIVE_CLOUD, '?')} (primary) "
                f"+ ollama {OLLAMA_MODEL} (fallback)")
    return f"ollama {OLLAMA_MODEL}"


def backend_report(timeout_s: float = 2.0) -> str:
    """Human-readable summary of the backends auto-detected *right now* - what
    extraction and recall will actually use with zero config. install.py prints this
    so a newcomer sees the chosen default instead of editing env vars to find out.
    Pure detection (no writes, short timeouts); safe to call anywhere."""
    lines = []
    if cloud_key() and ACTIVE_CLOUD != "none":
        lines.append(f"  extraction : cloud {ACTIVE_CLOUD}:{_CLOUD_MODELS.get(ACTIVE_CLOUD, '?')}"
                     f"  (local Ollama {OLLAMA_MODEL} as fallback)")
    elif ollama_alive(timeout_s):
        lines.append(f"  extraction : local Ollama {OLLAMA_MODEL}  (no key needed)")
    else:
        lines.append("  extraction : paused - no cloud key and Ollama is down; sessions are kept"
                     " and retried (start Ollama or add one key to begin)")
    if EMBED_PROVIDER != "ollama":
        if _embed_key():
            lines.append(f"  recall     : cloud embedder {EMBED_PROVIDER}:{EMBED_MODEL}  (semantic + lexical)")
        else:
            lines.append(f"  recall     : lexical only (FTS5) - {EMBED_PROVIDER} selected but"
                         f" {_EMBED_KEY_ENV.get(EMBED_PROVIDER, 'its key')} is unset")
    elif embedder_available(timeout_s):
        lines.append(f"  recall     : local Ollama {EMBED_MODEL}  (semantic + lexical, hybrid)")
    else:
        lines.append("  recall     : lexical only (FTS5) - start Ollama (bge-m3) for semantic recall")
    # Surface the opt-in precision lever when its deps are already on the machine, so the
    # cross-encoder that closes most of the W2/W4 embedding-compression gap is discoverable
    # instead of hidden behind an env var nobody knows to set.
    try:
        _rc = _sibling("reranker_ce")
        if _rc.available():
            if _rc.enabled():
                lines.append("  precision  : trained cross-encoder active "
                             "(NEVERTWICE_XRERANK=0 turns it off)")
            elif not _rc._model_cached():
                lines.append("  precision  : cross-encoder deps detected; run once with "
                             "NEVERTWICE_XRERANK=1 (downloads ~2 GB) - it then stays on")
            else:
                lines.append("  precision  : trained cross-encoder switched off "
                             "(NEVERTWICE_XRERANK=0)")
    except Exception:
        pass
    return "\n".join(lines)


# ── Embeddings (semantic retrieval over the vault, audit F36) ─────────

def _embed_prefix(kind: str | None) -> str:
    """Task prefix for nomic-style embedders. kind: 'query' | 'document' | None."""
    if kind == "query":
        return EMBED_QUERY_PREFIX
    if kind == "document":
        return EMBED_DOC_PREFIX
    return ""


def embed_signature() -> str:
    """Identity of the live embedder, `provider:model`. Stamped into the cache/
    index meta so a provider OR model change self-invalidates stale vectors instead
    of silently ranking the query against a different vector space."""
    return f"{EMBED_PROVIDER}:{EMBED_MODEL}"


def _embed_sig_current(stored) -> bool:
    """Does a stored embedding-model stamp match the live embedder? An unstamped
    (legacy) cache is accepted as current so an upgrade doesn't force a rebuild; a
    bare model name (a pre-provider stamp) is read as the ollama provider, so
    existing bge-m3 caches keep working without a re-embed."""
    if not stored:
        return True
    s = str(stored)
    if ":" not in s:
        s = f"ollama:{s}"
    return s == embed_signature()


def embed_cache_usable() -> bool:
    """True when the persisted vectors were produced by the live embedder. After a
    provider/model switch this is False until `embed_index.py --rebuild`, so the
    semantic paths abstain rather than cosine the query against a foreign vector
    space - self-invalidation, not silent garbage. (Lexical/FTS recall, being
    provider-independent, keeps answering meanwhile.)"""
    return _embed_sig_current(load_embed_meta().get("model"))


# Cloud embedding providers. OpenAI-compatible /v1/embeddings covers openai|voyage
# and any custom host (NEVERTWICE_EMBED_BASE_URL); gemini and cohere use their own
# request/response shapes. Keys are read at call time (so a late .env load / a test
# env is honoured) from the provider's conventional variable.
_EMBED_PROVIDER_URL = {
    "openai": "https://api.openai.com/v1/embeddings",
    "voyage": "https://api.voyageai.com/v1/embeddings",
    "cohere": "https://api.cohere.com/v2/embeddings",
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/"
               "models/{model}:embedContent"),
}
_EMBED_KEY_ENV = {"openai": "OPENAI_API_KEY", "voyage": "VOYAGE_API_KEY",
                  "cohere": "COHERE_API_KEY", "gemini": "GEMINI_API_KEY"}


def _embed_key() -> str:
    """API key for the active cloud embedding provider, '' if unset."""
    return os.environ.get(_EMBED_KEY_ENV.get(EMBED_PROVIDER, ""), "").strip()


_SAFE_MODEL_RE = _lazy_re(r"[^A-Za-z0-9._-]")


def _safe_model_seg(model: str) -> str:
    """Sanitise a model name before it is interpolated into a provider URL - defence
    against SSRF / path & query smuggling via NEVERTWICE_EMBED_MODEL / NEVERTWICE_GEMINI_MODEL
    (drop anything outside [A-Za-z0-9._-], so '/', '?', '#', '@' can't redirect the request
    to an internal host). audit 2026-06-18."""
    return _SAFE_MODEL_RE.sub("", model or "")


_BEARER_RE = _lazy_re(r"(?i)bearer\s+[A-Za-z0-9._\-]+")
# Provider key headers/fields a hostile or misconfigured endpoint could echo back into
# its error body (Gemini uses x-goog-api-key, OpenAI-compat hosts sometimes reflect an
# api_key/api-key field). Launch-round security pass 2026-06-20.
_KEYHDR_RE = _lazy_re(r"(?i)(x-goog-api-key|api[-_]?key)[\"'\s:=]+[A-Za-z0-9._\-]+")


def _scrub_for_log(s: str) -> str:
    """Strip bearer tokens and provider key headers from a third-party error body
    before it is logged (and git-committed) - a hostile endpoint could echo the
    Authorization / x-goog-api-key header back to leak the key into the log. audit
    2026-06-18, extended 2026-06-20."""
    s = _BEARER_RE.sub("Bearer <redacted>", s or "")
    return _KEYHDR_RE.sub(r"\1 <redacted>", s)


def embedder_available(timeout_s: float = 4) -> bool:
    """Is the configured embedder usable right now? Ollama → a liveness ping; a
    cloud provider → a key is configured (per-call HTTP failures fall back to the
    lexical path, exactly as a busy GPU does)."""
    if EMBED_PROVIDER == "ollama":
        return ollama_alive(timeout_s)
    return bool(_embed_key())


def _embed_http(url: str, payload: dict, headers: dict, timeout: int | None):
    """POST JSON to a cloud embeddings endpoint, return the parsed dict or None.
    One place for the UA/timeout/error logging shared by every cloud provider."""
    # deferred: keep the guard/recall hot path free of this import cost (perf audit A2)
    import urllib.error
    import urllib.request
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": _UA, **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout or EMBED_TIMEOUT) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        emsg = ""
        try:
            emsg = e.read().decode("utf-8", "replace")[:150]
        except Exception:
            pass
        log(f"Embed ({EMBED_PROVIDER}) HTTP {e.code}: {_scrub_for_log(emsg)}")
        return None
    except Exception as e:
        log(f"Embed ({EMBED_PROVIDER}) failed: {type(e).__name__}: {str(e)!a}")
        #: ascii-escape: an OS-localized error text (a Russian WinError, say) must not
        #: depend on the log reader's codepage. Came from the ollama branch, which used
        #: to build its own request and carried this fix alone.
        return None


def _embed_cloud(text: str, kind: str | None, timeout: int | None):
    """Dispatch to the configured cloud embedding provider. Returns a vector or
    None (None → caller treats it like a busy GPU and drops to lexical)."""
    key = _embed_key()
    if not key:
        log(f"Embedding provider {EMBED_PROVIDER!r} selected but {_EMBED_KEY_ENV.get(EMBED_PROVIDER, '?')}"
            " is unset - semantic recall blocked (set the key or NEVERTWICE_EMBED_PROVIDER=ollama)")
        return None
    if EMBED_PROVIDER == "gemini":
        seg = _safe_model_seg(EMBED_MODEL)        # SSRF guard: no '/?#@' into the URL
        body = {"model": f"models/{seg}", "content": {"parts": [{"text": text}]}}
        if kind in ("query", "document"):         # asymmetric retrieval task hint (quality)
            body["taskType"] = "RETRIEVAL_QUERY" if kind == "query" else "RETRIEVAL_DOCUMENT"
        data = _embed_http(_EMBED_PROVIDER_URL["gemini"].format(model=seg), body,
                           {"x-goog-api-key": key}, timeout)
        emb = (data or {}).get("embedding")
        # {"embedding": {"values": [...]}} is the documented shape, but some model
        # variants return a flat {"embedding": [...]} - accept both (launch-round audit).
        v = emb.get("values") if isinstance(emb, dict) else (emb if isinstance(emb, list) else None)
        return v if isinstance(v, list) else None
    if EMBED_PROVIDER == "cohere":
        itype = "search_query" if kind == "query" else "search_document"
        data = _embed_http(_EMBED_PROVIDER_URL["cohere"],
                           {"model": EMBED_MODEL, "texts": [text],
                            "input_type": itype, "embedding_types": ["float"]},
                           {"Authorization": f"Bearer {key}"}, timeout)
        fl = ((data or {}).get("embeddings") or {})
        fl = fl.get("float") if isinstance(fl, dict) else None
        return fl[0] if isinstance(fl, list) and fl and isinstance(fl[0], list) else None
    # openai | voyage | custom OpenAI-compatible host
    url = EMBED_BASE_URL or _EMBED_PROVIDER_URL.get(EMBED_PROVIDER, _EMBED_PROVIDER_URL["openai"])
    data = _embed_http(url, {"model": EMBED_MODEL, "input": text},
                       {"Authorization": f"Bearer {key}"}, timeout)
    arr = (data or {}).get("data")
    if isinstance(arr, list) and arr and isinstance(arr[0], dict):
        v = arr[0].get("embedding")
        return v if isinstance(v, list) else None
    return None


_EMBED_TEXT_MEMO: dict = {"key": None, "vec": None}


def _embedding_input_identity(text: str, kind: str | None,
                              project: str | None) -> tuple:
    """Effective provider input/space for the one-slot memo and persisted reuse proof."""
    raw = (text or "")[:2000]
    if EMBED_PROVIDER == "ollama":
        endpoint = OLLAMA_EMBED_URL
        raw = _embed_prefix(kind) + raw
    elif EMBED_PROVIDER == "gemini":
        endpoint = _EMBED_PROVIDER_URL["gemini"].format(model=_safe_model_seg(EMBED_MODEL))
    elif EMBED_PROVIDER == "cohere":
        endpoint = _EMBED_PROVIDER_URL["cohere"]
    else:
        endpoint = EMBED_BASE_URL or _EMBED_PROVIDER_URL.get(EMBED_PROVIDER, _EMBED_PROVIDER_URL["openai"])
    return EMBED_PROVIDER, EMBED_MODEL, project, kind, endpoint, raw


def embed_text(text: str, kind: str | None = None, timeout: int | None = None,
               project: str | None = None):
    """Return an embedding vector for `text`, or None on failure. Dispatches on
    NEVERTWICE_EMBED_PROVIDER: local Ollama (default) or a cloud provider (OpenAI-
    compatible, Voyage, Cohere, Gemini) so semantic recall can run with no local NN.
    `kind` selects the nomic task prefix (Ollama only); `timeout` lets interactive
    retrieval fail fast to lexical when the backend is slow (audit H5).

    `project` enforces the SAME privacy boundary as extraction (audit 2026-06-18 CRIT):
    when a CLOUD embedder is configured, a project in LOCAL_ONLY_PROJECTS is NEVER sent
    to it - embedding is skipped (→ text-only / lexical recall) so local-only note text
    and query prompts can't leave the machine. Ollama is local, so it needs no gate."""
    raw = (text or "")[:2000]
    if EMBED_PROVIDER != "ollama":
        # Default-DENY when the caller has no project context (review 2026-08): with
        # a local-only boundary configured, `project=None` used to fall straight
        # through to the cloud call - so callers that simply didn't thread the
        # kwarg (trajectory/query text) bypassed the exact boundary this gate
        # exists to enforce. Privacy is now a property of the resolver, not of
        # caller diligence.
        if (project is None and LOCAL_ONLY_PROJECTS) or (
                project is not None and is_local_only(project)):
            log(f"Cloud embedding skipped for {'unattributed text' if project is None else f'local-only project {project!r}'} "
                f"(provider {EMBED_PROVIDER}) - data stays on the machine; recall is "
                "lexical here (use NEVERTWICE_EMBED_PROVIDER=ollama for local semantic recall)")
            return None
    # Same current-project query on direct/cross-project recall still shares the
    # one-slot memo. Literal prefix, endpoint and project changes cannot reuse it.
    memo_key = _embedding_input_identity(text, kind, project)
    if _EMBED_TEXT_MEMO["key"] == memo_key and _valid_embedding_vector(_EMBED_TEXT_MEMO["vec"]):
        return _EMBED_TEXT_MEMO["vec"]
    if EMBED_PROVIDER != "ollama":
        vec = _embed_cloud(raw, kind, timeout)
        if _valid_embedding_vector(vec):
            _EMBED_TEXT_MEMO["key"], _EMBED_TEXT_MEMO["vec"] = memo_key, vec
        return vec
    #: Ollama goes through the same door as every cloud provider. It used to build its own
    #: `urllib` request here, which meant a harness that stubs `_embed_http` - the golden
    #: store - did not cover the configured provider, and its "deterministic" proof was
    #: ranked by the live model on 127.0.0.1 (measured 2026-09-19: 1024 real dimensions
    #: where the stub returns 48). One EMBEDDING door - the engine still opens sockets of
    #: its own for `ollama_alive` and `_json_api_call`, which are separate doors with
    #: separate stubs; this comment is not a claim about the engine as a whole.
    data = _embed_http(OLLAMA_EMBED_URL,
                       {"model": EMBED_MODEL, "input": _embed_prefix(kind) + raw},
                       {}, timeout)
    if data is None:
        return None
    embs = data.get("embeddings")
    vec = None
    if isinstance(embs, list) and embs and isinstance(embs[0], list):
        vec = embs[0]
    else:
        one = data.get("embedding")
        vec = one if isinstance(one, list) else None
    if _valid_embedding_vector(vec):
        _EMBED_TEXT_MEMO["key"], _EMBED_TEXT_MEMO["vec"] = memo_key, vec
    return vec


# In-process memo for the (large) embed cache: one run re-parsed and re-serialized
# the same ~90MB JSON once PER PROCESSED SESSION (~1s parse + ~1.6s dumps each,
# measured) though the vault lock makes this process the only writer. Keyed by
# (path, primary identity, journal identity) so an external change - another process between our runs -
# still forces a real reload. save_embed_cache refreshes the memo after writing.
#
# CONTRACT: load_embed_cache returns the memo's own dict, not a copy. The signature proves the
# FILE has not changed; it proves nothing about the dict, which callers mutate in place. So a
# caller that pops or edits the returned cache must write it with save_embed_cache before
# anything else in this process reads it - or the next load hands back a state that is on no
# disk. It was harmless while every pop was followed by its own save; once the consolidator
# started writing the cache once a run (c929fe3), a crash between the pops and the write left
# the file naming retired notes while load_embed_cache, reading the memo, reported them gone.
# The auditing session's first probe said "zero ghosts" for exactly that reason. The judge loop
# now writes on every exit but a kill; readers that must know what is ON DISK read the file.
_EMBED_CACHE_MEMO: dict = {"sig": None, "data": None}


#: B3 (premortem N4, 2026-09-25): the append-only journal beside the snapshot. A capture used to
#: rewrite the WHOLE cache, primary and `.bak` - about 280 MB of writes per captured session on the
#: owner's 115 MB store, linear in the store. Now a save that names what changed (`put`/`delete`)
#: appends those records here, and the journal is folded into the snapshot once it passes
#: max(EMBED_JOURNAL_FOLD_MIN, a tenth of the snapshot). The snapshot keeps its format, so every
#: existing store and every reader of the old shape still reads it.
#: The threshold is PROPORTIONAL to the snapshot so the amortised write per note is constant: a fold
#: costs two snapshots (primary and .bak) and comes once per snapshot/10 bytes of records, about
#: twenty records' worth per record at any size. A fixed floor of megabytes would make it grow with
#: the store up to that floor; this one only stops a tiny store folding on every note.
EMBED_JOURNAL_FOLD_MIN = 64 * 1024


def _journal_path(snapshot: Path | None = None) -> Path:
    """Call-time derived from EMBED_CACHE, so it follows `_rebase_vault` and a test that rebinds
    `m.EMBED_CACHE` - a module constant would bake the store the process imported with."""
    path = EMBED_CACHE if snapshot is None else snapshot
    return path.with_name(path.name + ".journal")


def _snapshot_base():
    """The identity a journal is written against: the snapshot's size, mtime and a hash of its
    first and last 64 KiB. Size and ends alone would miss a same-length rewrite of the middle;
    the mtime catches it for free (auditor, 2026-09-25). None when there is no snapshot."""
    import hashlib                       # noqa: PLC0415 - off the hot path (3 ms an import)
    try:
        st = EMBED_CACHE.stat()
        with open(EMBED_CACHE, "rb") as fh:
            head = fh.read(65536)
            tail = b""
            if st.st_size > 65536:
                fh.seek(max(65536, st.st_size - 65536))
                tail = fh.read(65536)
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
            "ends": hashlib.sha256(head + tail).hexdigest()[:16]}


def _set_aside_journal(why: str) -> bool:
    """A journal that cannot be replayed is renamed, never deleted: it names notes whose vectors
    `embed_index` can rebuild, and it is the evidence of what went wrong. The cooperating
    writer holds the vault lock so simultaneous recoveries cannot choose the same name."""
    jp = _journal_path()
    if not jp.exists():
        return True
    base = jp.with_name(f"{jp.name}.stale-{datetime.now():%Y%m%d-%H%M%S}")
    for ordinal in range(10000):
        dest = base if ordinal == 0 else base.with_name(f"{base.name}-{ordinal}")
        if not os.path.lexists(dest):
            break
    else:
        log(f"Embed cache journal could not be set aside ({why}): no available recovery name")
        return False
    try:
        os.replace(jp, dest)
        log(f"Embed cache journal set aside as {dest.name}: {why} - its notes are recallable "
            f"lexically; python -m nevertwice.embed_index re-embeds them")
        return True
    except OSError as e:
        log(f"Embed cache journal could not be set aside ({why}): {e}")
        return False


def _replay_journal(data: dict, raw: bytes, base: dict, *, integrity=None) -> dict:
    """Apply captured journal bytes only to the snapshot they name.

    A torn LAST line (a crash mid-append) costs that line. A bad line anywhere else stops the
    replay loudly - what follows it cannot be trusted to be in order. A journal whose base is not
    this snapshot (for example, during a fold) is excluded and left at its path."""
    lines = raw.split(b"\n")
    try:
        header = json.loads(lines[0])
    except ValueError:
        header = None
    if not isinstance(header, dict) or header.get("journal") != 1:
        log("Embed cache journal ignored: no readable header")
        if integrity is not None and raw:
            integrity["complete"] = False
        return data
    if header.get("base") != base:
        log("Embed cache journal ignored: it was written against another snapshot")
        if integrity is not None:
            integrity["complete"] = False
        return data
    last = len(lines) - 1
    for i in range(1, len(lines)):
        ln = lines[i].strip()
        if not ln:
            continue
        try:
            op = json.loads(ln)
        except ValueError:
            if i == last:
                log("Embed cache journal: a torn last line (a crash mid-append) - skipped")
            else:
                log(f"Embed cache journal: line {i + 1} is unreadable - replay STOPPED there; "
                    f"python -m nevertwice.embed_index re-embeds what follows it")
                if integrity is not None:
                    integrity["complete"] = False
            break
        if not isinstance(op, dict):
            continue
        if isinstance(op.get("put"), str) and isinstance(op.get("rec"), dict):
            data[op["put"]] = op["rec"]
        elif isinstance(op.get("del"), list):
            for stem in op["del"]:
                data.pop(stem, None)
    return data


def _journal_append(put: dict, delete) -> None:
    """Append records, fsync'd. A torn tail left by an earlier crash is cut first, so the new
    record starts on a line of its own instead of gluing onto half a line."""
    jp = _journal_path()
    out = []
    size = jp.stat().st_size if jp.exists() else 0
    if size == 0:
        out.append(json.dumps({"journal": 1, "base": _snapshot_base()}))
    else:
        with open(jp, "rb+") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                _finish_journal_tail(fh)
    for stem, entry in (put or {}).items():
        out.append(json.dumps({"put": stem, "rec": entry}, ensure_ascii=False))
    gone = sorted(set(delete or ()))
    if gone:
        out.append(json.dumps({"del": gone}, ensure_ascii=False))
    if not out:
        return
    with open(jp, "ab") as fh:
        fh.write(("\n".join(out) + "\n").encode("utf-8"))
        fh.flush()
        os.fsync(fh.fileno())


def _journal_fits() -> bool:
    """True while the journal is small enough to keep appending to rather than fold."""
    try:
        size = _journal_path().stat().st_size
        snap = EMBED_CACHE.stat().st_size
    except OSError:
        return True
    return size <= max(EMBED_JOURNAL_FOLD_MIN, snap // 10)


class CacheReadUnavailable(RuntimeError):
    """No compatible cache generation could be admitted in the bounded read."""


class CacheWriteUnavailable(RuntimeError):
    """Canonical notes may be saved, but search publication is incomplete."""

def _cache_stamp(st):
    # Windows path stat and handle fstat can report different ctime for the same file.
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _cache_path_stamp(path: Path):
    try:
        return _cache_stamp(path.stat())
    except FileNotFoundError:
        return None


def _cache_pair_stamp(path: Path, journal: Path):
    return str(path), _cache_path_stamp(path), _cache_path_stamp(journal)


def _embed_cache_sig():
    """Best-effort stamp for writers and the near-duplicate memo."""
    path = EMBED_CACHE
    try:
        stamp = _cache_pair_stamp(path, _journal_path(path))
    except OSError:
        return None
    return stamp if stamp[1] is not None else None


def _capture_cache_bytes(path: Path, stamp) -> bytes | None:
    if stamp is None:
        return None  # The final pathname probe must confirm this absence.
    try:
        stream = path.open("rb")
    except FileNotFoundError as e:
        raise CacheReadUnavailable(f"Cache file disappeared: {path.name}") from e
    with stream:
        before = os.fstat(stream.fileno())
        if _cache_stamp(before) != stamp:
            raise CacheReadUnavailable(f"Cache file replaced before read: {path.name}")
        raw = stream.read()
        after = os.fstat(stream.fileno())
        if _cache_stamp(after) != stamp or len(raw) != before.st_size:
            raise CacheReadUnavailable(f"Cache file changed during read: {path.name}")
    return raw


def _read_cache_snapshot(path: Path, stamp, *, need_base: bool = False):
    raw = _capture_cache_bytes(path, stamp)
    if raw is None:
        return None, None
    base = None
    if need_base:
        import hashlib                   # noqa: PLC0415 - cold journal admission only
        size = len(raw)
        head = raw[:65536]
        tail = raw[max(65536, size - 65536):] if size > 65536 else b""
        base = {"size": size, "mtime_ns": stamp[3],
                "ends": hashlib.sha256(head + tail).hexdigest()[:16]}
    # Retain the old text-reader encoding and universal newline handling. Release
    # the full raw snapshot before building the parsed dict.
    content = raw.decode("utf-8", errors="replace")
    del raw
    if "\r" in content:
        content = content.replace("\r\n", "\n").replace("\r", "\n")
    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        log(f"Embed cache unreadable ({path.name}): {e}")
        return None, None
    return (data, base) if isinstance(data, dict) else (None, None)


def _publish_embed_cache(sig, data, *, complete=True) -> None:
    global _EMBED_CACHE_MEMO
    _EMBED_CACHE_MEMO = {"sig": sig, "data": data, "complete": complete}


def _forget_memo() -> None:
    """F13: after a save that did not reach the disk, memory must not claim what the disk lacks."""
    _publish_embed_cache(None, None)


def _load_cache_generation(path: Path, journal: Path, sig) -> dict:
    _, primary_stamp, journal_stamp = sig
    primary_error = None
    try:
        data, base = _read_cache_snapshot(path, primary_stamp, need_base=journal_stamp is not None)
    except OSError as e:
        log(f"Embed cache unreadable ({path.name}): {e}")
        primary_error = e
        data = None
    if data is not None:
        raw = _capture_cache_bytes(journal, journal_stamp)
        if sig != _cache_pair_stamp(path, journal) or path != EMBED_CACHE:
            raise CacheReadUnavailable("Cache generation changed during capture")
        integrity = {"complete": True}
        if raw is not None:
            data = _replay_journal(data, raw, base, integrity=integrity)
        _publish_embed_cache(sig, data, complete=integrity["complete"])
        return data

    bak = path.with_name(path.name + ".bak")
    bak_stamp = _cache_path_stamp(bak)
    data, _ = _read_cache_snapshot(bak, bak_stamp)
    if (bak_stamp != _cache_path_stamp(bak) or sig != _cache_pair_stamp(path, journal)
            or path != EMBED_CACHE):
        raise CacheReadUnavailable("Cache generation changed during backup recovery")
    if data is not None:
        log("Primary embed cache corrupt - recovered from .bak")
        if journal_stamp is not None:
            log("Embed cache journal ignored: the primary snapshot was unreadable and .bak was loaded")
        return data
    if primary_error is not None:
        raise primary_error
    if primary_stamp is not None:
        log("Embed cache corrupt and no valid .bak - semantic recall DISABLED "
            "until `embed_index.py --rebuild`")
    return {}


def load_embed_cache() -> dict:
    """Borrow a warm cache or capture a snapshot with its compatible journal prefix."""
    last_error = None
    for _ in range(3):
        path = EMBED_CACHE
        journal = _journal_path(path)
        try:
            sig = _cache_pair_stamp(path, journal)
            memo = _EMBED_CACHE_MEMO
            if sig[1] is not None and sig == memo["sig"]:
                data = memo["data"]
                if data is not None and path == EMBED_CACHE:
                    return data
            return _load_cache_generation(path, journal, sig)
        except (CacheReadUnavailable, OSError) as e:
            # A retained traceback would also retain the rejected parsed snapshot.
            last_error = f"{type(e).__name__}: {e}"
    raise CacheReadUnavailable(f"Cache read unavailable after three attempts: {last_error}")


def save_embed_cache(cache: dict, *, put: dict | None = None, delete=None) -> bool:
    """Write the cache; True when it reached the disk.

    With `put` (stem -> entry) and/or `delete` (stems) the caller names what changed, and those
    records are APPENDED to the journal - one note's worth of bytes, whatever the store's size
    (B3). Without them the whole snapshot is written, as bulk writers (embed_index, the
    consolidator, migrations) need, and the journal is folded away. A journal past its threshold
    is folded on the next hinted save. `cache` is always the whole in-memory state: it is what a
    fold writes and what the memo holds."""
    hinted = put is not None or delete is not None
    if not _cache_generation_safe():
        log("Embed cache save refused: the current search generation is incomplete")
        _forget_memo()
        return False
    # An empty cache is the truth, not a transient read failure, when the caller NAMED its
    # deletions (hinted) or when it is the very dict load_embed_cache handed out from a good
    # snapshot and the caller emptied it by pops (the CONTRACT above: load, mutate, save). A
    # failed load returns a fresh {} that is never the memo's dict, and that one is still
    # refused. Refusing the second kind left the vectors of the last reverted/retired notes on
    # disk while the memo said they were gone (migrate.revert, B3 review).
    if not cache and not hinted and cache is not _EMBED_CACHE_MEMO["data"]:
        # F13 (xhigh review): refuse to overwrite a NON-empty on-disk cache with an empty one.
        # `cache` reaches {} in the caller's hands when both generations were transiently
        # unreadable (a lock steal, a crash between file ops) - load_embed_cache's own fallback -
        # and a caller that then saves it back turns a transient read failure into permanent
        # loss, indistinguishable on disk from a genuinely empty vault. `embed_index.py --rebuild`
        # is the deliberate way to write a real empty cache.
        try:
            if EMBED_CACHE.exists() and EMBED_CACHE.stat().st_size > 2:
                log("Embed cache save refused: in-memory cache is empty but the on-disk cache is "
                    "not - run embed_index.py --rebuild if the vault is genuinely empty")
                _forget_memo()
                return False
        except OSError:
            pass
    try:
        if hinted and EMBED_CACHE.exists():
            jp = _journal_path()
            if jp.exists() and jp.stat().st_size > 0 and not _journal_on_this_snapshot():
                # A non-cooperating writer may have changed the journal after admission.
                log("Embed cache save refused: journal no longer matches the snapshot")
                _forget_memo()
                return False
            else:
                _journal_append(put or {}, delete)
                if not _journal_fits():
                    try:
                        _fold(cache)
                    except OSError as e:
                        # The records are durable in the journal; only the fold failed, and the
                        # next save retries it. Snapshot and .bak are untouched (atomic replace).
                        log(f"Embed cache journal fold failed ({e}) - the records are in the "
                            f"journal; the fold is retried on the next save")
                _publish_embed_cache(_embed_cache_sig(), cache)
                return True
        _fold(cache)
        return True
    except OSError as e:
        log(f"Embed cache save failed: {e}")
        _forget_memo()
        return False


def _fold(cache: dict) -> None:
    """The whole in-memory state as the snapshot, then the journal removed."""
    # prev=False: a 90 MB rebuildable cache earns no rollback copy (store_state).
    _save_json_generations(EMBED_CACHE, json.dumps(cache, ensure_ascii=False), prev=False)
    # The snapshot now holds everything the journal did. Removing the journal second means a
    # crash between the two leaves a journal whose base is no longer this snapshot, so a reader
    # excludes it and never replays it twice.
    _journal_path().unlink(missing_ok=True)
    _publish_embed_cache(_embed_cache_sig(), cache)


def _journal_on_this_snapshot() -> bool:
    try:
        first = _journal_path().read_bytes().split(b"\n", 1)[0]
        header = json.loads(first)
    except (OSError, ValueError):
        return False
    return (isinstance(header, dict) and header.get("journal") == 1
            and header.get("base") == _snapshot_base())


def load_embed_meta() -> dict:
    """Two-generation load, loudly on recovery: the meta stamp is the ONLY thing
    standing between a stale-space cache and cross-model cosine garbage (both
    bge-m3 and its successors are 1024-dim, so no dimension guard can catch it) -
    silently mapping a corrupt meta to {} made _embed_sig_current fail open."""
    d = _load_json_generations(EMBED_META, "embed meta")
    if d is None and EMBED_META.exists():
        log("Embed meta corrupt and no valid .bak - the cache's embedding space is "
            "UNKNOWN; run embed_index.py --rebuild to re-stamp it")
    return d or {}


def save_embed_meta(meta: dict) -> bool:
    try:
        _save_json_generations(EMBED_META, json.dumps(meta, ensure_ascii=False))
        return True
    except OSError as e:
        log(f"Embed meta save failed: {e}")
        return False


def cache_is_prefixed() -> bool:
    """Whether stored vectors used task prefixes. Explicit meta wins; otherwise
    an empty cache adopts the configured default and a populated legacy cache is
    treated as unprefixed - so we never query a cache in a mismatched mode."""
    meta = load_embed_meta()
    if "prefixed" in meta:
        return bool(meta["prefixed"])
    return EMBED_USE_PREFIX if not EMBED_CACHE.exists() else False


def doc_embed_kind() -> str | None:
    return "document" if cache_is_prefixed() else None


def query_embed_kind() -> str | None:
    return "query" if cache_is_prefixed() else None


# ── SQLite scale-index integration (audit C2/C3) ──────────────────────
# The JSON embedding cache stays the durable, human-diffable rebuild source and
# the consolidation substrate. But parsing it whole on every prompt does not
# scale (63 MB / ~0.7 s at 3k notes, linear). The retrieval hot path therefore
# reads candidates from a derived SQLite index - opened instantly, project-
# filtered in SQL - which the hook keeps current incrementally. Lazy import keeps
# the dependency one-way (index_sqlite imports memory_hook, not vice-versa).

def _scale_index():
    try:
        return _sibling("index_sqlite")
    except Exception as e:
        log(f"scale-index unavailable: {e}")
        return None


def scale_index_ready() -> bool:
    """True when the SQLite index exists AND was built for the live embedding
    model - only then can the hot path skip the whole-cache JSON parse without
    ranking the query against stale-model vectors (audit A5). An unstamped legacy
    index (no meta) is accepted as current so an upgrade doesn't force a rebuild."""
    idx = _scale_index()
    try:
        if not idx:
            return False
        # A current index always carries a stamped `meta`, so its presence doubles as
        # the existence check - one connection, not index_exists()+index_meta() (round 3).
        meta = idx.index_meta()
        if not meta or meta.get("vec_format") != idx.VEC_FORMAT:
            return False        # absent/legacy/stale-format → ensure() rebuilds; cache meanwhile
        if meta.get("lex_format", "raw") != idx.LEX_FORMAT:
            return False        # FTS text tokenised the other way → ensure() rebuilds it
        return _embed_sig_current(meta.get("model"))
    except Exception:
        return False


def ensure_scale_index() -> None:
    """Build the SQLite index on first need so the fast retrieval path is actually
    taken (audit A2): the accelerator otherwise stayed dormant until the next write,
    leaving every prompt to parse the whole JSON cache. Builds only when ABSENT -
    a model-stale index is left to `scale_index_ready()`/`embed_index --rebuild`,
    never rebuilt here (that would loop every session on an un-re-embedded store)."""
    idx = _scale_index()
    if not idx:
        return
    try:
        meta = idx.index_meta()      # {} when absent/legacy - one connection (round 3)
        # present AND current pack format → nothing to do. A model-stale index is
        # deliberately NOT rebuilt here (it needs a re-embed, not a rebuild - that
        # would loop every session); only absence or a format change triggers a
        # build, and a format change is always fixable from the float32 cache (P3).
        if meta and meta.get("vec_format") == idx.VEC_FORMAT \
                and meta.get("lex_format", "raw") == idx.LEX_FORMAT:
            return
        if not load_embed_cache():
            return
        idx.build()
    except Exception as e:
        log(f"scale-index ensure skipped: {e}")


def _scale_candidates(project: str, cross: bool = False, query: str | None = None):
    """Project-filtered candidate records from the SQLite index, or None when no
    index exists / a read fails (caller then falls back to the JSON cache). On a
    large project, FTS-prefilters to the top candidates so cosine cost stays bounded
    (improvement P1); small/normal projects keep an exact full scan."""
    idx = _scale_index()
    if not idx:
        return None
    try:
        # Gate on scale_index_ready(), NOT just index_exists(): a stale-format or
        # stale-model index must fall through to the JSON cache instead of being read
        # (P3 reads float16 - a misread of a legacy float32 BLOB is garbage). ensure()
        # normally rebuilds first, but if its rebuild failed we must still not read it.
        if not scale_index_ready():
            return None
        limit = None
        if query and idx.candidate_count(project, cross) > RETRIEVAL_PREFILTER_LIMIT:
            limit = RETRIEVAL_PREFILTER_LIMIT
        return idx.iter_candidates(project, cross=cross, query=query, limit=limit)
    except Exception as e:
        log(f"scale-index read failed - falling back to JSON cache: {e}")
        return None


def sync_scale_index(records: dict | None = None, delete: list | None = None) -> bool:
    """Keep the SQLite accelerator current: build it from the cache if missing,
    else upsert `records` (stem->record) and delete `delete` stems. Derived &
    rebuildable. The JSON cache remains the source of truth; a failed index update
    is logged and returned to callers so they can report incomplete publication."""
    idx = _scale_index()
    if not idx:
        return True
    try:
        if delete and not records:
            # Stem deletion needs no vector decoding or full rebuild, and must
            # also prune a graph-only index without creating a missing database.
            if idx.db_path().is_file():
                idx.delete(delete)
            return True
        if idx.index_exists():
            meta = idx.index_meta()
            if meta is None or meta.get("vec_format") != idx.VEC_FORMAT:
                idx.build()        # present but stale/unstamped pack format → full rebuild
                return True
            if records:
                idx.upsert(records)
                idx.upsert_graph(list(records))   # F4: keep the entity/relation graph rows current
            if delete:
                idx.delete(delete)                # delete() prunes the graph rows too (F4)
        elif records:
            # No index yet → build it, but ONLY when there is content to add. A bare delete has
            # nothing to prune from a non-existent index, and a build triggered mid-write (e.g. a
            # supersede firing before its replacement note is on disk) would snapshot a partial
            # store and leave a stale graph index live. The next note write builds it complete.
            idx.build()
        return True
    except Exception as e:
        log(f"scale-index sync skipped: {e}")
        return False


def rebuild_scale_index() -> None:
    """Full rebuild of the SQLite index from the current cache - for after bulk
    mutations (consolidation merges/archival, embed_index --rebuild) where an
    incremental sync can't track every change. Derived & rebuildable: failures
    are logged and ignored."""
    idx = _scale_index()
    if not idx:
        return
    try:
        idx.build()
    except Exception as e:
        log(f"scale-index rebuild skipped: {e}")
