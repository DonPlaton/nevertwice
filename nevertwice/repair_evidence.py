"""Source-verified R1 repair into a new disposable vault copy, never in place.

Run ``python -m nevertwice.repair_evidence --help``. A binding manifest identifies
each suspect episode's original UTF-8 transcript, SHA256 and session date. Only
exact matches to the current deterministic projection authorize a repair. This
does not re-extract typed notes or certify unrelated historical model claims.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import episodic, episodic_store, store_state, temporal

_STATUS = re.compile(r" \[relationship status: single\]")
_AGENCY = re.compile(r"I \([A-Za-z0-9_-]+; [A-Za-z0-9_-]+ has not chosen or considered this agency\) ")
_PROTECTED = (Path("D:/Obsidian/Claude_Memory"), Path("D:/Nevertwice_Conservation/2026-09-25"))


def _suspect(text: str) -> bool:
    return bool(_STATUS.search(text) or _AGENCY.search(text))


def _exclude_protected(path: Path) -> None:
    if any(path == p.absolute() or path.is_relative_to(p.absolute()) for p in _PROTECTED):
        raise ValueError("conserved memory is excluded")


def _plain_path(value: Path) -> Path:
    path = Path(value).absolute()
    _exclude_protected(path)
    for part in (path, *path.parents):
        if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
            raise ValueError("copy repair refuses linked paths")
    resolved = path.resolve()
    _exclude_protected(resolved)
    return resolved


def _fingerprint(root: Path) -> dict:
    result = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] == ".git":
            continue
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError("copy repair refuses linked paths")
        if path.is_file():
            result[rel.as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def _project(binding: dict, base: Path, engine) -> list[str]:
    path = _plain_path(base / binding["transcript"])
    if not path.is_file():
        raise ValueError("original transcript is missing or linked")
    raw = path.read_bytes()
    expected = binding["sha256"]
    if (not isinstance(expected, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)
            or hashlib.sha256(raw).hexdigest() != expected.lower()):
        raise ValueError("original transcript SHA256 mismatch")
    day = binding["date"]
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("binding requires the original session date")
    text = temporal.resolve_relative_dates(engine.strip_injected_boilerplate(raw.decode("utf-8")), day)
    text = re.sub(r"\blast\s+(?:saturday|sunday)\s+\[(\d{4}-\d{2}-\d{2})\]",
                  f"on \\1 (the weekend before {day})", text, flags=re.I)
    return [engine.redact_secrets(chunk) for chunk in episodic.extract_episodic_chunks(text, session_date=day)]


def _plan(cache: dict, canonical: dict, bindings: dict, base: Path, engine) -> tuple[dict, list]:
    entries = {s: dict(row) if isinstance(row, dict) else row for s, row in cache.items()}
    for stem, row in canonical.items():
        entries[stem] = {**entries.get(stem, {}), **row}
    repairs = []
    for stem, row in entries.items():
        if not stem.startswith("episode-") or not isinstance(row, dict) or not _suspect(row.get("desc", "")):
            continue
        if stem not in bindings:
            raise ValueError(f"suspect episode has no source binding: {stem}")
        chunks = _project(bindings[stem], base, engine)
        body = row["desc"]
        if body in chunks:  # A literal label in the original is retained verbatim.
            continue
        corrected = _AGENCY.sub("I ", _STATUS.sub("", body))
        if chunks.count(corrected) != 1:
            raise ValueError(f"repair is not an unambiguous exact source projection: {stem}")
        row["desc"] = corrected
        repairs.append({"stem": stem, "before_sha256": hashlib.sha256(body.encode()).hexdigest(),
                        "after_sha256": hashlib.sha256(corrected.encode()).hexdigest(),
                        "transcript_sha256": bindings[stem]["sha256"]})
    return entries, repairs


def repair_copy(source_copy: Path, output: Path, manifest: Path, *, apply: bool = False, engine=None) -> dict:
    """Audit by default. Apply publishes a complete new copy or raises without publishing.

    ``engine`` is an isolated tooling host, not a running multi-threaded service.
    A failed staging directory is retained for inspection. No LLM calls, Git
    commands or remote embedding providers are used by this operation.
    """
    source, output, manifest = (_plain_path(p) for p in (source_copy, output, manifest))
    for path in (source, output, manifest):
        _exclude_protected(path)
    if not source.is_dir() or source == output or output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("source and output must be separate directories")
    if output.exists():
        raise ValueError("output already exists; it will not be overwritten")
    if (source / ".lock").exists():
        raise ValueError("source copy has a writer lock; take a quiescent copy first")
    manifest_bytes = manifest.read_bytes()
    data = json.loads(manifest_bytes)
    if data.get("schema") != 1 or not isinstance(data.get("episodes"), dict):
        raise ValueError("unsupported source binding manifest")
    before = _fingerprint(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=output.name + ".staging-", dir=output.parent))
    shutil.copytree(source, staging, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git"))
    if engine is None:
        from . import memory_hook as engine
    previous = engine.VAULT
    try:
        engine._rebase_vault(staging)
        cache = engine.load_embed_cache()
        canonical = episodic_store.load(staging)
        owners = {}
        for stem, row in canonical.items():
            path = staging / row["episode_source"]
            _, owner, _ = episodic_store._read(path)
            if re.fullmatch(r"[0-9a-f]{32}-[0-9a-f]{16}\.md", path.name) and (
                    path.name != f"{owner}-{episodic_store._digest(stem)[:16]}.md"):
                raise ValueError(f"canonical filename conflicts with its identity: {stem}")
            owners[stem] = owner
        # A canonical source's deletion is authoritative, as in embed_index's
        # rebuild path. Do not turn its stale derived row into fresh evidence.
        orphaned = [s for s, r in cache.items() if s.startswith("episode-")
                    and isinstance(r, dict) and r.get("episode_source") and s not in canonical]
        orphan_set = set(orphaned)
        current = {s: r for s, r in cache.items() if s not in orphan_set}
        entries, repairs = _plan(current, canonical, data["episodes"], manifest.parent, engine)
        report = {"schema": 1, "source_files": before, "repairs": len(repairs), "changes": repairs,
                  "staging_copy": str(staging),
                  "discarded_index_entries": orphaned,
                  "vectors_recomputed": 0, "llm_calls": 0, "applied": apply}
        if not apply:
            return report
        # Regenerate a vector only when its embedding input changed. Never silently
        # drop a previously valid vector or relabel unchanged entries' vector space.
        for stem, row in entries.items():
            old = cache.get(stem, {})
            if not isinstance(row, dict) or not old.get("vec"):
                continue
            if all(old.get(k) == row.get(k) for k in ("title", "desc", "prevention")):
                continue
            if (engine.EMBED_PROVIDER != "ollama" or not engine.load_embed_meta().get("model")
                    or not engine.embed_cache_usable()):
                raise ValueError("changed vector requires the original available embedding space")
            vec = engine.embed_text(f"{row['title']}\n{row['desc']}\n{row.get('prevention', '')}".strip(),
                                    kind=engine.doc_embed_kind(), project=row.get("project"))
            if (not isinstance(vec, list) or len(vec) != len(old["vec"]) or not vec
                    or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in vec)):
                raise ValueError("embedding unavailable or incompatible; no repaired copy published")
            row["vec"] = vec
            report["vectors_recomputed"] += 1
        canonical = episodic_store.preserve_legacy(staging, entries, canonical)
        for stem, source_row in canonical.items():
            row = entries[stem]
            path = staging / source_row["episode_source"]
            owner = owners.get(stem)
            if owner is None:
                _, owner, _ = episodic_store._read(path)
            episodic_store._write(staging, stem, owner, row, source_row["episode_source"])
            row["episode_source"] = source_row["episode_source"]
        if not engine.save_embed_cache(entries, put=entries, delete=orphaned):
            raise OSError("repaired index snapshot could not be saved")
        count = engine._sibling("index_sqlite").build()
        if count != sum(isinstance(row, dict) for row in entries.values()):
            raise ValueError("rebuilt index did not retain every entry")
        if episodic_store.load(staging).keys() != canonical.keys():
            raise ValueError("canonical identity verification failed")
        if _fingerprint(source) != before or (source / ".lock").exists():
            raise ValueError("source changed during repair; no output published")
        if manifest.read_bytes() != manifest_bytes:
            raise ValueError("source bindings changed during repair")
        for stem, row in entries.items():
            if stem in data["episodes"] and (_suspect(cache.get(stem, {}).get("desc", ""))
                                             or any(r["stem"] == stem for r in repairs)):
                _project(data["episodes"][stem], manifest.parent, engine)
        store_state.write_atomic(staging / "repair-evidence-report.json", json.dumps(report, indent=2))
        os.rename(staging, output)  # An existing destination is never replaced.
        return report
    finally:
        engine._rebase_vault(previous)
        # Even an audit leaves the inspected staging copy available for review.


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-copy", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--apply", action="store_true", help="publish the new copy; default is audit only")
    args = parser.parse_args(argv)
    # The CLI is a fresh tooling process; never inherit active host/provider paths.
    for key in list(os.environ):
        if key.startswith(("NEVERTWICE_", "CLAUDE_MEMORY_", "ANAMNESIS_")):
            del os.environ[key]
    os.environ.update(NEVERTWICE_VAULT=str(args.source_copy.resolve()), NEVERTWICE_HOME=str(args.output.resolve()),
                      NEVERTWICE_ENV_FILE=str(args.output.resolve() / "absent.env"), NEVERTWICE_DOTENV="explicit",
                      NEVERTWICE_PROJECTS_ROOT=str(args.output.resolve() / "transcripts"), NEVERTWICE_CLOUD="none",
                      NEVERTWICE_GIT_PUSH="0", NEVERTWICE_GIT_HOUSEKEEPING="0")
    try:
        report = repair_copy(args.source_copy, args.output, args.sources, apply=args.apply)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"error": str(exc), "published": False}))
        return 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
