"""Pure-stdlib token/AST prefilter for Python PreToolUse guards (Milestone V1.2).

Zero external dependencies, zero ``subprocess``/``hashlib`` imports, zero LLM calls,
sub-millisecond typical latency. Degrades gracefully on partial/unparseable Python
diff snippets via ``tokenize``.
"""
from __future__ import annotations

import ast
import io
import os
import re
import textwrap
import tokenize

__all__ = [
    "split_lines",
    "is_python_context",
    "analyze_python",
    "match_survives_python_context",
]

_LINE_SPLIT_RE = re.compile(r"\r\n|\r|\n")
_PYTHON_EXTS = frozenset({".py", ".pyi", ".pyw"})
_NON_PYTHON_EXTS = frozenset({
    ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx",
    ".rs", ".go", ".c", ".cc", ".cpp", ".h", ".hpp", ".java", ".kt", ".rb", ".php",
    ".json", ".jsonl", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env",
    ".md", ".txt", ".rst", ".sql", ".html", ".css", ".xml", ".csv", ".log",
})
_SHELL_START_RE = re.compile(
    r"^\s*(?:\$\s+)?(?:[A-Za-z_]\w*=\S+\s+)*(?:git|pip3?|rm|cd|taskkill|ollama|cat|"
    r"type|head|tail|ls|sleep|curl|wget|pytest|python3?|docker|kubectl|npm|pnpm|"
    r"cargo|go|helm|terraform|chmod|chown|echo)\s+"
)
_DECL_KEYWORDS = frozenset({"def", "class", "import", "from"})
_REQUESTS_VERBS = frozenset({"get", "post", "put", "patch", "delete", "head", "request"})
_SAFE_LOADERS = frozenset({"SafeLoader", "CSafeLoader", "BaseLoader"})
_BIN_MODE_RE = re.compile(r"^[rwxat+]*b[rwxat+]*$", re.IGNORECASE)
_FSTRING_PREFIX_RE = re.compile(r"^[rRuUbB]*[fF]")
_FSTRING_MIDDLE = getattr(tokenize, "FSTRING_MIDDLE", None)
_NL_TOK = getattr(tokenize, "NL", tokenize.NEWLINE)

_DATE_ONLY_RE = re.compile(r"%(?:Y|y|m|d|b|B|a|A|j|U|W)")
_TIME_FMT_RE = re.compile(r"%[HIpMSfzZTcX]")

_AST_PAT_KINDS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("open_encoding", re.compile(r"read\|write|\bopen\\s\*\\\([^)]*\)\|\(\?:read\|write\)", re.I)),
    ("open_ctx", re.compile(r"^(?:\\b)?open\\s\*\\\($")),
    ("requests_timeout", re.compile(r"requests\\?\.")),
    ("yaml_safe_loader", re.compile(r"yaml\\?\.load\\s\*\\\(")),
    ("json_dumps_safe", re.compile(r"json\\?\.dumps\\s\*\\\(")),
    ("mutate_safe_loop", re.compile(r"remove\|pop\|insert\|discard")),
    ("datetime_date_only", re.compile(r"datetime\\?\\\.now|datetime\.now")),
)


def split_lines(text: str) -> list[str]:
    """Split on ``\\r\\n``, ``\\r``, or ``\\n`` ONLY so indices match ``tokenize``/``ast`` (F11)."""
    if not text:
        return [""]
    parts = _LINE_SPLIT_RE.split(text)
    if parts and parts[-1] == "" and len(parts) > 1:
        parts.pop()
    return parts or [""]


def is_python_context(path: str | None, tool: str | None, text: str) -> bool:
    """Return True when ``text`` should be inspected with Python ``tokenize``/``ast``."""
    if tool == "Bash":
        return False
    if path:
        ext = os.path.splitext(str(path).strip().lower())[1]
        if ext in _PYTHON_EXTS:
            return True
        if ext in _NON_PYTHON_EXTS:
            return False
    stripped = (text or "").lstrip()
    first_line = split_lines(stripped)[0] if stripped else ""
    if _SHELL_START_RE.match(first_line) and not re.search(
        r"^\s*(?:def|class|import|from|with|try|except|return|async\s+def)\b",
        text or "",
        re.MULTILINE,
    ):
        return False
    return True


def _add_span(mapping: dict[int, list[tuple[int, int]]], lineno: int, c0: int, c1: int) -> None:
    mapping.setdefault(lineno, []).append((c0, c1))


def _record_multiline_string(
    opening: dict[int, list[tuple[int, int]]],
    interior: dict[int, list[tuple[int, int]]],
    start: tuple[int, int],
    end: tuple[int, int],
) -> None:
    sl, sc = start
    el, ec = end
    if sl == el:
        _add_span(opening, sl, sc, ec)
        return
    _add_span(opening, sl, sc, 10_000_000)
    for ln in range(sl + 1, el):
        _add_span(interior, ln, 0, 10_000_000)
    if ec > 0:
        _add_span(interior, el, 0, ec)


def _node_lines(node: ast.AST) -> range:
    start = getattr(node, "lineno", 0) or 0
    end = getattr(node, "end_lineno", start) or start
    if start <= 0:
        return range(0)
    return range(start, end + 1)


def _call_span(node: ast.Call) -> tuple[int, int, int]:
    c0 = getattr(node, "col_offset", 0) or 0
    end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
    if end_ln > node.lineno:
        # Multi-line call: the call head starts on `node.lineno` and spans to end of line.
        return (node.lineno, c0, 10_000_000)
    c1 = getattr(node, "end_col_offset", None)
    if c1 is None:
        c1 = c0 + 1
    return (node.lineno, c0, c1)


def _open_head_span(node: ast.Call) -> tuple[int, int, int]:
    """Return span covering just the ``open(`` call head so inner nested calls stay flagged."""
    c0 = getattr(node, "col_offset", 0) or 0
    func_end = getattr(node.func, "end_col_offset", None)
    c1 = func_end if func_end is not None else (c0 + 1)
    return (node.lineno, c0, max(c0 + 1, c1))


def _call_attr_name(node: ast.Call) -> tuple[str | None, str | None]:
    fn = node.func
    if isinstance(fn, ast.Name):
        return None, fn.id
    if isinstance(fn, ast.Attribute):
        base = fn.value.id if isinstance(fn.value, ast.Name) else None
        return base, fn.attr
    return None, None


def _has_non_none_kw(node: ast.Call, name: str) -> ast.keyword | None:
    for kw in node.keywords:
        if kw.arg == name:
            if isinstance(kw.value, ast.Constant) and kw.value.value is None:
                return None
            return kw
    return None


def _is_safe_loader_expr(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Name):
        return expr.id in _SAFE_LOADERS
    if isinstance(expr, ast.Attribute):
        return expr.attr in _SAFE_LOADERS
    return False


def _is_false_const(expr: ast.AST) -> bool:
    return isinstance(expr, ast.Constant) and expr.value is False


def _is_binary_open_call(node: ast.Call) -> bool:
    mode_arg: ast.AST | None = node.args[1] if len(node.args) >= 2 else None
    if mode_arg is None:
        kw = _has_non_none_kw(node, "mode")
        mode_arg = kw.value if kw is not None else None
    return (
        isinstance(mode_arg, ast.Constant)
        and isinstance(mode_arg.value, str)
        and bool(_BIN_MODE_RE.match(mode_arg.value))
    )


def _is_copy_iter(expr: ast.AST) -> bool:
    if isinstance(expr, ast.Call):
        base, attr = _call_attr_name(expr)
        if base is None and attr in ("list", "tuple", "set"):
            return True
        if attr == "copy":
            return True
    if isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Slice):
        sl = expr.slice
        if sl.lower is None and sl.upper is None and sl.step is None:
            return True
    return False


def _direct_context_open_call(expr: ast.AST) -> ast.Call | None:
    """Return the direct ``open(...)`` call managed by a ``with`` item (never nested inner calls)."""
    if not isinstance(expr, ast.Call):
        return None
    base, attr = _call_attr_name(expr)
    if attr == "open" and base in (None, "builtins", "io"):
        return expr
    if attr == "enter_context" and expr.args:
        return _direct_context_open_call(expr.args[0])
    return None


def _parse_ast_facts(text: str) -> dict:
    facts: dict = {
        "parsed": False,
        "docstring_lines": set(),
        "fstring_literal_spans": {},
        "safe_call_spans": {
            "open_ctx": {},
            "open_encoding": {},
            "requests_timeout": {},
            "yaml_safe_loader": {},
            "json_dumps_safe": {},
            "mutate_safe_loop": {},
            "datetime_date_only": {},
        },
    }
    tree: ast.AST | None = None
    col_shift = 0
    dedented = textwrap.dedent(text)
    for candidate in (text, dedented):
        try:
            tree = ast.parse(candidate)
            if candidate is dedented and candidate != text:
                # Track leading indent removed from the first non-empty line.
                for orig_ln, ded_ln in zip(split_lines(text), split_lines(dedented)):
                    if ded_ln.strip():
                        col_shift = len(orig_ln) - len(orig_ln.lstrip())
                        break
            break
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
    if tree is None:
        return facts
    facts["parsed"] = True

    def _add_safe(kind: str, node: ast.Call) -> None:
        ln, c0, c1 = _open_head_span(node) if kind == "open_ctx" else _call_span(node)
        _add_span(facts["safe_call_spans"][kind], ln, c0 + col_shift, c1 + col_shift)

    parent_map: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_map[child] = parent

    # Docstrings (module, class, function)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = getattr(node, "body", None) or []
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                facts["docstring_lines"].update(_node_lines(body[0]))

    # Python <3.12 f-string literal segments (never masking `{expr}`).
    if _FSTRING_MIDDLE is None:
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                for val in node.values:
                    if isinstance(val, ast.Constant) and isinstance(val.value, str):
                        ln = getattr(val, "lineno", 0) or 0
                        c0 = getattr(val, "col_offset", 0) or 0
                        c1 = getattr(val, "end_col_offset", c0) or c0
                        if ln > 0 and c1 > c0:
                            _add_span(
                                facts["fstring_literal_spans"],
                                ln, c0 + col_shift, c1 + col_shift,
                            )

    # Direct with-item open(...) calls only (F18: `with open(open(a).read())` catches inner open).
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                managed = _direct_context_open_call(item.context_expr)
                if managed is not None:
                    _add_safe("open_ctx", managed)

    # Per-call AST safeguards (F12: keyed by (lineno, c0, c1), F13: reject None values).
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        base, attr = _call_attr_name(node)
        if attr == "open" and base in (None, "builtins", "io"):
            if _has_non_none_kw(node, "encoding") is not None or _is_binary_open_call(node):
                _add_safe("open_encoding", node)
        elif attr in ("read_text", "write_text"):
            if _has_non_none_kw(node, "encoding") is not None:
                _add_safe("open_encoding", node)
        elif base == "requests" and attr in _REQUESTS_VERBS:
            if _has_non_none_kw(node, "timeout") is not None:
                _add_safe("requests_timeout", node)
        elif base == "yaml" and attr == "load":
            loader_kw = _has_non_none_kw(node, "Loader")
            if loader_kw is not None and _is_safe_loader_expr(loader_kw.value):
                _add_safe("yaml_safe_loader", node)
        elif base == "datetime" and attr == "now" and not node.args and not node.keywords:
            parent = parent_map.get(node)
            if isinstance(parent, ast.Attribute) and parent.value is node:
                grand = parent_map.get(parent)
                if isinstance(grand, ast.Call) and grand.func is parent:
                    if parent.attr in ("astimezone", "date") and not grand.args:
                        _add_safe("datetime_date_only", node)
                    elif parent.attr == "strftime" and grand.args:
                        fmt = grand.args[0]
                        if (isinstance(fmt, ast.Constant) and isinstance(fmt.value, str)
                                and _DATE_ONLY_RE.search(fmt.value)
                                and not _TIME_FMT_RE.search(fmt.value)):
                            _add_safe("datetime_date_only", node)
        elif base == "json" and attr == "dumps":
            ea_kw = _has_non_none_kw(node, "ensure_ascii")
            parent = parent_map.get(node)
            is_print_wrap = (
                isinstance(parent, ast.Call)
                and isinstance(parent.func, ast.Name)
                and parent.func.id == "print"
            )
            if (ea_kw is not None and _is_false_const(ea_kw.value)) or is_print_wrap:
                _add_safe("json_dumps_safe", node)
        elif attr in ("remove", "pop", "insert", "discard"):
            target_id = (
                node.func.value.id
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                else None
            )
            cur: ast.AST | None = node
            in_unsafe_for = False
            saw_for = False
            while cur in parent_map:
                cur = parent_map[cur]
                if isinstance(cur, (ast.For, ast.AsyncFor)):
                    saw_for = True
                    if _is_copy_iter(cur.iter):
                        continue
                    if (target_id is not None and isinstance(cur.iter, ast.Name)
                            and cur.iter.id != target_id):
                        continue
                    in_unsafe_for = True
                    break
            if saw_for and not in_unsafe_for:
                _add_safe("mutate_safe_loop", node)

    return facts


def analyze_python(text: str) -> dict:
    """Analyze Python text with ``tokenize`` + best-effort ``ast`` (never raises)."""
    comment_spans: dict[int, list[tuple[int, int]]] = {}
    opening_string_spans: dict[int, list[tuple[int, int]]] = {}
    interior_string_spans: dict[int, list[tuple[int, int]]] = {}
    decl_spans: dict[int, list[tuple[int, int]]] = {}

    prev_kw = ""
    in_decl_header = False
    at_stmt_start = True
    try:
        tok_gen = tokenize.generate_tokens(io.StringIO(text or "").readline)
        for tok in tok_gen:
            ttype, tstr, start, end, _line = tok
            if ttype == tokenize.COMMENT:
                _add_span(comment_spans, start[0], start[1], end[1])
                continue
            if _FSTRING_MIDDLE is not None and ttype == _FSTRING_MIDDLE:
                _record_multiline_string(interior_string_spans, interior_string_spans, start, end)
                at_stmt_start = False
                continue
            if ttype == tokenize.STRING:
                # On Python <3.12, f-strings arrive as one STRING token; AST handles literal parts.
                if _FSTRING_MIDDLE is None and _FSTRING_PREFIX_RE.match(tstr):
                    at_stmt_start = False
                    continue
                _record_multiline_string(opening_string_spans, interior_string_spans, start, end)
                at_stmt_start = False
                continue
            if ttype == tokenize.NAME:
                if tstr in ("def", "class", "import"):
                    prev_kw = tstr
                    in_decl_header = True
                    at_stmt_start = False
                elif tstr == "from":
                    # F9: only treat `from` as an import header at statement start (not `raise..from` / `yield from`).
                    if at_stmt_start:
                        prev_kw = "from"
                        in_decl_header = True
                    at_stmt_start = False
                elif in_decl_header and prev_kw in ("def", "class"):
                    _add_span(decl_spans, start[0], start[1], end[1])
                    in_decl_header = False
                    prev_kw = ""
                    at_stmt_start = False
                elif in_decl_header and prev_kw in ("import", "from"):
                    if tstr not in ("as", "import"):
                        _add_span(decl_spans, start[0], start[1], end[1])
                    at_stmt_start = False
                else:
                    at_stmt_start = False
            elif ttype in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, _NL_TOK):
                in_decl_header = False
                prev_kw = ""
                at_stmt_start = True
            elif ttype == tokenize.OP and tstr in (";", ":"):
                in_decl_header = False
                prev_kw = ""
                at_stmt_start = tstr == ";"
            else:
                at_stmt_start = False
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError, RecursionError):
        pass

    facts = _parse_ast_facts(text or "")
    for ln, spans in facts["fstring_literal_spans"].items():
        interior_string_spans.setdefault(ln, []).extend(spans)
    return {
        "comment_spans": comment_spans,
        "opening_string_spans": opening_string_spans,
        "interior_string_spans": interior_string_spans,
        "decl_spans": decl_spans,
        **facts,
    }


def _in_spans(spans: list[tuple[int, int]], s0: int, s1: int, *, strict: bool = False) -> bool:
    for a, b in spans:
        if strict:
            if s0 > a and s1 < b:
                return True
        else:
            if s0 >= a and s0 < b:
                return True
    return False


def _comment_only_blanked(ln: str, lineno: int, info: dict) -> str:
    """Blank out comments only, preserving string literals (for uppercase env-var guards)."""
    if not ln:
        return ln
    buf = list(ln)
    n = len(buf)
    for a, b in info["comment_spans"].get(lineno, ()):
        for i in range(max(0, a), min(n, b)):
            buf[i] = " "
    return "".join(buf)


def _code_only_line(ln: str, lineno: int, info: dict) -> str:
    """Blank out comments and string interiors so ``when``/``unless``/``unless_line`` read code only."""
    if not ln:
        return ln
    buf = list(ln)
    n = len(buf)
    for a, b in info["comment_spans"].get(lineno, ()):
        for i in range(max(0, a), min(n, b)):
            buf[i] = " "
    for a, b in info["interior_string_spans"].get(lineno, ()):
        for i in range(max(0, a), min(n, b)):
            buf[i] = " "
    for a, b in info["opening_string_spans"].get(lineno, ()):
        # Keep the quote delimiters, blank the interior so URLs like `?timeout=5` cannot suppress.
        for i in range(max(0, a + 1), min(n, b - 1)):
            buf[i] = " "
    return "".join(buf)


def _classify_ast_kind(pattern: str) -> str | None:
    for kind, rx in _AST_PAT_KINDS:
        if rx.search(pattern):
            return kind
    return None


def match_survives_python_context(
    pattern: str,
    text: str,
    lines: list[str],
    *,
    unless_line: str | None = None,
    unless: str | None = None,
    when: str | None = None,
    analysis: dict | None = None,
) -> bool:
    """Return True only if at least one match is real Python code satisfying ``when``/``unless``."""
    info = analysis if analysis is not None else analyze_python(text)
    stripped_pat = pattern.lstrip()
    pat_allows_string = (
        stripped_pat.startswith(("'", '"', r"""['"]""", r"['\""))
        or bool(re.match(r"^(?:\\b)?[A-Z][A-Z0-9_]{3,}(?:\\b)?$", stripped_pat))
    )
    comment_spans = info["comment_spans"]
    open_str = info["opening_string_spans"]
    int_str = info["interior_string_spans"]
    decl_spans = info["decl_spans"]
    doc_lines = info["docstring_lines"]
    ast_kind = _classify_ast_kind(pattern) if info.get("parsed") else None
    safe_spans_map = info["safe_call_spans"].get(ast_kind, {}) if ast_kind else {}

    rx = re.compile(pattern)
    ul_rx = re.compile(unless_line) if unless_line else None

    code_lines = [
        _comment_only_blanked(ln, idx + 1, info) if pat_allows_string else _code_only_line(ln, idx + 1, info)
        for idx, ln in enumerate(lines)
    ]

    # Evaluate `when` and `unless` on comment/string-stripped code (F2/F17).
    if when:
        when_rx = re.compile(when)
        if not any(when_rx.search(cl) for cl in code_lines):
            return False
    if unless:
        unless_rx = re.compile(unless)
        if any(unless_rx.search(cl) for cl in code_lines):
            return False

    # Trust per-call AST safe spans when the pattern has an AST classifier and the snippet parsed,
    # so `requests.get(a, timeout=5); requests.get(b)` still flags the second call (F12).
    use_line_ul = ul_rx is not None and ast_kind is None

    for idx, ln in enumerate(lines):
        lineno = idx + 1
        if use_line_ul and ul_rx.search(code_lines[idx]):
            continue
        c_spans = comment_spans.get(lineno, ())
        os_spans = open_str.get(lineno, ())
        is_spans = int_str.get(lineno, ())
        d_spans = decl_spans.get(lineno, ())
        safe_line_spans = safe_spans_map.get(lineno, ())
        for mo in rx.finditer(ln):
            ms, me = mo.start(), mo.end()
            if c_spans and _in_spans(list(c_spans), ms, me):
                continue
            if not pat_allows_string:
                if lineno in doc_lines:
                    continue
                if os_spans and _in_spans(list(os_spans), ms, me, strict=True):
                    continue
                if is_spans and _in_spans(list(is_spans), ms, me, strict=False):
                    continue
            if d_spans and _in_spans(list(d_spans), ms, me):
                continue
            if safe_line_spans and _in_spans(list(safe_line_spans), ms, me, strict=False):
                continue
            return True
    return False
