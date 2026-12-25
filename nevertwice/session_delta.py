"""Session-scoped delta injection, compact coding pack, and coverage abstention gate.

Pure standard library (``json``, ``os``, ``re``, ``threading``, ``time``, ``pathlib``):
zero model calls, zero network, zero manual training. Shares the existing
``.prompt_recall/<sid>.json`` schema (``{"injected": [...], "count": int}``) when
persistence is enabled.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

__all__ = [
    "extract_query_anchors",
    "extract_hit_anchors",
    "filter_by_coverage",
    "format_compact_coding_pack",
    "build_static_prefix",
    "hash_static_prefix",
    "split_coding_injection",
    "SessionDeltaLedger",
]

_KNOWN_EXTS = (
    "py", "ts", "tsx", "js", "jsx", "rs", "go", "cpp", "cc", "c", "h", "hpp",
    "java", "kt", "rb", "php", "sql", "toml", "yaml", "yml", "json", "jsonl",
    "sh", "bat", "ps1", "ini", "cfg", "env", "md", "html", "css", "xml", "csv",
    "lock", "sqlite", "db", "log", "txt",
)
_EXT_SET = frozenset(_KNOWN_EXTS)
_EXT_ALT = "|".join(_KNOWN_EXTS)
_GENERIC_BASENAMES = frozenset({
    "__init__.py", "index.ts", "index.js", "index.tsx", "index.jsx",
    "main.py", "main.go", "main.rs", "lib.rs", "mod.rs",
    "utils.py", "helpers.py", "app.py", "config.py", "settings.py",
})

_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_FILE_RE = re.compile(
    rf"(?<![\w./\\-])((?:[A-Za-z_][\w.-]*[\\/])*[\w.-]+\.(?:{_EXT_ALT}))\b",
    re.IGNORECASE,
)
_BACKTICK_RE = re.compile(r"`([^`\r\n]{2,80})`")
_ERROR_RE = re.compile(r"\b([A-Z][A-Za-z0-9]*(?:Error|Exception|Warning|Fault|Failure))\b")
_DOTTED_RE = re.compile(r"\b([A-Za-z_]\w*\.[A-Za-z_]\w+(?:\.[A-Za-z_]\w+)*)\b")
_SNAKE_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+)\b")
_CAMEL_RE = re.compile(r"\b([a-z][a-z0-9]*[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*)\b")
_TERM_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]{3,}")
_WS_RE = re.compile(r"\s+")
_TYPED_STEM_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[^-]+-(?:mistake|pattern|decision)-")

_STOPWORDS = frozenset({
    "the", "and", "for", "are", "but", "not", "you", "all", "can", "had", "her",
    "was", "one", "our", "out", "day", "get", "has", "him", "his", "how", "man",
    "new", "now", "old", "see", "two", "way", "who", "did", "its", "let", "put",
    "say", "she", "too", "use", "fix", "bug", "add", "update", "change", "check",
    "write", "make", "implement", "create", "edit", "test", "tests", "run",
    "file", "files", "code", "function", "method", "class", "module", "error",
    "issue", "task", "please", "help", "using", "into", "from", "with", "that",
    "this", "have", "should", "when", "where", "what", "need", "want", "existing",
    "current", "repo", "repository", "project", "also", "then", "than", "here",
    "there", "only", "just", "over", "after", "before", "about", "been", "does",
    "helper", "logic", "handling", "handle", "never", "avoid", "instead",
    "mistake", "pattern", "decision", "note", "notes", "memory", "session",
    # Russian stopwords
    "что", "как", "для", "или", "при", "это", "все", "его", "еще", "уже",
    "без", "над", "под", "про", "так", "там", "тут", "где", "она", "они",
    "наш", "ваш", "мой", "быть", "если", "нет", "надо", "нужно",
})

_COMMON_SYMBOLS = frozenset({
    "self", "cls", "this", "super", "none", "true", "false", "null", "undefined",
    "dict", "list", "set", "tuple", "str", "int", "float", "bool", "bytes",
    "object", "type", "len", "key", "val", "value", "item", "items", "data",
    "args", "kwargs", "err", "error", "msg", "res", "resp", "req", "ctx", "cfg",
    "app", "out", "src", "dst", "tmp", "foo", "bar", "baz", "main", "init",
    "get", "set", "pop", "add", "put", "run", "call", "read", "write", "open",
    "close", "path", "name", "text", "line", "lines", "file", "files", "json",
    "mistake", "pattern", "decision", "result", "results", "info", "config",
})


def _norm_file(raw: str) -> str:
    s = raw.strip().replace("\\", "/").lower()
    if s.startswith("./"):
        s = s[2:]
    return s


def _is_file_token(tok: str) -> bool:
    s = tok.strip().lower()
    if "." not in s or " " in s or "(" in s:
        return False
    return s.rsplit(".", 1)[-1] in _EXT_SET


def _is_distinctive_sym(tok: str) -> bool:
    low = (tok or "").strip().lower()
    if not low or len(low) < 2:
        return False
    return low not in _STOPWORDS and low not in _COMMON_SYMBOLS


def _extract_anchors(text: str) -> dict[str, set[str]]:
    cleaned = _URL_RE.sub(" ", text or "")
    files: set[str] = set()
    full_files: set[str] = set()
    file_stems: set[str] = set()
    symbols: set[str] = set()
    terms: set[str] = set()

    for mo in _FILE_RE.finditer(cleaned):
        nf = _norm_file(mo.group(1))
        base = os.path.basename(nf)
        files.add(base)
        if "/" in nf:
            full_files.add(nf)
            files.add(nf)
        stem = base.rsplit(".", 1)[0]
        if len(stem) >= 3 and _is_distinctive_sym(stem):
            file_stems.add(stem)

    for mo in _BACKTICK_RE.finditer(cleaned):
        tok = mo.group(1).strip()
        if not tok or _is_file_token(tok):
            continue
        if re.search(r"[A-Za-z_]", tok):
            norm = tok.lower()
            base_sym = norm.split("(", 1)[0].strip() if "(" in norm else norm
            if _is_distinctive_sym(base_sym):
                symbols.add(norm)
                symbols.add(base_sym)

    for mo in _ERROR_RE.finditer(cleaned):
        low = mo.group(1).lower()
        if _is_distinctive_sym(low):
            symbols.add(low)

    for mo in _DOTTED_RE.finditer(cleaned):
        tok = mo.group(1)
        if _is_file_token(tok):
            continue
        low = tok.lower()
        symbols.add(low)
        parts = low.split(".")
        if len(parts[-1]) >= 4 and _is_distinctive_sym(parts[-1]):
            symbols.add(parts[-1])
        if len(parts[0]) >= 3 and _is_distinctive_sym(parts[0]):
            symbols.add(parts[0])

    for mo in _SNAKE_RE.finditer(cleaned):
        low = mo.group(1).lower()
        if _is_distinctive_sym(low):
            symbols.add(low)

    for mo in _CAMEL_RE.finditer(cleaned):
        low = mo.group(1).lower()
        if _is_distinctive_sym(low):
            symbols.add(low)

    for mo in _TERM_RE.finditer(cleaned):
        w = mo.group(0).lower()
        if w not in _STOPWORDS:
            terms.add(w)

    return {
        "files": files,
        "full_files": full_files,
        "file_stems": file_stems,
        "symbols": symbols,
        "terms": terms,
    }


def extract_query_anchors(query: str) -> dict[str, set[str]]:
    """Extract normalized ``files``, ``full_files``, ``file_stems``, ``symbols``, and ``terms``."""
    return _extract_anchors(query)


def extract_hit_anchors(hit: dict, extra_text: str = "") -> dict[str, set[str]]:
    """Extract normalized anchors from a retrieval hit dict plus optional extra text."""
    parts = [
        str(hit.get("title") or ""),
        str(hit.get("description") or hit.get("desc") or ""),
        str(hit.get("prevention") or ""),
        str(extra_text or ""),
    ]
    entities = hit.get("entities")
    if isinstance(entities, (list, tuple)):
        parts.append(" ".join(str(e) for e in entities if e))
    stem = str(hit.get("stem") or "")
    if stem and not stem.startswith("episode-"):
        slug = _TYPED_STEM_PREFIX_RE.sub("", stem)
        if slug:
            parts.append(slug.replace("-", " "))
    out = _extract_anchors("\n".join(parts))
    out["symbols"].update(out["file_stems"])
    out["terms"].update(out["file_stems"])
    return out


def _normalize_mode(mode: bool | str) -> str:
    if mode is False:
        return "off"
    if mode is True:
        return "strict"
    raw = str(mode or "").strip().lower()
    if raw in ("0", "off", "false", "no", "none"):
        return "off"
    if raw in ("1", "strict", "true", "yes"):
        return "strict"
    return "entities"


def _files_match(q: dict[str, set[str]], ha: dict[str, set[str]]) -> bool:
    q_full, ha_full = q["full_files"], ha["full_files"]
    if q_full and ha_full:
        if q_full & ha_full:
            return True
        q_non_gen = {os.path.basename(p) for p in q_full if os.path.basename(p) not in _GENERIC_BASENAMES}
        ha_non_gen = {os.path.basename(p) for p in ha_full if os.path.basename(p) not in _GENERIC_BASENAMES}
        return bool(q_non_gen & ha_non_gen)
    overlap = q["files"] & ha["files"]
    if not overlap:
        return False
    # If query gave a directory-qualified generic filename (e.g. src/billing/__init__.py)
    # and hit only gave bare __init__.py with no matching dir, refuse the ambiguous match.
    if q_full and not ha_full and overlap <= _GENERIC_BASENAMES:
        return False
    return True


def _hit_raw_text(hit: dict, extra_text: str = "") -> str:
    parts = [
        str(hit.get("title") or ""),
        str(hit.get("description") or hit.get("desc") or ""),
        str(hit.get("prevention") or ""),
        str(extra_text or ""),
    ]
    entities = hit.get("entities")
    if isinstance(entities, (list, tuple)):
        parts.append(" ".join(str(e) for e in entities if e))
    stem = str(hit.get("stem") or "")
    if stem and not stem.startswith("episode-"):
        slug = _TYPED_STEM_PREFIX_RE.sub("", stem)
        if slug:
            parts.append(slug.replace("-", " "))
    return re.sub(r"[-_\s]+", " ", "\n".join(parts).lower()).strip()


def _snake_phrase_hits(syms: set[str], norm_text: str) -> int:
    if not syms or not norm_text:
        return 0
    hits = 0
    for sym in syms:
        if "_" not in sym:
            continue
        parts = [p for p in sym.split("_") if p]
        if len(parts) < 2 or not all(len(p) >= 2 for p in parts):
            continue
        if not any(len(p) >= 3 and _is_distinctive_sym(p) for p in parts):
            continue
        phrase = " ".join(parts)
        if re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", norm_text):
            hits += 1
    return hits


def filter_by_coverage(
    query: str,
    hits: list[dict],
    *,
    mode: bool | str = "strict",
    min_overlap: int = 1,
    text_lookup=None,
) -> tuple[list[dict], int]:
    """Filter hits that fail to cover query files, symbols, or (in strict mode) terms."""
    if not hits:
        return [], 0
    norm_mode = _normalize_mode(mode)
    if norm_mode == "off":
        return list(hits), 0

    q = extract_query_anchors(query)
    has_file_anchor = bool(q["files"])
    has_sym_anchor = bool(q["symbols"])

    if norm_mode == "entities" and not (has_file_anchor or has_sym_anchor):
        return list(hits), 0
    if not (has_file_anchor or has_sym_anchor or q["terms"]):
        return list(hits), 0

    kept: list[dict] = []
    dropped = 0
    for hit in hits:
        extra = ""
        if text_lookup is not None:
            try:
                extra = str(text_lookup(hit) or "")
            except Exception:
                extra = ""
        ha = extract_hit_anchors(hit, extra_text=extra)

        matched = False
        if has_file_anchor:
            non_file_syms = {s for s in q["symbols"] if s not in q["file_stems"]}
            if _files_match(q, ha):
                matched = True
            elif not ha["files"] and (q["file_stems"] & ha["symbols"]):
                matched = True
            elif non_file_syms and (non_file_syms & ha["symbols"]):
                matched = True
            elif not ha["files"] and non_file_syms and _snake_phrase_hits(non_file_syms, _hit_raw_text(hit, extra_text=extra)) >= 1:
                matched = True
        elif has_sym_anchor:
            sym_hits = q["symbols"] & (ha["symbols"] | ha["file_stems"])
            if len(sym_hits) >= min_overlap:
                matched = True
            else:
                matched = len(sym_hits) + _snake_phrase_hits(q["symbols"] - sym_hits, _hit_raw_text(hit, extra_text=extra)) >= min_overlap
        else:
            matched = len(q["terms"] & ha["terms"]) >= min_overlap

        if matched:
            kept.append(hit)
        else:
            dropped += 1
    return kept, dropped


def _trim_word(text: str, limit: int) -> str:
    s = _WS_RE.sub(" ", (text or "").strip())
    if limit <= 0:
        return ""
    if len(s) <= limit:
        return s
    if limit <= 3:
        return s[:limit]
    cut = s[: limit - 1].rsplit(" ", 1)[0]
    if len(cut) < limit // 2:
        cut = s[: limit - 1]
    return cut.rstrip(" ,;:-") + "…"


def format_compact_coding_pack(
    hits: list[dict],
    *,
    max_chars: int = 1200,
    is_prefix: bool = True,
) -> tuple[str, list[dict]]:
    """Render hits into a compact prefix/delta block strictly within ``max_chars``.

    Returns ``(rendered_text, admitted_hits)`` so callers only mark admitted
    stems as delivered and never lose omitted hits under tight budgets.
    """
    if not hits or max_chars <= 0:
        return "", []
    header = "[Memory]" if is_prefix else "[Memory delta]"
    if len(header) + 10 > max_chars:
        return "", []

    lines = [header]
    used = len(header)
    admitted: list[dict] = []

    for hit in hits:
        ntype = str(hit.get("ntype") or "note").strip().upper()
        title = _trim_word(str(hit.get("title") or "").strip(), 80)
        desc = _trim_word(str(hit.get("description") or hit.get("desc") or "").strip(), 140)
        prev = _trim_word(str(hit.get("prevention") or "").strip(), 110)

        head = f"- [{ntype}] {title}" if title else f"- [{ntype}]"
        body = head
        if desc:
            body += f": {desc}"
        if prev:
            body += f" | Avoid/Fix: {prev}"

        remaining = max_chars - used - 1
        if remaining <= 0:
            break
        if len(body) > remaining:
            if not admitted:
                fitted = _trim_word(body, remaining)
                if not fitted or len(fitted) < len(f"- [{ntype}]") + 2:
                    break
                lines.append(fitted)
                used += 1 + len(fitted)
                admitted.append(hit)
            break

        lines.append(body)
        used += 1 + len(body)
        admitted.append(hit)

    if not admitted:
        return "", []
    return "\n".join(lines), admitted


def _cap_lines(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    out: list[str] = []
    used = 0
    for ln in lines:
        add = len(ln) + (1 if out else 0)
        if used + add > max_chars:
            if not out:
                return ln[:max_chars]
            break
        out.append(ln)
        used += add
    return "\n".join(out)


def _normalize_static_block(text: str) -> str:
    if not text:
        return ""
    norm = str(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in norm.split("\n")]
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def hash_static_prefix(text: str) -> str:
    """Return SHA-256 hex digest of a static prefix (empty string if empty)."""
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_static_prefix(
    ast_map: str = "",
    repo_rules: str = "",
    *,
    max_chars: int = 800,
) -> str:
    """Build a deterministic, byte-identical static prefix for KV prefix caching (TRIZ X2).

    Contains only stable repo rules and the AST neighborhood map (no timestamps,
    turn numbers, session IDs, or ephemeral retrieval hits). Strictly capped at
    ``max_chars``.
    """
    if max_chars <= 0:
        return ""
    norm_rules = _normalize_static_block(repo_rules)
    norm_ast = _normalize_static_block(ast_map)
    if not norm_rules and not norm_ast:
        return ""
    sections = ["[Static context]"]
    if norm_rules:
        sections.append("Rules:\n" + norm_rules)
    if norm_ast:
        sections.append(norm_ast)
    return _cap_lines("\n".join(sections), max_chars)


def split_coding_injection(
    hits: list[dict],
    *,
    ledger: SessionDeltaLedger | None = None,
    ast_map: str = "",
    repo_rules: str = "",
    static_max_chars: int = 700,
    delta_max_chars: int = 500,
    total_max_chars: int | None = None,
) -> dict:
    """Split coding injection into a cache-stable static prefix + compact dynamic delta.

    - ``static_prefix`` is byte-identical across turns whenever ``ast_map`` and
      ``repo_rules`` are unchanged (TRIZ X2 KV prefix caching).
    - ``static_to_send`` is non-empty only on first emission or when the static
      prefix hash changes relative to ``ledger``.
    - ``dynamic_delta`` carries only unseen ``code-episodic`` bugs/fixes/delta
      entries, strictly capped, and marks only admitted stems delivered.
    """
    eff_static_cap = max(0, int(static_max_chars))
    eff_delta_cap = max(0, int(delta_max_chars))
    if total_max_chars is not None:
        total_cap = max(0, int(total_max_chars))
        eff_static_cap = min(eff_static_cap, total_cap)
    else:
        total_cap = None

    static_prefix = build_static_prefix(ast_map, repo_rules, max_chars=eff_static_cap)
    static_hash = hash_static_prefix(static_prefix)

    if ledger is None:
        static_changed = bool(static_prefix)
    else:
        static_changed = ledger.record_static_prefix(static_hash) if static_hash else False

    if total_cap is not None:
        sep_cost = 2 if static_prefix else 0
        rem = max(0, total_cap - len(static_prefix) - sep_cost)
        eff_delta_cap = min(eff_delta_cap, rem)

    if ledger is not None:
        unseen, skipped_seen = ledger.filter_unseen(hits or [])
    else:
        unseen, skipped_seen = list(hits or []), 0

    delta_text, admitted = format_compact_coding_pack(
        unseen, max_chars=eff_delta_cap, is_prefix=False,
    )
    delivered_stems: list[str] = []
    if delta_text and admitted:
        delivered_stems = [str(h["stem"]) for h in admitted if h.get("stem")]
        if ledger is not None and delivered_stems:
            ledger.mark_delivered(delivered_stems, bump_turn=True)

    if static_prefix and delta_text:
        combined = f"{static_prefix}\n\n{delta_text}"
    else:
        combined = static_prefix or delta_text
    if total_cap is not None and len(combined) > total_cap:
        combined = _cap_lines(combined, total_cap)

    return {
        "static_prefix": static_prefix,
        "static_prefix_hash": static_hash,
        "static_changed": static_changed,
        "static_to_send": static_prefix if static_changed else "",
        "dynamic_delta": delta_text,
        "combined": combined,
        "delivered_stems": delivered_stems,
        "admitted_hits": admitted,
        "skipped_seen": skipped_seen,
        "chars": len(combined),
    }


class SessionDeltaLedger:
    """Tracks delivered memory stems per session (optionally persisted atomically)."""

    def __init__(self, session_id: str, *, state_path: Path | None = None) -> None:
        self.session_id = str(session_id or "default")
        self.state_path = Path(state_path) if state_path is not None else None
        self.delivered_stems: set[str] = set()
        self.turns: int = 0
        self.skipped_duplicates: int = 0
        self.abstained_turns: int = 0
        self.prefix_emitted: bool = False
        self.static_prefix_hash: str = ""
        if self.state_path is not None:
            self._load()

    def _load(self) -> None:
        try:
            raw = self.state_path.read_text(encoding="utf-8", errors="replace")
            data = json.loads(raw)
            if isinstance(data, dict):
                injected = data.get("injected") or []
                if isinstance(injected, list):
                    self.delivered_stems = {str(s) for s in injected if s}
                try:
                    self.turns = max(0, int(data.get("count", 0) or 0))
                except (TypeError, ValueError):
                    self.turns = 0
                sph = data.get("static_prefix_hash")
                if isinstance(sph, str):
                    self.static_prefix_hash = sph
                self.prefix_emitted = bool(self.delivered_stems)
        except (OSError, ValueError, TypeError):
            pass

    def _save(self) -> None:
        if self.state_path is None:
            return
        tmp = self.state_path.with_name(
            f"{self.state_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            payload: dict = {"injected": sorted(self.delivered_stems), "count": self.turns}
            if self.static_prefix_hash:
                payload["static_prefix_hash"] = self.static_prefix_hash
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8", newline="\n")
            for attempt in range(4):
                try:
                    os.replace(tmp, self.state_path)
                    return
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.02 * (attempt + 1))
        except OSError:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def record_static_prefix(self, prefix_hash: str) -> bool:
        """Record ``prefix_hash`` and return True iff it changed since last emission."""
        h = str(prefix_hash or "")
        if h == self.static_prefix_hash:
            return False
        self.static_prefix_hash = h
        self._save()
        return True

    def filter_unseen(self, hits: list[dict]) -> tuple[list[dict], int]:
        unseen: list[dict] = []
        skipped = 0
        for h in hits or ():
            stem = str(h.get("stem") or "")
            if stem and stem in self.delivered_stems:
                skipped += 1
            else:
                unseen.append(h)
        self.skipped_duplicates += skipped
        return unseen, skipped

    def mark_delivered(self, stems, *, bump_turn: bool = True) -> None:
        new = {str(s) for s in (stems or ()) if s}
        if not new:
            return
        self.delivered_stems.update(new)
        self.prefix_emitted = True
        if bump_turn:
            self.turns += 1
        self._save()

    def reset(self) -> None:
        self.delivered_stems.clear()
        self.turns = 0
        self.skipped_duplicates = 0
        self.abstained_turns = 0
        self.prefix_emitted = False
        self.static_prefix_hash = ""
        if self.state_path is not None:
            try:
                self.state_path.unlink(missing_ok=True)
            except OSError:
                pass

    def snapshot(self) -> dict:
        return {
            "session_id": self.session_id,
            "delivered_stems": sorted(self.delivered_stems),
            "turns": self.turns,
            "skipped_duplicates": self.skipped_duplicates,
            "abstained_turns": self.abstained_turns,
            "prefix_emitted": self.prefix_emitted,
            "static_prefix_hash": self.static_prefix_hash,
        }
