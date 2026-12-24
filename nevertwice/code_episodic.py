"""Deterministic 0-LLM coding failure-signature extractor (Milestone V1.1).

Extracts compact, reusable ``mistake`` records from coding session transcripts
using only Python's standard library (``json``, ``os``, ``re``):

* Python / JS / Rust / Go tracebacks and explicit error lines
* ``TOOL[Bash]: {...}`` / ``$ ...`` / test-runner commands
* Unified diff hunks (removed buggy lines vs added fix lines)
* Concise bug-and-fix prose mentioning source files and code constructs
* Verification signals (e.g. ``4 passed, 0 failed``, ``OK``, ``tests pass``)

Zero network, zero model calls, zero fine-tuning, deterministic O(N) scanning.
"""
from __future__ import annotations

import json
import os
import re

__all__ = ["extract_code_signatures", "extract_code_entities"]

MAX_ITEMS = 6
MAX_SCAN_CHARS = 200_000
MAX_TITLE_CHARS = 80
MAX_DESC_CHARS = 360
MAX_PREV_CHARS = 220
MAX_ENTITIES = 8
MAX_TAGS = 5
MAX_TB_SCAN_CHARS = 4_000
MAX_TB_LINES = 60

_SOURCE_EXT_PAT = (
    r"(?:py|ts|tsx|js|jsx|rs|go|cpp|cc|c|h|hpp|java|kt|rb|php|sql|toml|yaml|yml|json|sh|ps1)"
)
_FILE_RE = re.compile(
    rf"(?<![\w./\\-])((?:[A-Za-z_][\w.-]*[\\/])*[\w.-]+\.{_SOURCE_EXT_PAT})\b"
)
_TB_HEADER = "Traceback (most recent call last):"
_TB_ERR_LINE_RE = re.compile(
    r"^\s*([A-Za-z_][\w.]*(?:Error|Exception|Warning|Fault|Failure))(?::\s*([^\n]{0,240}))?$"
)
_TB_FRAME_RE = re.compile(
    r'File\s+"([^"\n]+)",\s+line\s+(\d+)(?:,\s+in\s+([A-Za-z_]\w*))?'
)
_GENERIC_ERROR_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9.]*(?:Error|Exception|Fault|Failure)):\s*([^\n]{1,220})"
    r"|(?P<rust>panicked at\s+[^\n]{1,180}|error\[E\d+\]:\s*[^\n]{1,180})"
    r"|(?P<fail>(?:^|\n)\s*(?:FAIL:|FAILED\s+)[^\n]{1,180})"
)
_TOOL_JSON_RE = re.compile(r"^tool:\s*(\{.*\})\s*$", re.MULTILINE)
_TOOL_CALL_RE = re.compile(r"^TOOL\[([^\]]+)\]:\s*(\{.*\})\s*$", re.MULTILINE)
_CMD_LINE_RE = re.compile(
    r"^\s*(?:\$\s+)?((?:pytest|python3?|py\s+-m|unittest|npm\s+test|pnpm\s+test|"
    r"cargo\s+test|go\s+test|git\s+(?:diff|apply|commit|checkout|rebase))\b[^\n]{0,180})",
    re.MULTILINE,
)
_UNIFIED_HEADER_RE = re.compile(r"^(?:---|\+\+\+)\s+[ab]/([^\s]+)", re.MULTILINE)
_DIFF_REM_RE = re.compile(r"^-(?!-)\s*\S", re.MULTILINE)
_DIFF_ADD_RE = re.compile(r"^\+(?!\+)\s*\S", re.MULTILINE)
_FENCE_OPEN_RE = re.compile(r"^\s*```(?:diff|patch|[A-Za-z0-9_+-]+)?\s*$", re.IGNORECASE)
_FENCE_CLOSE_RE = re.compile(r"^\s*```\s*$")
_VERIFY_RE = re.compile(
    r"(?:\b[1-9]\d*\s+passed\b|\b0\s+failed\b|\btests?\s+pass(?:ed|ing)?\b|"
    r"\ball\s+pass(?:ed)?\b|\bverified\b|(?:^|\n)\s*OK\s*(?:$|\n)|"
    r"(?:^|\n)\s*PASS\b)",
    re.IGNORECASE,
)
_BUG_CUE_RE = re.compile(
    r"\b(?:bug|fixed?|fail(?:ed|s|ing)?|broke|broken|crash(?:ed|es)?|wrong|"
    r"precision|drift|injection|naive|race|leak|mistake|instead\s+of|"
    r"never|avoid|root\s+cause|replaced|mismatch|unsafe|vulnerability)\b",
    re.IGNORECASE,
)
_DOTTED_CALL_RE = re.compile(r"\b([A-Za-z_]\w*\.[A-Za-z_]\w*(?:\.[A-Za-z_]\w+)*)\s*\([^)\n]{0,60}\)")
_BACKTICK_RE = re.compile(r"`([^`\r\n]{2,80})`")
_DEF_CLASS_RE = re.compile(r"\b(?:def|class)\s+([A-Za-z_]\w*)")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_WS_RE = re.compile(r"\s+")
_REPLACED_RE = re.compile(
    r"\breplaced\s+`?([^`,.;\n]{2,60}?)`?\s+with\s+`?([^`,.;\n]{2,60}?)`?(?=[.,;\n]|$)",
    re.IGNORECASE,
)
_AVOID_USE_RE = re.compile(
    r"\b(?:avoid|never\s+use|do\s+not\s+use|don['’]t\s+use)\s+`?([^`,.;\n]{2,60}?)`?"
    r"(?:\s*(?:;|,|and)\s*(?:use|prefer|switch\s+to)\s+`?([^`,.;\n]{2,60}?)`?)?(?=[.,;\n]|$)",
    re.IGNORECASE,
)
_SECRET_SHAPE_RE = re.compile(
    r"(?:^\[REDACTED\]$|^sk-[A-Za-z0-9_-]{12,}|^ghp_[A-Za-z0-9]{12,}|"
    r"^AKIA[0-9A-Z]{16}$|^AIza[0-9A-Za-z_-]{20,}|^xox[baprs]-[A-Za-z0-9-]{10,})",
    re.IGNORECASE,
)
_FILE_EXT_SET = frozenset(_SOURCE_EXT_PAT[3:-1].split("|"))
_NOISE_PREFIXES = ("USER:", "ASSISTANT:", "TOOL[", "tool:", "Working directory:", "Trigger:")


def _compact(text: str, limit: int) -> str:
    s = _WS_RE.sub(" ", (text or "").strip())
    if len(s) <= limit:
        return s
    cut = s[: max(1, limit - 1)].rsplit(" ", 1)[0]
    if len(cut) < limit // 2:
        cut = s[: max(1, limit - 1)]
    return cut.rstrip(" ,;:-") + "…"


def _bound_text(text: str, limit: int | None = None) -> str:
    if limit is None:
        limit = MAX_SCAN_CHARS
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    head = limit // 2
    tail = limit - head
    return text[:head] + "\n" + text[-tail:]


def _norm_file(path: str) -> str:
    p = path.strip().replace("\\", "/")
    if p.startswith("./"):
        p = p[2:]
    return p


def _is_filename(tok: str) -> bool:
    s = tok.strip()
    if "." not in s or "(" in s or " " in s:
        return False
    return s.rsplit(".", 1)[-1].lower() in _FILE_EXT_SET


def _is_secret_token(tok: str) -> bool:
    return bool(_SECRET_SHAPE_RE.search((tok or "").strip()))


def _scan_fenced_blocks(text: str) -> tuple[list[str], str]:
    """Single linear O(N) pass returning ``(closed_block_bodies, prose_without_fences)``.

    Never backtracks on repeated unclosed ```` ``` ```` lines.
    """
    blocks: list[str] = []
    prose_lines: list[str] = []
    in_fence = False
    cur: list[str] = []
    for line in (text or "").splitlines():
        if not in_fence:
            if _FENCE_OPEN_RE.match(line):
                in_fence = True
                cur = []
            else:
                prose_lines.append(line)
        else:
            if _FENCE_CLOSE_RE.match(line):
                blocks.append("\n".join(cur))
                cur = []
                in_fence = False
            else:
                cur.append(line)
    # Unclosed trailing fence is kept as prose (not dropped or re-scanned quadratically).
    if in_fence and cur:
        prose_lines.extend(cur)
    return blocks, "\n".join(prose_lines)


def _iter_tracebacks(text: str):
    """Linear bounded scanner for Python tracebacks (avoids O(N^2) regex backtracking)."""
    pos = 0
    total = len(text)
    while pos < total:
        idx = text.find(_TB_HEADER, pos)
        if idx < 0:
            break
        end_limit = min(total, idx + MAX_TB_SCAN_CHARS)
        lines = text[idx:end_limit].splitlines()[:MAX_TB_LINES]
        found_err = None
        err_idx = -1
        for i in range(1, len(lines)):
            em = _TB_ERR_LINE_RE.match(lines[i])
            if em:
                found_err = em
                err_idx = i
                break
        if found_err is not None:
            tb_block = "\n".join(lines[: err_idx + 1])
            yield tb_block, found_err.group(1).strip(), (found_err.group(2) or "").strip()
            pos = idx + len(tb_block)
        else:
            pos = idx + len(_TB_HEADER)


def _normalize_transcript(transcript: str) -> tuple[str, list[str], bool]:
    """Unpack JSON ``tool:`` / ``TOOL[Bash]:`` wire lines without duplicating raw JSON lines."""
    bounded = _bound_text(transcript or "")
    out_lines: list[str] = []
    commands: list[str] = []
    saw_tool_error = False

    for line in bounded.splitlines():
        if line.startswith("TOOL["):
            mo = _TOOL_CALL_RE.match(line)
            if mo:
                tool_name, raw_json = mo.group(1).strip(), mo.group(2)
                try:
                    obj = json.loads(raw_json)
                except (ValueError, TypeError):
                    obj = None
                if isinstance(obj, dict):
                    cmd = obj.get("command")
                    if isinstance(cmd, str) and cmd.strip():
                        c = _compact(cmd, 180)
                        if c and c not in commands:
                            commands.append(c)
                    if tool_name in ("Edit", "Write", "MultiEdit") and isinstance(obj.get("file_path"), str):
                        out_lines.append(f"File: {obj['file_path']}")
                    continue
        if line.startswith("tool:"):
            mo = _TOOL_JSON_RE.match(line)
            if mo:
                try:
                    obj = json.loads(mo.group(1))
                except (ValueError, TypeError):
                    obj = None
                if isinstance(obj, dict):
                    if obj.get("is_error") is True:
                        saw_tool_error = True
                    content = obj.get("content")
                    if isinstance(content, str) and content.strip():
                        out_lines.append(content)
                    continue
        out_lines.append(line)

    expanded = _bound_text("\n".join(out_lines))
    for mo in _CMD_LINE_RE.finditer(expanded):
        cmd = _compact(mo.group(1), 180)
        if cmd and cmd not in commands:
            commands.append(cmd)
    return expanded, commands, saw_tool_error


def _extract_diff_pairs(blocks: list[str], expanded: str) -> list[tuple[list[str], list[str], list[str]]]:
    """Return ``(files, removed_lines, added_lines)`` tuples from unified diff hunks."""
    candidates: list[str] = []
    for blk in blocks:
        if _UNIFIED_HEADER_RE.search(blk) or (_DIFF_REM_RE.search(blk) and _DIFF_ADD_RE.search(blk)):
            candidates.append(blk)

    if not candidates and _UNIFIED_HEADER_RE.search(expanded):
        candidates.append(expanded)

    hunks: list[tuple[list[str], list[str], list[str]]] = []
    for blk in candidates:
        files: list[str] = []
        removed: list[str] = []
        added: list[str] = []
        for line in blk.splitlines():
            if line.startswith(("--- ", "+++ ")):
                hm = _UNIFIED_HEADER_RE.match(line)
                if hm:
                    nf = _norm_file(hm.group(1))
                    if nf not in files:
                        files.append(nf)
                continue
            if line.startswith(("@@", "diff ", "index ")):
                continue
            if line.startswith("-") and line[1:].strip():
                removed.append(line[1:].strip())
            elif line.startswith("+") and line[1:].strip():
                added.append(line[1:].strip())
        if removed or added:
            hunks.append((files, removed[:4], added[:4]))
    return hunks


def _pick_bug_call(snippet: str) -> str:
    """Return the most distinctive call expression inside ``snippet`` (e.g. ``datetime.now()``)."""
    m = _DOTTED_CALL_RE.search(snippet or "")
    if m:
        return m.group(0).strip()
    m = re.search(r"\b([A-Za-z_]\w+)\s*\([^)\n]{0,40}\)", snippet or "")
    if m and m.group(1) not in ("if", "for", "while", "return", "print", "len"):
        return m.group(0).strip()
    return _compact(snippet, 80)


def extract_code_entities(text: str) -> list[str]:
    """Extract deterministic sorted code entities (files, symbols, error types)."""
    found: set[str] = set()
    for mo in _FILE_RE.finditer(text or ""):
        nf = _norm_file(mo.group(1))
        if nf:
            found.add(os.path.basename(nf))
    for mo in _DEF_CLASS_RE.finditer(text or ""):
        tok = mo.group(1)
        if not _is_secret_token(tok):
            found.add(tok)
    for mo in _BACKTICK_RE.finditer(text or ""):
        tok = mo.group(1).strip()
        if tok and len(tok) <= 48 and " " not in tok and not _is_secret_token(tok):
            found.add(tok)
    for mo in _GENERIC_ERROR_RE.finditer(text or ""):
        if mo.group(1) and not _is_secret_token(mo.group(1)):
            found.add(mo.group(1))
    return sorted(found, key=lambda s: (s.lower(), s))[:MAX_ENTITIES]


def _lang_tags(files: list[str], error_type: str) -> list[str]:
    tags = ["code-episodic"]
    if any(f.endswith(".py") for f in files):
        tags.append("python")
    elif any(f.endswith((".ts", ".tsx", ".js", ".jsx")) for f in files):
        tags.append("javascript")
    elif any(f.endswith(".rs") for f in files):
        tags.append("rust")
    elif any(f.endswith(".go") for f in files):
        tags.append("go")
    if error_type:
        et = re.sub(r"[^a-z0-9]+", "-", error_type.lower()).strip("-")
        if et and et not in tags:
            tags.append(et[:24])
    return tags[:MAX_TAGS]


def _make_item(
    *,
    error_type: str,
    error_msg: str,
    files: list[str],
    symbols: list[str],
    command: str,
    removed: list[str],
    added: list[str],
    verified: bool,
    summary_hint: str = "",
    prevention_hint: str = "",
) -> dict:
    primary_file = os.path.basename(files[0]) if files else ""
    bug_tok = _pick_bug_call(removed[0]) if removed else ""
    fix_tok = _compact(added[0], 100) if added else ""

    if error_type and primary_file and bug_tok:
        title = _compact(f"{error_type} in {primary_file}: {bug_tok}", MAX_TITLE_CHARS)
    elif error_type and primary_file:
        title = _compact(f"{error_type} in {primary_file}", MAX_TITLE_CHARS)
    elif error_type:
        title = _compact(f"{error_type}: {error_msg or bug_tok}", MAX_TITLE_CHARS)
    elif primary_file and summary_hint:
        title = _compact(f"{primary_file}: {summary_hint}", MAX_TITLE_CHARS)
    else:
        title = _compact(summary_hint or bug_tok or "Coding failure", MAX_TITLE_CHARS)

    desc_parts: list[str] = []
    if error_type:
        desc_parts.append(f"Error: {error_type}" + (f": {_compact(error_msg, 120)}" if error_msg else ""))
    if files:
        desc_parts.append("File: " + ", ".join(files[:3]))
    if command:
        desc_parts.append(f"Cmd: `{_compact(command, 90)}`")
    if removed:
        desc_parts.append(f"Buggy: `{_compact(removed[0], 90)}`")
    elif summary_hint:
        desc_parts.append(_compact(summary_hint, 160))
    if added:
        desc_parts.append(f"Fix: + `{fix_tok}`")
    if verified:
        desc_parts.append("[verified]")
    description = _compact(" | ".join(desc_parts), MAX_DESC_CHARS)

    if prevention_hint:
        prevention = _compact(prevention_hint, MAX_PREV_CHARS)
    elif bug_tok and fix_tok:
        prevention = _compact(f"Avoid `{bug_tok}`; instead use {fix_tok}.", MAX_PREV_CHARS)
    elif bug_tok:
        prevention = _compact(f"Avoid repeating `{bug_tok}` before verifying.", MAX_PREV_CHARS)
    elif error_type and primary_file:
        prevention = _compact(
            f"Prevent {error_type} in {primary_file}"
            + (f" ({_compact(error_msg, 90)})" if error_msg else "") + ".",
            MAX_PREV_CHARS,
        )
    else:
        prevention = _compact("Avoid repeating this failure; verify with tests.", MAX_PREV_CHARS)

    entities: list[str] = []
    for raw in [*(os.path.basename(f) for f in files), *symbols, *([error_type] if error_type else [])]:
        tok = (raw or "").strip()
        if tok and not _is_secret_token(tok) and tok not in entities:
            entities.append(tok)
    entities = entities[:MAX_ENTITIES]

    confidence = 0.9 if verified else (0.75 if (added or prevention_hint) else 0.65)
    fix_diff = "\n".join([*(f"- {ln}" for ln in removed[:3]), *(f"+ {ln}" for ln in added[:3])])

    return {
        "ntype": "mistake",
        "title": title,
        "description": description,
        "prevention": prevention,
        "entities": entities,
        "tags": _lang_tags(files, error_type),
        "confidence": confidence,
        "error_type": error_type,
        "command": command,
        "files": list(dict.fromkeys(files))[:5],
        "symbols": list(dict.fromkeys(s for s in symbols if not _is_secret_token(s)))[:8],
        "fix_diff": fix_diff,
        "verified": bool(verified),
    }


def _match_hunk(files: list[str], hunks: list[tuple[list[str], list[str], list[str]]]):
    basenames = {os.path.basename(f).lower() for f in files}
    for hf, removed, added in hunks:
        hb = {os.path.basename(f).lower() for f in hf}
        if basenames and hb and (basenames & hb):
            return hf, removed, added
    if len(hunks) == 1:
        return hunks[0]
    return [], [], []


def _extract_concise_items(
    prose: str,
    commands: list[str],
    verified: bool,
    seen_files: set[str],
) -> list[dict]:
    items: list[dict] = []
    for raw_sent in _SENTENCE_SPLIT_RE.split(prose):
        sent = raw_sent.strip()
        if not sent or sent.startswith(("File \"", "Traceback ")):
            continue
        for pfx in _NOISE_PREFIXES:
            if sent.startswith(pfx):
                sent = sent[len(pfx):].strip()
        if len(sent) < 20 or not _BUG_CUE_RE.search(sent):
            continue
        files = [_norm_file(mo.group(1)) for mo in _FILE_RE.finditer(sent)]
        if not files:
            continue
        if all(os.path.basename(f).lower() in seen_files for f in files):
            continue
        rep = _REPLACED_RE.search(sent)
        av = _AVOID_USE_RE.search(sent)
        err_mo = _GENERIC_ERROR_RE.search(sent)
        has_code_token = any(
            not _is_filename(bt.group(1)) for bt in _BACKTICK_RE.finditer(sent)
        ) or bool(re.search(r"\b(?:float|decimal|f-string|sql|injection|naive|utc|rounding|timezone)\b", sent, re.I))
        if not (rep or av or err_mo or has_code_token):
            continue

        error_type = err_mo.group(1) if (err_mo and err_mo.group(1)) else ""
        error_msg = err_mo.group(2).strip() if (err_mo and err_mo.group(2)) else ""
        removed: list[str] = []
        added: list[str] = []
        prevention_hint = ""
        if rep:
            old_tok, new_tok = rep.group(1).strip(), rep.group(2).strip()
            removed = [old_tok]
            added = [new_tok]
            prevention_hint = f"Avoid `{old_tok}`; instead use {new_tok}."
        elif av:
            bad_tok = av.group(1).strip()
            good_tok = (av.group(2) or "").strip()
            removed = [bad_tok]
            if good_tok:
                added = [good_tok]
                prevention_hint = f"Avoid `{bad_tok}`; instead use {good_tok}."
            else:
                prevention_hint = f"Avoid `{bad_tok}`."
        else:
            bt_tokens = [
                bt.group(1).strip() for bt in _BACKTICK_RE.finditer(sent)
                if not _is_filename(bt.group(1)) and not _is_secret_token(bt.group(1))
            ]
            if bt_tokens:
                removed = [bt_tokens[0]]
                prevention_hint = f"Avoid `{bt_tokens[0]}` in {os.path.basename(files[0])}: {_compact(sent, 120)}"

        symbols = [
            bt.group(1).strip() for bt in _BACKTICK_RE.finditer(sent)
            if not _is_filename(bt.group(1))
            and " " not in bt.group(1).strip()
            and not _is_secret_token(bt.group(1))
        ]
        summary = _compact(sent, 160)
        item = _make_item(
            error_type=error_type,
            error_msg=error_msg,
            files=list(dict.fromkeys(files)),
            symbols=symbols,
            command=commands[0] if commands else "",
            removed=removed,
            added=added,
            verified=verified,
            summary_hint=summary,
            prevention_hint=prevention_hint,
        )
        items.append(item)
        for f in files:
            seen_files.add(os.path.basename(f).lower())
        if len(items) >= MAX_ITEMS:
            break
    return items


def extract_code_signatures(transcript: str) -> list[dict]:
    """Deterministically extract structured coding ``mistake`` signatures (0 LLM calls)."""
    if not transcript or not transcript.strip():
        return []
    expanded, commands, saw_tool_error = _normalize_transcript(transcript)
    verified = bool(_VERIFY_RE.search(expanded))
    blocks, prose = _scan_fenced_blocks(expanded)
    hunks = _extract_diff_pairs(blocks, expanded)
    items: list[dict] = []
    seen_keys: set[tuple[str, str, str]] = set()
    seen_files: set[str] = set()

    # 1. Python tracebacks (linear bounded scanner, highest signal)
    for tb_text, error_type, error_msg in _iter_tracebacks(expanded):
        frames = _TB_FRAME_RE.findall(tb_text)
        files: list[str] = []
        symbols: list[str] = []
        for fpath, _lineno, func in reversed(frames):
            nf = _norm_file(fpath)
            if nf and nf not in files:
                files.append(nf)
            if func and func != "<module>" and func not in symbols:
                symbols.append(func)
        hunk_files, removed, added = _match_hunk(files, hunks)
        for hf in hunk_files:
            if hf not in files:
                files.insert(0, hf)
        if not removed:
            tb_lines = [ln.strip() for ln in tb_text.splitlines() if ln.strip()]
            for i in range(len(tb_lines) - 2, -1, -1):
                if tb_lines[i].startswith("File ") and i + 1 < len(tb_lines) - 1:
                    removed = [tb_lines[i + 1]]
                    break
        primary_base = os.path.basename(files[0]).lower() if files else ""
        key = (error_type.lower(), primary_base, _compact(error_msg, 60).lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if primary_base:
            seen_files.add(primary_base)
        items.append(_make_item(
            error_type=error_type,
            error_msg=error_msg,
            files=files,
            symbols=symbols,
            command=commands[0] if commands else "",
            removed=removed,
            added=added,
            verified=verified,
        ))
        if len(items) >= MAX_ITEMS:
            return items

    # 2. Standalone non-Python / CLI errors with diffs or tool errors (scoped file window)
    if not items and (hunks or saw_tool_error):
        for mo in _GENERIC_ERROR_RE.finditer(expanded):
            if mo.group(1):
                error_type = mo.group(1).strip()
                error_msg = (mo.group(2) or "").strip()
            elif mo.group("rust"):
                error_type = "RustPanic"
                error_msg = mo.group("rust").strip()
            elif mo.group("fail"):
                error_type = "TestFailure"
                error_msg = mo.group("fail").strip()
            else:
                continue
            win_start = max(0, mo.start() - 240)
            win_end = min(len(expanded), mo.end() + 240)
            local_files = [_norm_file(fm.group(1)) for fm in _FILE_RE.finditer(expanded[win_start:win_end])]
            hunk_files, removed, added = _match_hunk(local_files, hunks)
            merged_files = list(dict.fromkeys([*hunk_files, *local_files]))
            primary_base = os.path.basename(merged_files[0]).lower() if merged_files else ""
            key = (error_type.lower(), primary_base, _compact(error_msg, 60).lower())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            if primary_base:
                seen_files.add(primary_base)
            items.append(_make_item(
                error_type=error_type,
                error_msg=error_msg,
                files=merged_files,
                symbols=extract_code_entities(error_msg),
                command=commands[0] if commands else "",
                removed=removed,
                added=added,
                verified=verified,
            ))
            if len(items) >= MAX_ITEMS:
                return items

    # 3. Concise bug-and-fix prose statements (e.g. float rounding, SQL f-string)
    if len(items) < MAX_ITEMS:
        for item in _extract_concise_items(prose, commands, verified, seen_files):
            primary_base = os.path.basename(item["files"][0]).lower() if item["files"] else ""
            key = (item["error_type"].lower(), primary_base, item["title"].lower())
            if key not in seen_keys:
                seen_keys.add(key)
                items.append(item)
                if len(items) >= MAX_ITEMS:
                    break

    return items
