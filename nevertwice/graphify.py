#!/usr/bin/env python3
"""
Graphify - a code-graph generator for coding agents.
Writes graph.json at the project root: a light index of files with their imports,
exports, AST/regex symbol signatures, line numbers, calls, reverse callers, and
linked tests, which an agent queries for navigation instead of scanning every file.
The real token saving is computed on the fly (stats.savings_*) and depends on the
project - on large codebases the graph only pays off if it stays small, hence the
hard caps below (audit F20/F21/F22: a bloated graph.json costs more than reading
the right files).

Run: python graphify.py [project_path] [--incremental]
     python graphify.py [project_path] --query <symbol_or_file> [--hops 2] [--max-chars 1200]
  --incremental: skip when unchanged; otherwise reuse SHA-256-matched file entries
"""

from __future__ import annotations

import ast
from collections import deque
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import sys

# The env_int migration (2026-07 critique round) converted the constants below to the
# shared helper but never added this import - the module died with NameError on import
# for over a month while regen_graph_for_project's fire-and-forget subprocess wrapper
# logged "graph.json refreshed" on every crashed run (review 2026-08, reproduced).
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from . import memory_hook as m
except ImportError:                       # run directly (script dir on sys.path)
    import memory_hook as m

try:                                      # never crash printing non-ASCII on a cp1251 console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# Refuse to graph any configured projects root (audit F22: that produced an 8.6 MB
# whole-disk dump). Only individual project subdirs are valid targets. Roots come
# from the SAME parsed constant the hook uses (review 2026-08 C7).
GUARDED_ROOTS = [Path(p) for p in m.PROJECT_ROOTS]


def _looks_like_projects_root(root: Path) -> bool:
    """Heuristic F22 guard for installs with no configured roots: a directory that
    is not itself a repo but holds several sibling git repos is a projects root
    (e.g. D:\\Coding), not a project - graphing it dumps the whole disk."""
    if (root / ".git").exists():
        return False
    try:
        repos = sum(1 for d in root.iterdir()
                    if d.is_dir() and (d / ".git").exists())
    except OSError:
        return False
    return repos >= 3


# Canonical skip/text sets, shared with bootstrap_contexts (review 2026-08 R7).
SKIP_DIRS = {'.git','__pycache__','node_modules','.venv','venv','env','dist','build',
             '.next','.nuxt','target','.claude','.idea','.vscode','.pytest_cache',
             'data','datasets','models','checkpoints','logs','wandb','outputs','runs',
             'cache','.cache','.mypy_cache','.ruff_cache','htmlcov','.tox','site-packages'}
SKIP_EXTS = {'.pyc','.pyo','.pyd','.so','.dll','.exe','.bin','.jpg','.jpeg','.png','.gif',
             '.ico','.woff','.ttf','.lock','.sum','.zip','.tar','.gz','.log','.csv','.tsv',
             '.qasm','.npy','.npz','.pt','.pth','.ckpt','.h5','.hdf5','.parquet','.bak',
             '.tmp','.pkl','.pickle','.onnx','.safetensors','.wav','.mp4','.pdf'}
TEXT_EXTS  = {'.py','.js','.ts','.tsx','.jsx','.rs','.go','.java','.cpp','.c','.h','.cu',
              '.cuh','.cs','.rb','.php','.md','.json','.yaml','.yml','.toml','.sh','.bat',
              '.ps1','.env','.r','.jl','.v','.sv','.vhd','.vhdl','.swift','.kt','.scala'}
CODE_EXTS  = {'.py','.js','.ts','.tsx','.jsx','.rs','.go','.java','.cpp','.c','.h','.cu',
              '.cuh','.cs','.rb','.php','.sh','.ps1','.r','.jl','.v','.sv','.vhd'}
MAX_SIZE   = 50_000
MAX_FILES  = m.env_int("NEVERTWICE_GRAPH_MAX_FILES", 800)
# ~30k tokens at /4 - graph above this stops saving tokens vs reading files.
MAX_GRAPH_BYTES = m.env_int("NEVERTWICE_GRAPH_MAX_BYTES", 120000)

_MAX_SIG_CHARS = 120
_MAX_CALLS_PER_SYM = 20
_MAX_SYMS_PER_FILE = 80
_MAX_FILE_CALLS = 40

_PY_BUILTIN_NOISE = frozenset({
    "abs", "all", "any", "bool", "bytes", "chr", "dict", "dir", "divmod",
    "enumerate", "filter", "float", "format", "frozenset", "getattr", "globals",
    "hasattr", "hash", "hex", "id", "input", "int", "isinstance", "issubclass",
    "iter", "len", "list", "locals", "map", "max", "min", "next", "object", "oct",
    "open", "ord", "pow", "print", "range", "repr", "reversed", "round", "set",
    "setattr", "slice", "sorted", "str", "sum", "super", "tuple", "type", "vars",
    "zip",
})
_JS_NOISE = frozenset({
    "if", "for", "while", "switch", "catch", "function", "return", "typeof",
    "new", "await", "import", "require", "export", "describe", "it", "test",
    "expect", "console", "console.log", "console.error", "console.warn",
    "Promise", "Array", "Object", "String", "Number", "Boolean", "Error",
})
_GO_NOISE = frozenset({
    "if", "for", "switch", "select", "func", "return", "go", "defer", "make",
    "new", "len", "cap", "append", "copy", "delete", "close", "panic", "recover",
    "range", "var", "const", "type", "string", "int", "int64", "uint", "byte",
    "rune", "float64", "bool", "error", "struct", "interface",
})
_RS_NOISE = frozenset({
    "if", "for", "while", "loop", "match", "fn", "let", "mut", "return", "pub",
    "struct", "enum", "trait", "impl", "use", "mod", "where", "Some", "None",
    "Ok", "Err", "vec", "println", "eprintln", "format", "assert", "assert_eq",
    "assert_ne", "panic", "todo", "unimplemented", "unreachable", "dbg", "write",
    "writeln",
})

_WS_RE = re.compile(r"\s+")
_CALL_RE = re.compile(r"(?<![.\w])([A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w+)?)\s*(?:!)?\s*\(")
_C_COMMENT_OR_STR_RE = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|`(?:\\.|[^`\\])*`|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'"
)

_PY_TEST_FILE_RE = re.compile(r"^(?:test_.*|.*_test)\.py$", re.IGNORECASE)
_JS_TEST_FILE_RE = re.compile(r"\.(?:test|spec)\.(?:[cm]?[jt]sx?)$", re.IGNORECASE)
_GO_TEST_FILE_RE = re.compile(r"_test\.go$", re.IGNORECASE)
_RS_TEST_FILE_RE = re.compile(r"_test\.rs$", re.IGNORECASE)
_TEST_DIR_NAMES = frozenset({"tests", "test", "__tests__"})


def _compact_sig(text: str, limit: int | None = None) -> str:
    if limit is None:
        limit = _MAX_SIG_CHARS
    s = _WS_RE.sub(" ", (text or "").strip())
    if len(s) <= limit:
        return s
    return s[: max(1, limit - 3)].rstrip() + "..."


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    name = parts[-1]
    dirs = {p.lower() for p in parts[:-1]}
    if _PY_TEST_FILE_RE.match(name) or _JS_TEST_FILE_RE.search(name):
        return True
    if _GO_TEST_FILE_RE.search(name) or _RS_TEST_FILE_RE.search(name):
        return True
    if dirs & _TEST_DIR_NAMES and Path(name).suffix in CODE_EXTS and not name.startswith("__"):
        return True
    return False


def _test_stem_candidates(rel_path: str) -> set[str]:
    """Return base module stems that a test file path conventionally targets."""
    name = Path(rel_path).name
    stems: set[str] = set()
    m_py = re.match(r"^(?:test_(.+)|(.+)_test)\.py$", name, re.IGNORECASE)
    if m_py:
        stems.add((m_py.group(1) or m_py.group(2)).lower())
    m_js = re.match(r"^(.+)\.(?:test|spec)\.(?:[cm]?[jt]sx?)$", name, re.IGNORECASE)
    if m_js:
        stems.add(m_js.group(1).lower())
    m_go = re.match(r"^(.+)_test\.go$", name, re.IGNORECASE)
    if m_go:
        stems.add(m_go.group(1).lower())
    m_rs = re.match(r"^(.+)_test\.rs$", name, re.IGNORECASE)
    if m_rs:
        stems.add(m_rs.group(1).lower())
    return {s for s in stems if s}


def _strip_c_comments_and_strings(src: str) -> str:
    """Replace comments/strings with equal-newline whitespace so line numbers stay exact."""
    def _repl(mo: re.Match) -> str:
        tok = mo.group(0)
        return "\n" * tok.count("\n") if "\n" in tok else " "
    return _C_COMMENT_OR_STR_RE.sub(_repl, src)


def _find_brace_end_line(lines: list[str], start_idx: int) -> int:
    """Approximate 1-indexed closing line for a brace-delimited block starting at start_idx."""
    depth = 0
    seen_open = False
    for idx in range(start_idx, len(lines)):
        ln = lines[idx]
        opens = ln.count("{")
        closes = ln.count("}")
        if opens:
            seen_open = True
        depth += opens - closes
        if seen_open and depth <= 0:
            return idx + 1
    return start_idx + 1


def _extract_calls_regex(cleaned_src: str, noise: frozenset[str], *, exclude_name: str = "") -> list[str]:
    calls: set[str] = set()
    for mo in _CALL_RE.finditer(cleaned_src):
        tok = mo.group(1)
        head = tok.split(".", 1)[0].split("::", 1)[0]
        if tok in noise or head in noise:
            continue
        if exclude_name and tok == exclude_name:
            continue
        calls.add(tok)
    return sorted(calls)[:_MAX_CALLS_PER_SYM]


def py_imports(src: str) -> list[str]:
    try:
        t = ast.parse(src)
        r: list[str] = []
        seen: set[str] = set()
        for n in ast.walk(t):
            if isinstance(n, ast.Import):
                for a in n.names:
                    if a.name not in seen:
                        seen.add(a.name)
                        r.append(a.name)
            elif isinstance(n, ast.ImportFrom):
                prefix = "." * (n.level or 0)
                mod = f"{prefix}{n.module}" if n.module else prefix
                if mod and mod not in seen:
                    seen.add(mod)
                    r.append(mod)
        return r[:20]
    except Exception:
        return list(dict.fromkeys(re.findall(r'^(?:import|from)\s+([\w.]+)', src, re.M)))[:20]


def js_imports(src: str) -> list[str]:
    hits = re.findall(r"(?:import|require)\s*\(?['\"]([^'\"]+)['\"]", src)
    hits += re.findall(r"from\s+['\"]([^'\"]+)['\"]", src)
    return sorted(set(hits))[:20]


def _go_imports(src: str) -> list[str]:
    imports: list[str] = []
    seen: set[str] = set()
    for mo in re.finditer(r'^\s*import\s+(?:[A-Za-z_]\w*\s+)?"([^"]+)"', src, re.M):
        p = mo.group(1).strip()
        if p and p not in seen:
            seen.add(p)
            imports.append(p)
    for blk in re.finditer(r'^\s*import\s*\(([\s\S]*?)\)', src, re.M):
        for p in re.findall(r'"([^"]+)"', blk.group(1)):
            p = p.strip()
            if p and p not in seen:
                seen.add(p)
                imports.append(p)
    return imports[:20]


def _rs_imports(src: str) -> list[str]:
    imports: list[str] = []
    seen: set[str] = set()
    for mo in re.finditer(r'^\s*(?:pub\s+)?use\s+([^;]+);', src, re.M):
        tok = _WS_RE.sub("", mo.group(1))
        if tok and tok not in seen:
            seen.add(tok)
            imports.append(tok)
    for mo in re.finditer(r'^\s*(?:pub\s+)?mod\s+([A-Za-z_]\w*)\s*;', src, re.M):
        tok = f"mod::{mo.group(1)}"
        if tok not in seen:
            seen.add(tok)
            imports.append(tok)
    return imports[:20]


def _py_call_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parts = [node.attr]
        cur = node.value
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            parts.append(cur.id)
        return ".".join(reversed(parts))
    return ""


def _py_collect_calls(node: ast.AST, *, skip_nested_defs: bool = False) -> list[str]:
    found: set[str] = set()
    stack: list[ast.AST] = list(ast.iter_child_nodes(node))
    while stack:
        cur = stack.pop()
        if skip_nested_defs and isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(cur, ast.Call):
            cname = _py_call_name(cur.func)
            if cname and cname not in _PY_BUILTIN_NOISE:
                found.add(cname)
        stack.extend(ast.iter_child_nodes(cur))
    return sorted(found)[:_MAX_CALLS_PER_SYM]


def _py_func_sig(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    kw = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    try:
        args_s = ast.unparse(node.args)
    except Exception:
        args_s = "..."
    ret_s = ""
    if node.returns is not None:
        try:
            ret_s = f" -> {ast.unparse(node.returns)}"
        except Exception:
            ret_s = ""
    return _compact_sig(f"{kw} {node.name}({args_s}){ret_s}")


def _py_class_sig(node: ast.ClassDef) -> str:
    bases: list[str] = []
    for b in node.bases:
        try:
            bases.append(ast.unparse(b))
        except Exception:
            pass
    base_s = f"({', '.join(bases)})" if bases else ""
    return _compact_sig(f"class {node.name}{base_s}")


def _parse_python(src: str, is_test_file: bool) -> dict:
    lines = src.count("\n") + 1
    imports = py_imports(src)
    symbols: list[dict] = []
    exports: list[str] = []
    file_calls: set[str] = set()

    try:
        tree = ast.parse(src)
    except SyntaxError:
        defs = re.findall(r'^(?:class|def|async def)\s+(\w+)', src, re.M)
        for mo in re.finditer(r'^(class|async def|def)\s+(\w+)[^\n]*', src, re.M):
            ln = src.count("\n", 0, mo.start()) + 1
            kind = "class" if mo.group(1) == "class" else ("async_function" if "async" in mo.group(1) else "function")
            name = mo.group(2)
            symbols.append({
                "name": name,
                "short_name": name,
                "kind": kind,
                "signature": _compact_sig(mo.group(0).rstrip(":")),
                "line": ln,
                "end_line": ln,
                "calls": [],
                "is_test": is_test_file or name.lower().startswith("test_"),
            })
        return {
            "imports": imports,
            "exports": defs[:15],
            "symbols": symbols[:_MAX_SYMS_PER_FILE],
            "calls": _extract_calls_regex(src, _PY_BUILTIN_NOISE)[:_MAX_FILE_CALLS],
            "is_test": is_test_file,
            "summary": f"{lines}L, {len(defs)} defs",
            "lines": lines,
        }

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            exports.append(node.name)
            calls = _py_collect_calls(node)
            file_calls.update(calls)
            symbols.append({
                "name": node.name,
                "short_name": node.name,
                "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                "signature": _py_func_sig(node),
                "line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno) or node.lineno,
                "calls": calls,
                "is_test": is_test_file or node.name.startswith("test_"),
            })
        elif isinstance(node, ast.ClassDef):
            exports.append(node.name)
            symbols.append({
                "name": node.name,
                "short_name": node.name,
                "kind": "class",
                "signature": _py_class_sig(node),
                "line": node.lineno,
                "end_line": getattr(node, "end_lineno", node.lineno) or node.lineno,
                "calls": _py_collect_calls(node, skip_nested_defs=True),
                "is_test": is_test_file or node.name.startswith("Test"),
            })
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    m_calls = _py_collect_calls(item)
                    file_calls.update(m_calls)
                    full = f"{node.name}.{item.name}"
                    symbols.append({
                        "name": full,
                        "short_name": item.name,
                        "kind": "method",
                        "signature": _py_func_sig(item),
                        "line": item.lineno,
                        "end_line": getattr(item, "end_lineno", item.lineno) or item.lineno,
                        "calls": m_calls,
                        "is_test": item.name.startswith("test_"),
                    })
        else:
            file_calls.update(_py_collect_calls(node, skip_nested_defs=True))

    symbols.sort(key=lambda s: (s["line"], s["name"]))
    return {
        "imports": imports,
        "exports": exports[:15],
        "symbols": symbols[:_MAX_SYMS_PER_FILE],
        "calls": sorted(file_calls)[:_MAX_FILE_CALLS],
        "is_test": is_test_file or any(s["is_test"] for s in symbols if s["name"].startswith("test_")),
        "summary": f"{lines}L, {len(exports)} defs",
        "lines": lines,
    }


_JS_FUNC_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)(?:\s*:\s*[^{;]+)?",
)
_JS_CLASS_RE = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)(?:\s+extends\s+[A-Za-z_$.<>\w]+)?",
)
_JS_ARROW_RE = re.compile(
    r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::\s*[^=]+)?=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>",
)
_JS_TYPE_RE = re.compile(
    r"^\s*(?:export\s+)?(interface|type)\s+([A-Za-z_$][\w$]*)\b",
)
_JS_TEST_CALL_RE = re.compile(r"^\s*(?:it|test)\s*\(\s*['\"]([^'\"]+)['\"]")


def _parse_js_ts(src: str, is_test_file: bool) -> dict:
    raw_lines = src.splitlines()
    clean_lines = _strip_c_comments_and_strings(src).splitlines()
    line_count = src.count("\n") + 1
    imports = js_imports(src)
    exports = re.findall(
        r'export\s+(?:default\s+)?(?:async\s+)?(?:class|function|const|let|var|interface|type)\s+(\w+)',
        src,
    )
    symbols: list[dict] = []
    file_calls: set[str] = set()

    for idx, line in enumerate(raw_lines):
        if idx >= len(clean_lines):
            break
        mo = _JS_FUNC_RE.match(line)
        if mo:
            end_ln = _find_brace_end_line(clean_lines, idx)
            body = "\n".join(clean_lines[idx + 1:end_ln])
            calls = _extract_calls_regex(body, _JS_NOISE, exclude_name=mo.group(1))
            file_calls.update(calls)
            symbols.append({
                "name": mo.group(1),
                "short_name": mo.group(1),
                "kind": "function",
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": end_ln,
                "calls": calls,
                "is_test": is_test_file or mo.group(1).lower().startswith("test"),
            })
            continue
        mo = _JS_CLASS_RE.match(line)
        if mo:
            end_ln = _find_brace_end_line(clean_lines, idx)
            body = "\n".join(clean_lines[idx + 1:end_ln])
            calls = _extract_calls_regex(body, _JS_NOISE, exclude_name=mo.group(1))
            file_calls.update(calls)
            symbols.append({
                "name": mo.group(1),
                "short_name": mo.group(1),
                "kind": "class",
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": end_ln,
                "calls": calls,
                "is_test": is_test_file,
            })
            continue
        mo = _JS_ARROW_RE.match(line)
        if mo:
            end_ln = _find_brace_end_line(clean_lines, idx) if "{" in clean_lines[idx] else idx + 1
            body = "\n".join(clean_lines[idx:end_ln]).split("=>", 1)[-1]
            calls = _extract_calls_regex(body, _JS_NOISE, exclude_name=mo.group(1))
            file_calls.update(calls)
            symbols.append({
                "name": mo.group(1),
                "short_name": mo.group(1),
                "kind": "function",
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": end_ln,
                "calls": calls,
                "is_test": is_test_file,
            })
            continue
        mo = _JS_TYPE_RE.match(line)
        if mo:
            symbols.append({
                "name": mo.group(2),
                "short_name": mo.group(2),
                "kind": mo.group(1),
                "signature": _compact_sig(line.split("{", 1)[0].rstrip(";")),
                "line": idx + 1,
                "end_line": _find_brace_end_line(clean_lines, idx) if "{" in clean_lines[idx] else idx + 1,
                "calls": [],
                "is_test": False,
            })
            continue
        if is_test_file:
            tmo = _JS_TEST_CALL_RE.match(line)
            if tmo:
                end_ln = _find_brace_end_line(clean_lines, idx)
                body = "\n".join(clean_lines[idx + 1:end_ln])
                calls = _extract_calls_regex(body, _JS_NOISE)
                file_calls.update(calls)
                tname = f"test:{tmo.group(1)[:40]}"
                symbols.append({
                    "name": tname,
                    "short_name": tname,
                    "kind": "test",
                    "signature": _compact_sig(line.split("{", 1)[0]),
                    "line": idx + 1,
                    "end_line": end_ln,
                    "calls": calls,
                    "is_test": True,
                })

    file_calls.update(_extract_calls_regex("\n".join(clean_lines), _JS_NOISE))
    symbols.sort(key=lambda s: (s["line"], s["name"]))
    return {
        "imports": imports,
        "exports": list(dict.fromkeys(exports))[:15],
        "symbols": symbols[:_MAX_SYMS_PER_FILE],
        "calls": sorted(file_calls)[:_MAX_FILE_CALLS],
        "is_test": is_test_file,
        "summary": f"{line_count}L, {len(symbols)} syms" if symbols else f"{line_count}L",
        "lines": line_count,
    }


_GO_FUNC_RE = re.compile(
    r"^\s*func\s+(?:\([^)]+\)\s+)?([A-Za-z_]\w*)\s*\([^)]*\)(?:\s*[^{]+)?",
)
_GO_TYPE_RE = re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(struct|interface)\b")


def _parse_go(src: str, is_test_file: bool) -> dict:
    raw_lines = src.splitlines()
    clean_lines = _strip_c_comments_and_strings(src).splitlines()
    line_count = src.count("\n") + 1
    imports = _go_imports(src)
    exports: list[str] = []
    symbols: list[dict] = []
    file_calls: set[str] = set()

    for idx, line in enumerate(raw_lines):
        if idx >= len(clean_lines):
            break
        mo = _GO_FUNC_RE.match(line)
        if mo:
            name = mo.group(1)
            end_ln = _find_brace_end_line(clean_lines, idx)
            body = "\n".join(clean_lines[idx + 1:end_ln])
            calls = _extract_calls_regex(body, _GO_NOISE, exclude_name=name)
            file_calls.update(calls)
            is_t = is_test_file or name.startswith(("Test", "Benchmark"))
            if name[:1].isupper():
                exports.append(name)
            symbols.append({
                "name": name,
                "short_name": name,
                "kind": "method" if re.match(r"^\s*func\s+\(", line) else "function",
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": end_ln,
                "calls": calls,
                "is_test": is_t,
            })
            continue
        mo = _GO_TYPE_RE.match(line)
        if mo:
            name = mo.group(1)
            if name[:1].isupper():
                exports.append(name)
            symbols.append({
                "name": name,
                "short_name": name,
                "kind": mo.group(2),
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": _find_brace_end_line(clean_lines, idx),
                "calls": [],
                "is_test": False,
            })

    symbols.sort(key=lambda s: (s["line"], s["name"]))
    return {
        "imports": imports,
        "exports": list(dict.fromkeys(exports))[:15],
        "symbols": symbols[:_MAX_SYMS_PER_FILE],
        "calls": sorted(file_calls)[:_MAX_FILE_CALLS],
        "is_test": is_test_file,
        "summary": f"{line_count}L, {len(symbols)} syms" if symbols else f"{line_count}L",
        "lines": line_count,
    }


_RS_FN_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+|unsafe\s+|const\s+)*fn\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\([^)]*\)(?:\s*->\s*[^{;]+)?",
)
_RS_TYPE_RE = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+([A-Za-z_]\w*)\b",
)
_RS_TEST_ATTR_RE = re.compile(r"^\s*#\[(?:[a-z_]+::)?test(?:\([^)]*\))?\]")


def _parse_rust(src: str, is_test_file: bool) -> dict:
    raw_lines = src.splitlines()
    clean_lines = _strip_c_comments_and_strings(src).splitlines()
    line_count = src.count("\n") + 1
    imports = _rs_imports(src)
    exports: list[str] = []
    symbols: list[dict] = []
    file_calls: set[str] = set()
    pending_test_attr = False

    for idx, line in enumerate(raw_lines):
        if idx >= len(clean_lines):
            break
        if _RS_TEST_ATTR_RE.match(line):
            pending_test_attr = True
            continue
        mo = _RS_FN_RE.match(line)
        if mo:
            name = mo.group(1)
            end_ln = _find_brace_end_line(clean_lines, idx)
            body = "\n".join(clean_lines[idx + 1:end_ln])
            calls = _extract_calls_regex(body, _RS_NOISE, exclude_name=name)
            file_calls.update(calls)
            is_t = pending_test_attr or (is_test_file and name.startswith("test_"))
            pending_test_attr = False
            if line.lstrip().startswith("pub"):
                exports.append(name)
            symbols.append({
                "name": name,
                "short_name": name,
                "kind": "function",
                "signature": _compact_sig(line.split("{", 1)[0]),
                "line": idx + 1,
                "end_line": end_ln,
                "calls": calls,
                "is_test": is_t,
            })
            continue
        mo = _RS_TYPE_RE.match(line)
        if mo:
            pending_test_attr = False
            name = mo.group(2)
            if line.lstrip().startswith("pub"):
                exports.append(name)
            symbols.append({
                "name": name,
                "short_name": name,
                "kind": mo.group(1),
                "signature": _compact_sig(line.split("{", 1)[0].rstrip(";")),
                "line": idx + 1,
                "end_line": _find_brace_end_line(clean_lines, idx) if "{" in clean_lines[idx] else idx + 1,
                "calls": [],
                "is_test": False,
            })
            continue
        stripped = line.strip()
        if stripped and not stripped.startswith("#["):
            pending_test_attr = False

    symbols.sort(key=lambda s: (s["line"], s["name"]))
    has_tests = is_test_file or any(s["is_test"] for s in symbols)
    return {
        "imports": imports,
        "exports": list(dict.fromkeys(exports))[:15],
        "symbols": symbols[:_MAX_SYMS_PER_FILE],
        "calls": sorted(file_calls)[:_MAX_FILE_CALLS],
        "is_test": has_tests,
        "summary": f"{line_count}L, {len(symbols)} syms" if symbols else f"{line_count}L",
        "lines": line_count,
    }


def _parse_source(ext: str, rel: str, src: str) -> dict:
    """Parse a single source file into per-file metadata (hooked by cache tests)."""
    is_test = _is_test_path(rel)
    if ext == ".py":
        return _parse_python(src, is_test)
    if ext in (".js", ".ts", ".tsx", ".jsx"):
        return _parse_js_ts(src, is_test)
    if ext == ".go":
        return _parse_go(src, is_test)
    if ext == ".rs":
        return _parse_rust(src, is_test)
    lines = src.count("\n") + 1
    if ext == ".md":
        headers = re.findall(r'^#{1,3}\s+(.+)', src, re.M)
        return {
            "imports": [], "exports": [], "symbols": [], "calls": [],
            "is_test": False, "summary": " | ".join(headers[:5]) or f"{lines}L",
            "lines": lines,
        }
    return {
        "imports": [], "exports": [], "symbols": [], "calls": [],
        "is_test": False, "summary": f"{lines}L", "lines": lines,
    }


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def analyze(path: Path, root: Path) -> dict | None:
    rel = str(path.relative_to(root)).replace("\\", "/")
    try:
        size = path.stat().st_size
    except OSError:
        return None
    node: dict = {
        "path": rel,
        "size": size,
        "ext": path.suffix,
        "imports": [],
        "exports": [],
        "summary": "",
    }
    if size > MAX_SIZE or path.suffix not in TEXT_EXTS:
        return node
    try:
        raw = path.read_bytes()
        node["sha256"] = _sha256_bytes(raw)
        src = raw.decode("utf-8", errors="ignore")
        parsed = _parse_source(path.suffix, rel, src)
        node.update(parsed)
    except Exception:
        pass
    return node


def _resolve_import(importer_path: str, imp: str, path_set: set[str], by_stem: dict[str, list[str]]) -> list[str]:
    """Resolve an import token to matching repo-relative file path(s)."""
    imp_norm = imp.replace("\\", "/").strip()
    if not imp_norm:
        return []
    importer_dir = str(Path(importer_path).parent).replace("\\", "/")
    if importer_dir == ".":
        importer_dir = ""

    # Relative JS/TS imports: './util', '../lib/foo'
    if imp_norm.startswith("./") or imp_norm.startswith("../"):
        base = Path(importer_dir) / imp_norm
        candidates = []
        norm_base = os.path.normpath(str(base)).replace("\\", "/")
        for ext in ("", ".ts", ".tsx", ".js", ".jsx", ".py", "/index.ts", "/index.js"):
            cand = norm_base + ext
            if cand in path_set and cand != importer_path:
                candidates.append(cand)
        if candidates:
            return sorted(set(candidates))

    # Python relative imports: '.config', '..utils'
    if imp_norm.startswith(".") and "/" not in imp_norm:
        dots = len(imp_norm) - len(imp_norm.lstrip("."))
        tail = imp_norm[dots:].replace(".", "/")
        cur_dir = Path(importer_dir) if importer_dir else Path(".")
        for _ in range(max(0, dots - 1)):
            cur_dir = cur_dir.parent
        base_str = str(cur_dir / tail).replace("\\", "/") if tail else str(cur_dir).replace("\\", "/")
        if base_str.startswith("./"):
            base_str = base_str[2:]
        for cand in (f"{base_str}.py", f"{base_str}/__init__.py"):
            if cand in path_set and cand != importer_path:
                return [cand]
        return []

    # Dotted Python imports: 'src.config' or 'config'
    if "." in imp_norm and "/" not in imp_norm:
        rel_py = imp_norm.replace(".", "/")
        for cand in (f"{rel_py}.py", f"{rel_py}/__init__.py"):
            if cand in path_set and cand != importer_path:
                return [cand]
        # Suffix match for package-root imports
        suffix = f"/{rel_py}.py"
        hits = [p for p in path_set if p.endswith(suffix) and p != importer_path]
        if hits:
            return sorted(hits)

    # Rust mod::foo
    if imp_norm.startswith("mod::"):
        mod_name = imp_norm.split("::", 1)[1]
        prefix = f"{importer_dir}/" if importer_dir else ""
        for cand in (f"{prefix}{mod_name}.rs", f"{prefix}{mod_name}/mod.rs"):
            if cand in path_set and cand != importer_path:
                return [cand]

    # Simple stem match (unique file in repo)
    stem = Path(imp_norm.replace("::", "/")).stem.lower()
    if stem and stem not in ("__init__", "index", "mod", "main"):
        cands = [p for p in by_stem.get(stem, []) if p != importer_path]
        if len(cands) == 1:
            return cands
    return []


def _link_graph(files: list[dict]) -> None:
    """Populate deterministic reverse edges: import_files, imported_by, callers, tests."""
    path_set = {f["path"] for f in files}
    by_path = {f["path"]: f for f in files}
    by_stem: dict[str, list[str]] = {}
    for f in files:
        if f.get("ext") not in CODE_EXTS:
            continue
        st = Path(f["path"]).stem.lower()
        by_stem.setdefault(st, []).append(f["path"])

    # Reset derived fields so stale edges can never survive incremental rebuilds.
    imported_by_map: dict[str, set[str]] = {p: set() for p in path_set}
    import_files_map: dict[str, set[str]] = {p: set() for p in path_set}
    callers_map: dict[str, set[tuple[str, str, int, str]]] = {p: set() for p in path_set}
    tests_map: dict[str, dict[str, set[str]]] = {p: {} for p in path_set}

    # Index symbol definitions: short_name -> list of (file, sym_name)
    sym_defs: dict[str, list[tuple[str, str]]] = {}
    for f in files:
        p = f["path"]
        for s in f.get("symbols") or ():
            sname = s.get("short_name") or s.get("name") or ""
            fname = s.get("name") or sname
            if sname:
                sym_defs.setdefault(sname, []).append((p, fname))
            if fname and fname != sname:
                sym_defs.setdefault(fname, []).append((p, fname))

    # 1. Resolve imports & reverse imported_by
    for f in files:
        p = f["path"]
        if f.get("ext") not in CODE_EXTS:
            continue
        for imp in f.get("imports") or ():
            for target in _resolve_import(p, imp, path_set, by_stem):
                import_files_map[p].add(target)
                imported_by_map[target].add(p)

    # 2. Reverse callers (prefer same-file, then imported files, then unique repo-wide def)
    for f in files:
        src_p = f["path"]
        imp_targets = import_files_map.get(src_p, set())
        same_dir = str(Path(src_p).parent).replace("\\", "/")
        for sym in f.get("symbols") or ():
            caller_sym = sym.get("name") or "<module>"
            caller_line = int(sym.get("line") or 0)
            for callee in sym.get("calls") or ():
                short_callee = callee.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                defs = sym_defs.get(callee) or sym_defs.get(short_callee) or []
                if not defs:
                    continue
                chosen = [d for d in defs if d[0] in imp_targets]
                if not chosen:
                    chosen = [
                        d for d in defs
                        if d[0] != src_p and str(Path(d[0]).parent).replace("\\", "/") == same_dir
                    ]
                if not chosen and len(defs) == 1 and defs[0][0] != src_p:
                    chosen = defs
                if not chosen:
                    chosen = [d for d in defs if d[0] == src_p and d[1] != caller_sym]
                for tgt_p, tgt_sym in chosen:
                    if tgt_p == src_p and tgt_sym == caller_sym:
                        continue
                    callers_map[tgt_p].add((src_p, caller_sym, caller_line, tgt_sym))

    # 3. Link tests -> source files
    for f in files:
        t_path = f["path"]
        if not f.get("is_test"):
            continue
        test_funcs = sorted({
            s["name"] for s in (f.get("symbols") or ())
            if s.get("is_test")
        })
        targets: set[str] = set()
        # (a) Imported non-test source files
        for tgt in import_files_map.get(t_path, set()):
            if not by_path[tgt].get("is_test"):
                targets.add(tgt)
        # (b) Filename convention (test_foo.py / foo_test.go / foo.test.ts)
        for st in _test_stem_candidates(t_path):
            for cand in by_stem.get(st, []):
                if cand != t_path and not by_path[cand].get("is_test"):
                    targets.add(cand)
        # (c) Calls to symbols defined in non-test files in same dir or unique in repo
        for sym in f.get("symbols") or ():
            for callee in sym.get("calls") or ():
                short_c = callee.rsplit(".", 1)[-1].rsplit("::", 1)[-1]
                defs = sym_defs.get(callee) or sym_defs.get(short_c) or []
                same_dir_defs = [
                    d[0] for d in defs
                    if not by_path[d[0]].get("is_test")
                    and str(Path(d[0]).parent).replace("\\", "/") == str(Path(t_path).parent).replace("\\", "/")
                ]
                for tgt in same_dir_defs:
                    targets.add(tgt)
        for tgt in targets:
            bucket = tests_map[tgt].setdefault(t_path, set())
            bucket.update(test_funcs)

    for f in files:
        p = f["path"]
        f["import_files"] = sorted(import_files_map.get(p, set()))
        f["imported_by"] = sorted(imported_by_map.get(p, set()))
        f["callers"] = [
            {"file": cp, "symbol": cs, "line": cl, "target": ts}
            for cp, cs, cl, ts in sorted(callers_map.get(p, set()))
        ][:30]
        f["tests"] = [
            {"file": tp, "functions": sorted(fns)[:15]}
            for tp, fns in sorted(tests_map.get(p, {}).items())
        ][:15]


def load_extra_skips(root: Path) -> set:
    """Read .graphifyignore from project root: one dir name per line, # for comments."""
    fp = root / ".graphifyignore"
    if not fp.exists():
        return set()
    extra = set()
    for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            extra.add(line)
    return extra


def _newest_source_mtime(root: Path):
    """Newest mtime among indexable files - drives --incremental (audit F39)."""
    skip_dirs = SKIP_DIRS | load_extra_skips(root)
    newest = None
    for r, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip_dirs and not d.startswith('.')]
        for fn in fns:
            fp = Path(r) / fn
            if fp.is_symlink() or fp.suffix in SKIP_EXTS:
                continue
            try:
                mt = fp.stat().st_mtime
            except OSError:
                continue
            if newest is None or mt > newest:
                newest = mt
    return newest


def _strip_derived(node: dict) -> dict:
    """Return a clean copy of a file node without cross-file derived links."""
    return {
        k: v for k, v in node.items()
        if k not in ("import_files", "imported_by", "callers", "tests")
    }


def _load_cache_entries(cache_path: Path | None, prev_graph: dict | None) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    if isinstance(prev_graph, dict):
        for f in prev_graph.get("files") or ():
            if isinstance(f, dict) and f.get("path") and f.get("sha256"):
                entries[f["path"]] = {"sha256": f["sha256"], "node": _strip_derived(f)}
        return entries
    if cache_path is not None and cache_path.is_file():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            raw_files = data.get("files") if isinstance(data, dict) else None
            if isinstance(raw_files, dict):
                for p, item in raw_files.items():
                    if isinstance(item, dict) and item.get("sha256") and isinstance(item.get("node"), dict):
                        entries[p] = {"sha256": item["sha256"], "node": _strip_derived(item["node"])}
            elif isinstance(raw_files, list):
                for f in raw_files:
                    if isinstance(f, dict) and f.get("path") and f.get("sha256"):
                        entries[f["path"]] = {"sha256": f["sha256"], "node": _strip_derived(f)}
        except (OSError, ValueError, TypeError):
            pass
    return entries


def build(
    root: Path,
    *,
    cache_path: Path | None = None,
    prev_graph: dict | None = None,
) -> dict:
    root = Path(root)
    skip_dirs = SKIP_DIRS | load_extra_skips(root)
    cached = _load_cache_entries(cache_path, prev_graph)
    new_cache: dict[str, dict] = {}
    cache_hits = 0
    cache_misses = 0

    files, dirs, total = [], {}, 0
    for r, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in skip_dirs and not d.startswith('.'))
        rp = Path(r)
        rel_dir = str(rp.relative_to(root)).replace("\\", "/")
        df = []
        for fn in sorted(fns):
            fp = rp / fn
            if cache_path is not None and fp.resolve() == cache_path.resolve():
                continue
            try:
                if (fp.is_symlink() or fp.suffix in SKIP_EXTS
                        or fp.stat().st_size > 5_000_000):
                    continue
                size = fp.stat().st_size
            except OSError:
                continue

            rel = str(fp.relative_to(root)).replace("\\", "/")
            if size <= MAX_SIZE and fp.suffix in TEXT_EXTS:
                try:
                    raw = fp.read_bytes()
                except OSError:
                    continue
                digest = _sha256_bytes(raw)
                hit = cached.get(rel)
                if hit and hit.get("sha256") == digest:
                    n = dict(hit["node"])
                    n["size"] = size
                    cache_hits += 1
                else:
                    src = raw.decode("utf-8", errors="ignore")
                    parsed = _parse_source(fp.suffix, rel, src)
                    n = {
                        "path": rel,
                        "size": size,
                        "ext": fp.suffix,
                        "sha256": digest,
                        **parsed,
                    }
                    cache_misses += 1
                new_cache[rel] = {"sha256": digest, "node": _strip_derived(n)}
            else:
                n = {
                    "path": rel, "size": size, "ext": fp.suffix,
                    "imports": [], "exports": [], "summary": "",
                }
            files.append(n)
            df.append(n["path"])
            total += n["size"]
        if df:
            dirs[rel_dir] = df

    if cache_path is not None:
        cache_payload = json.dumps({"version": 2, "files": new_cache}, ensure_ascii=False)
        m.write_atomic(cache_path, cache_payload)

    # Hard byte cap (audit F20): keep code files first, then smallest non-code files.
    full_count = len(files)
    code = sorted((f for f in files if f["ext"] in CODE_EXTS), key=lambda f: f["path"])
    noncode = sorted((f for f in files if f["ext"] not in CODE_EXTS),
                     key=lambda f: (f.get("size", 0), f["path"]))
    kept, budget = [], 0
    for f in code + noncode:
        node_sz = len(json.dumps(f, ensure_ascii=False).encode("utf-8")) + 2
        if kept and (len(kept) >= MAX_FILES or budget + node_sz > MAX_GRAPH_BYTES):
            continue
        kept.append(f)
        budget += node_sz
    truncated = len(kept) < full_count
    files = sorted(kept, key=lambda f: f["path"])
    _link_graph(files)

    keptpaths = {f["path"] for f in files}
    dirs = {d: [p for p in ps if p in keptpaths] for d, ps in dirs.items()}
    dirs = {d: ps for d, ps in sorted(dirs.items()) if ps}

    ext_counts: dict[str, int] = {}
    for f in files:
        ext_counts[f["ext"]] = ext_counts.get(f["ext"], 0) + 1
    code_bytes = sum(f["size"] for f in files if f["ext"] in CODE_EXTS)

    result = {
        "generated": datetime.now().isoformat(),
        "project": root.name,
        "stats": {
            "total_files": len(files),
            "total_size_kb": round(total / 1024, 1),
            "top_extensions": sorted(ext_counts.items(), key=lambda x: (-x[1], x[0]))[:5],
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
        },
        "structure": {d: len(ps) for d, ps in dirs.items()},
        "files": files,
        "claude_instructions": (
            "Use this graph to navigate the project. "
            "files[] lists each file's path, imports, exports, symbols, calls, callers, and tests. "
            "structure{} maps folders to their file counts. "
            "Read a specific file only when you need its full code."
        ),
    }
    graph_bytes = len(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    result["stats"]["graph_kb"] = round(graph_bytes / 1024, 1)
    result["stats"]["savings_vs_full_read"] = round(total / graph_bytes, 1) if graph_bytes else None
    result["stats"]["savings_vs_code_only"] = round(code_bytes / graph_bytes, 1) if graph_bytes else None
    if truncated:
        result["stats"]["truncated_to"] = len(files)
        result["stats"]["truncated_by"] = ("file cap" if len(files) >= MAX_FILES else "byte cap")
        result["stats"]["caps"] = {"max_files": MAX_FILES, "max_graph_bytes": MAX_GRAPH_BYTES}
        result["stats"]["full_file_count"] = full_count
    return result


def _cap_text(text: str, max_chars: int) -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    if max_chars <= 16:
        return text[:max_chars]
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


def _match_seeds(target: str, files: list[dict]) -> tuple[list[str], list[tuple[str, dict]]]:
    """Return deterministically matched (file_paths, (file_path, symbol_dict) pairs)."""
    q = (target or "").strip().replace("\\", "/")
    if not q:
        return [], []
    if q.startswith("./"):
        q = q[2:]
    q_low = q.lower()

    # 1. Exact file path / basename / stem
    exact_files = [f["path"] for f in files if f["path"] == q or f["path"].lower() == q_low]
    if exact_files:
        return sorted(exact_files), []
    base_files = [f["path"] for f in files if Path(f["path"]).name.lower() == q_low]
    if base_files:
        return sorted(base_files), []

    # 2. Exact symbol match (case-sensitive then case-insensitive)
    sym_exact: list[tuple[str, dict]] = []
    sym_ci: list[tuple[str, dict]] = []
    for f in files:
        for s in f.get("symbols") or ():
            name = s.get("name") or ""
            short = s.get("short_name") or ""
            if name == q or short == q:
                sym_exact.append((f["path"], s))
            elif name.lower() == q_low or short.lower() == q_low:
                sym_ci.append((f["path"], s))
    if sym_exact:
        sym_exact.sort(key=lambda x: (x[0], x[1].get("line", 0), x[1].get("name", "")))
        return sorted({x[0] for x in sym_exact}), sym_exact
    if sym_ci:
        sym_ci.sort(key=lambda x: (x[0], x[1].get("line", 0), x[1].get("name", "")))
        return sorted({x[0] for x in sym_ci}), sym_ci

    # 3. Stem match on code files
    stem_files = [
        f["path"] for f in files
        if Path(f["path"]).stem.lower() == q_low and f.get("ext") in CODE_EXTS
    ]
    if stem_files:
        return sorted(stem_files), []

    # 4. Substring fallback on symbol names or paths
    sub_syms: list[tuple[str, dict]] = []
    sub_files: set[str] = set()
    for f in files:
        if q_low in f["path"].lower():
            sub_files.add(f["path"])
        for s in f.get("symbols") or ():
            if q_low in (s.get("name") or "").lower():
                sub_syms.append((f["path"], s))
                sub_files.add(f["path"])
    sub_syms.sort(key=lambda x: (x[0], x[1].get("line", 0), x[1].get("name", "")))
    return sorted(sub_files), sub_syms[:10]


def query(
    symbol_or_file: str,
    hops: int = 2,
    max_chars: int = 1200,
    *,
    graph: dict | None = None,
    root: Path | str | None = None,
) -> str:
    """Return a deterministic, strictly budget-bounded AST neighborhood summary.

    Contains signatures, line numbers, imports, callers/callees, and linked tests.
    Byte-identical across calls when the repo contents have not changed.
    """
    if max_chars <= 0 or not symbol_or_file or not str(symbol_or_file).strip():
        return ""
    if graph is None:
        r = Path(root) if root is not None else Path.cwd()
        gj = r / "graph.json"
        if gj.is_file():
            try:
                graph = json.loads(gj.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                graph = build(r)
        else:
            graph = build(r)

    files = sorted((graph.get("files") or []), key=lambda f: f.get("path", ""))
    if not files:
        return ""
    by_path = {f["path"]: f for f in files}
    seed_files, seed_syms = _match_seeds(str(symbol_or_file), files)
    if not seed_files:
        return ""

    hops = max(0, int(hops))
    # BFS over file-level neighborhood (imports, imported_by, callers, tests)
    dist: dict[str, int] = {p: 0 for p in seed_files}
    q: deque[str] = deque(sorted(seed_files))
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= hops:
            continue
        node = by_path.get(cur)
        if not node:
            continue
        neighbors: set[str] = set()
        neighbors.update(node.get("import_files") or ())
        neighbors.update(node.get("imported_by") or ())
        for c in node.get("callers") or ():
            if c.get("file"):
                neighbors.add(c["file"])
        for t in node.get("tests") or ():
            if t.get("file"):
                neighbors.add(t["file"])
        for nb in sorted(neighbors):
            if nb in by_path and nb not in dist:
                dist[nb] = d + 1
                q.append(nb)

    lines: list[str] = []
    primary = seed_files[0]
    pnode = by_path[primary]
    plines = pnode.get("lines")
    header = f"[AST Graph] {primary}" + (f" ({plines}L)" if plines else "")
    lines.append(header)

    # Primary symbols (matched symbol first if symbol query)
    sym_filter = {s.get("name") for fp, s in seed_syms if fp == primary}
    primary_syms = list(pnode.get("symbols") or ())
    if sym_filter:
        ordered_syms = [s for s in primary_syms if s.get("name") in sym_filter]
        if hops >= 1:
            ordered_syms.extend(s for s in primary_syms if s.get("name") not in sym_filter)
    else:
        ordered_syms = primary_syms

    if ordered_syms:
        lines.append("Symbols:")
        for s in ordered_syms[:12]:
            ln = s.get("line", 0)
            eln = s.get("end_line", ln)
            span = f"L{ln}-{eln}" if eln and eln != ln else f"L{ln}"
            lines.append(f"- {span}: {s.get('signature') or s.get('name')}")

    # Imports / Imported by (hop >= 1)
    if hops >= 1:
        imps = list(pnode.get("imports") or ())
        if imps:
            lines.append("Imports: " + ", ".join(imps[:10]))
        imp_by = list(pnode.get("imported_by") or ())
        if imp_by:
            lines.append("Imported by: " + ", ".join(imp_by[:10]))

        # Callees of focused symbols
        call_lines = []
        for s in ordered_syms[:8]:
            scalls = s.get("calls") or []
            if scalls:
                call_lines.append(f"- {s['name']} -> {', '.join(scalls[:8])}")
        if call_lines:
            lines.append("Calls:")
            lines.extend(call_lines)

        # Reverse callers
        callers = list(pnode.get("callers") or ())
        if callers:
            lines.append("Callers:")
            for c in callers[:10]:
                lines.append(f"- {c['file']}:{c['symbol']} (L{c['line']}) -> {c['target']}")

        # Linked tests
        tests = list(pnode.get("tests") or ())
        if tests:
            lines.append("Tests:")
            for t in tests[:8]:
                fn_s = ", ".join(t.get("functions") or [])
                lines.append(f"- {t['file']}" + (f": {fn_s}" if fn_s else ""))

    # Multi-hop neighbors (sorted by distance then path)
    if hops >= 1:
        for h_lvl in range(1, hops + 1):
            hop_files = sorted(p for p, d in dist.items() if d == h_lvl and p != primary)
            if not hop_files:
                continue
            lines.append(f"Hop {h_lvl}:")
            for hp in hop_files[:8]:
                hn = by_path[hp]
                hsyms = [f"L{s['line']} {s['signature']}" for s in (hn.get("symbols") or [])[:3]]
                if hsyms:
                    lines.append(f"- {hp}: " + "; ".join(hsyms))
                else:
                    lines.append(f"- {hp} ({hn.get('summary') or hn.get('ext', '')})")

    return _cap_text("\n".join(lines), max_chars)


def main():
    raw_args = sys.argv[1:]
    flags = {a for a in raw_args if a.startswith("--")}
    query_target = None
    hops = 2
    max_chars = 1200
    pos_args = []
    i = 0
    while i < len(raw_args):
        a = raw_args[i]
        if a == "--query" and i + 1 < len(raw_args):
            query_target = raw_args[i + 1]
            i += 2
            continue
        if a == "--hops" and i + 1 < len(raw_args):
            hops = int(raw_args[i + 1])
            i += 2
            continue
        if a == "--max-chars" and i + 1 < len(raw_args):
            max_chars = int(raw_args[i + 1])
            i += 2
            continue
        if not a.startswith("--"):
            pos_args.append(a)
        i += 1

    root = Path(pos_args[0]).resolve() if pos_args else Path.cwd()

    # Guard: never graph a projects root itself (audit F22 - 8.6 MB dump).
    _norm_root = str(root).rstrip("\\/").lower()
    for _g in GUARDED_ROOTS:
        try:
            _gn = str(_g.resolve()).rstrip("\\/").lower()
        except OSError:
            continue
        if _norm_root == _gn:
            print(f"[graphify] refusing to graph the projects root {root} - pass a "
                  f"project subdir", file=sys.stderr)
            sys.exit(2)
    if not GUARDED_ROOTS and _looks_like_projects_root(root):
        print(f"[graphify] {root} looks like a projects root (several sibling git "
              f"repos, no .git of its own) - pass a project subdir", file=sys.stderr)
        sys.exit(2)

    # Guard: never graph the memory vault itself (audit M6).
    if (root / ".processed_sessions.json").exists() or (
            (root / "Index.md").exists() and (root / "Context").is_dir()
            and (root / "Sessions").is_dir()):
        print(f"[graphify] refusing to graph the memory vault {root}", file=sys.stderr)
        sys.exit(2)

    if query_target is not None:
        print(query(query_target, hops=hops, max_chars=max_chars, root=root))
        return

    out = root / "graph.json"
    prev_graph = None
    if "--incremental" in flags and out.exists():
        newest = _newest_source_mtime(root)
        if newest is not None and out.stat().st_mtime >= newest:
            print(f"[graphify] {root.name}: up to date - skipped", file=sys.stderr)
            return
        try:
            prev_graph = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            prev_graph = None

    print(f"[graphify] Scanning: {root}", file=sys.stderr)
    graph = build(root, prev_graph=prev_graph)
    m.write_atomic(out, json.dumps(graph, ensure_ascii=False))
    s = graph["stats"]
    note = (f" (truncated from {s['full_file_count']} by the {s['truncated_by']})"
            if s.get("truncated_to") else "")
    print(f"[graphify] Done: {s['total_files']} files{note}, {s['graph_kb']} KB, "
          f"~{s['savings_vs_full_read']}x vs full read → graph.json", file=sys.stderr)


if __name__ == "__main__":
    main()
