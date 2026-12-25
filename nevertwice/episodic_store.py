"""Canonical episodic evidence in Markdown; vectors remain disposable indexes.

Callers hold the existing vault writer lock. This module does no model work and
knows no configured vault path. JSON scalars in frontmatter keep the format
unambiguous without adding a YAML dependency; the body is the exact redacted text.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

try:
    from . import store_state
except ImportError:  # flat hook/script execution
    import store_state

_STEM = re.compile(r"episode-[A-Za-z0-9_-]+\Z")
_FRAGMENT_STEM = re.compile(r"episode-src-([0-9a-f]{32})-[0-9a-f]{32}\Z")
_FIELDS = ("ntype", "project", "title", "prevention")
_FRAGMENT_FIELDS = {"role", "timestamp", "block_index", "part_index", "tool_use_id", "is_error"}
USER_FRAGMENT_TITLE = "User source"
TOOL_FRAGMENT_TITLE = "Successful tool observation"
FRAGMENT_TYPE = "source"
_EPISODE_RULE = "*.md -text"
INITIAL_EPISODE_ATTRIBUTES = "# Preserve exact episodic evidence bytes on Git checkout.\n" + _EPISODE_RULE + "\n"


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _fragment_stem(owner: str, project: str, metadata: dict, text: str) -> str:
    payload = json.dumps([project, metadata, text], ensure_ascii=False, sort_keys=True)
    return f"episode-src-{owner}-{_digest(payload)}"


def _validate_fragment(stem: str, owner: str, entry: dict) -> None:
    meta = entry.get("source_fragment")
    if (not isinstance(meta, dict) or not _FRAGMENT_FIELDS <= set(meta)
            or set(meta) - _FRAGMENT_FIELDS - {"artifact", "session_note"}
            or meta.get("role") not in ("user", "tool")
            or not isinstance(meta.get("timestamp"), str)
            or any(type(meta.get(k)) is not int or meta[k] < 0 for k in ("block_index", "part_index"))
            or (meta["tool_use_id"] is not None and not isinstance(meta["tool_use_id"], str))
            or (meta["is_error"] is not None and type(meta["is_error"]) is not bool)
            or ("artifact" in meta and (meta["role"] != "tool" or not isinstance(meta["artifact"], str)
                                        or not meta["artifact"] or not meta["artifact"].isprintable()))
            or ("session_note" in meta and (not isinstance(meta["session_note"], str)
                                            or not meta["session_note"]))
            or (meta["role"] == "user" and (meta["tool_use_id"] is not None or meta["is_error"] is not None))
            or stem != _fragment_stem(owner, entry["project"], meta, entry["desc"])):
        raise ValueError("invalid source fragment")


def _validate(stem: str, owner: str, entry: dict) -> None:
    if not isinstance(stem, str) or not _STEM.fullmatch(stem):
        raise ValueError("invalid episode identity")
    if not isinstance(owner, str) or not re.fullmatch(r"[0-9a-f]{32}", owner):
        raise ValueError("invalid episode session identity")
    if not isinstance(entry, dict) or any(not isinstance(entry.get(k), str)
                                          for k in (*_FIELDS, "desc")):
        raise ValueError("invalid episode text metadata")
    if _FRAGMENT_STEM.fullmatch(stem) or "source_fragment" in entry:
        if entry["ntype"] not in (FRAGMENT_TYPE, "pattern"):
            raise ValueError("invalid source fragment type")
        _validate_fragment(stem, owner, entry)
    elif entry["ntype"] not in ("pattern", "mistake", "decision"):
        raise ValueError("invalid episode note type")
    if "confidence" in entry:
        c = entry["confidence"]
        if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or not 0 <= c <= 1:
            raise ValueError("invalid episode confidence")
    if "recurrence" in entry:
        r = entry["recurrence"]
        if isinstance(r, bool) or not isinstance(r, int) or r < 1:
            raise ValueError("invalid episode recurrence")


def _read(path: Path) -> tuple[str, str, dict]:
    try:
        raw = path.read_bytes().decode("utf-8")
        match = re.fullmatch(r"---\r?\n(.*?)\r?\n---\r?\n(.*)", raw, re.S)
        if not match:
            raise ValueError("missing episode frontmatter")
        header, body = match.groups()
        meta = {}
        for raw_line in header.split("\n"):
            line = raw_line.rstrip("\r")
            key, value = line.split(":", 1)
            if key in meta:
                raise ValueError("duplicate episode metadata")
            meta[key] = json.loads(value)
        if set(meta) != {"schema", "stem", "session", "entry"} or type(meta["schema"]) is not int or meta["schema"] != 1:
            raise ValueError("unsupported episode schema")
        entry = meta["entry"]
        if not isinstance(entry, dict) or any(k in entry for k in ("desc", "vec", "episode_source")):
            raise ValueError("invalid episode metadata fields")
        entry = {**entry, "desc": body}
        _validate(meta["stem"], meta["session"], entry)
        return meta["stem"], meta["session"], entry
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid episodic source {path.name}: {exc}") from exc


def _ensure_episode_attributes(vault: Path) -> None:
    # Git's autocrlf can otherwise rewrite both metadata and evidence on checkout.
    # A directory-local rule preserves exact bytes without changing global Git
    # settings or disabling normal text diffs. Keep any existing custom rules.
    attributes = vault / "Episodes" / ".gitattributes"
    prior = attributes.read_text(encoding="utf-8") if attributes.exists() else ""
    if not prior:
        store_state.write_atomic(attributes, INITIAL_EPISODE_ATTRIBUTES)
    elif prior.splitlines()[-1] != _EPISODE_RULE:
        store_state.write_atomic(attributes, prior.rstrip("\r\n") + "\n" + _EPISODE_RULE + "\n")


def _write(vault: Path, stem: str, owner: str, entry: dict, source: str | None = None) -> str:
    _validate(stem, owner, entry)
    _ensure_episode_attributes(vault)
    source = source or f"Episodes/{owner}-{_digest(stem)[:16]}.md"
    path = vault / source
    fields = {k: v for k, v in entry.items() if k not in ("desc", "vec", "episode_source")}
    meta = {"schema": 1, "stem": stem, "session": owner, "entry": fields}
    text = "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False, allow_nan=False)}"
                                    for k, v in meta.items()) + "\n---\n" + entry["desc"]
    if not path.exists() or path.read_bytes() != text.encode("utf-8"):
        store_state.write_atomic(path, text)
    return source


def load(vault: Path) -> dict[str, dict]:
    """Validate every source before a caller changes any live index generation."""
    records = {}
    for path in sorted((vault / "Episodes").glob("*.md")):
        stem, _, entry = _read(path)
        if stem in records:
            raise ValueError(f"Duplicate episodic source identity: {stem}")
        records[stem] = {**entry, "episode_source": path.relative_to(vault).as_posix()}
    return records


def persist_source_fragments(vault: Path, session_id: str, project: str, fragments: list,
                             *, session_note: str | None = None) -> list:
    """Publish redacted event excerpts under the existing vault writer lease."""
    owner = _digest(json.dumps([project, session_id], ensure_ascii=False))
    directory = vault.resolve() / "Episodes"
    if (vault / "Episodes").resolve() != directory:
        raise ValueError("source fragment directory is redirected")
    planned = {}
    for fragment in fragments:
        metadata = {key: fragment[key] for key in sorted(_FRAGMENT_FIELDS)}
        if "artifact" in fragment:
            metadata["artifact"] = fragment["artifact"]
        if session_note is not None:
            metadata["session_note"] = session_note
        metadata = dict(sorted(metadata.items()))
        text = fragment["text"]
        stem = _fragment_stem(owner, project, metadata, text)
        rel = f"Episodes/{owner}-{_digest(stem)[:16]}.md"
        path = vault / rel
        if path.resolve() != directory / path.name:
            raise ValueError("source fragment path is redirected")
        if metadata["role"] == "user":
            title = USER_FRAGMENT_TITLE
        elif metadata["is_error"] is False and metadata["tool_use_id"]:
            title = TOOL_FRAGMENT_TITLE
        else:
            title = "Other tool observation"
        entry = dict(ntype=FRAGMENT_TYPE, project=project, title=title, desc=text, prevention="",
                     source_fragment=metadata)
        _validate(stem, owner, entry)
        published = path.exists()
        if published:
            existing_stem, existing_owner, existing = _read(path)
            if (existing_stem, existing_owner, {**existing, "ntype": FRAGMENT_TYPE}) != (stem, owner, entry):
                raise ValueError("source fragment identity conflicts with existing evidence")
            entry = existing
        planned[stem] = (entry, rel, published)
    result = []
    for stem, (entry, rel, published) in planned.items():
        if published:
            # A validated source may have a different, equally valid wire format.
            _ensure_episode_attributes(vault)
        else:
            _write(vault, stem, owner, entry, rel)
        result.append((stem, FRAGMENT_TYPE, project, entry["title"], entry["desc"], "", None,
                       {"episode_source": rel, "source_fragment": entry["source_fragment"]}))
    return result


def find_source_fragment(vault: Path, stem: str, project: str) -> dict | None:
    """Read the canonical excerpt directly; never consult a client's journal."""
    match = _FRAGMENT_STEM.fullmatch(stem)
    if match is None:
        return None
    owner = match[1]
    rel = f"Episodes/{owner}-{_digest(stem)[:16]}.md"
    path = vault / rel
    try:
        if path.resolve() != vault.resolve() / rel:
            return None
        identity, found_owner, entry = _read(path)
    except (OSError, ValueError):
        return None
    if (identity, found_owner, entry["project"]) != (stem, owner, project):
        return None
    return {**entry, "episode_source": rel}


def find(vault: Path, stem: str) -> dict | None:
    """Read one canonical identity; abstain on missing, unsafe or conflicting sources.

    Standard filenames carry a stem hash. Renamed Markdown is also checked, without
    loading every standard source body or depending on disposable index provenance.
    """
    if not isinstance(stem, str) or not _STEM.fullmatch(stem):
        return None
    try:
        root = vault.resolve() / "Episodes"
        paths = tuple((vault / "Episodes").glob("*.md"))
    except OSError:
        return None
    suffix = "-" + _digest(stem)[:16] + ".md"
    found = []
    for path in paths:
        standard = re.fullmatch(r"([0-9a-f]{32})-[0-9a-f]{16}\.md", path.name)
        if standard and not path.name.endswith(suffix):
            continue
        try:
            if path.is_symlink() or not path.resolve().is_relative_to(root):
                continue
            identity, owner, entry = _read(path)
            if standard and standard[1] != owner:
                return None
        except (OSError, ValueError):
            if standard:
                return None
            continue
        if identity == stem:
            found.append({**entry, "episode_source": path.relative_to(vault).as_posix()})
    return found[0] if len(found) == 1 else None


def _context_frame(entry: dict) -> dict | None:
    """Validate optional context without invalidating the canonical evidence body."""
    frame = entry.get("episode_context")
    if not isinstance(frame, dict) or set(frame) != {"capture", "position", "previous", "next"}:
        return None
    capture, position = frame["capture"], frame["position"]
    if (not isinstance(capture, str) or not re.fullmatch(r"[0-9a-f]{64}", capture)
            or type(position) is not int or position < 0):
        return None
    if any(target is not None and (not isinstance(target, str) or not _STEM.fullmatch(target))
           for target in (frame["previous"], frame["next"])):
        return None
    return frame


def context_neighbors(vault: Path, stems, project: str | None = None) -> dict[str, list[dict]]:
    """Verified source neighbors; retain the original mapping-only interface."""
    return context_bundle(vault, stems, project)[1]


def context_bundle(vault: Path, stems, project: str | None = None) -> tuple[dict, dict]:
    """Read verified previous/next evidence for at most four unique source identities.

    One source-directory inventory is shared. Standard filenames identify the
    requested bodies; at most sixteen renamed sources are inspected to establish
    uniqueness. A larger unknown inventory cannot certify an edge within this
    budget, so it yields no context. Frames are first-capture observations, not
    inferred event times, subjects or full-session chronology. No source is written.
    """
    requested = []
    for stem in ([stems] if isinstance(stems, str) else stems):
        if isinstance(stem, str) and stem not in requested:
            requested.append(stem)
            if len(requested) == 4:
                break
    heads = {}
    out = {stem: [] for stem in requested}
    if not any(_STEM.fullmatch(stem) for stem in requested):
        return heads, out
    vault = Path(vault)
    directory = vault / "Episodes"
    try:
        if directory.is_symlink():
            return heads, out
        root = vault.resolve() / "Episodes"
        paths = tuple(directory.glob("*.md"))
    except OSError:
        return heads, out
    standard, renamed = {}, []
    name_pattern = re.compile(r"([0-9a-f]{32})-([0-9a-f]{16})\.md\Z")
    for path in paths:
        match = name_pattern.fullmatch(path.name)
        if match:
            standard.setdefault(match[2], []).append(path)
        else:
            renamed.append(path)
    if len(renamed) > 16:
        return heads, out
    read_cache = {}

    def read_source(path: Path):
        if path not in read_cache:
            result = None
            try:
                if not path.is_symlink() and path.resolve().is_relative_to(root):
                    identity, owner, entry = _read(path)
                    match = name_pattern.fullmatch(path.name)
                    if not match or (match[1] == owner and match[2] == _digest(identity)[:16]):
                        result = (identity, owner, {**entry,
                                  "episode_source": path.relative_to(vault).as_posix()})
            except (OSError, ValueError):
                pass
            read_cache[path] = result
        return read_cache[path]

    renamed_by_stem = {}
    for path in renamed:
        result = read_source(path)
        if result is not None:
            renamed_by_stem.setdefault(result[0], []).append(result)
    resolved = {}

    def resolve(identity: str):
        if identity not in resolved:
            candidates = standard.get(_digest(identity)[:16], ())
            if len(candidates) > 1:
                # A shared stem hash cannot prove a unique canonical identity.
                # Reject the ambiguous bucket without opening unbounded bodies.
                resolved[identity] = None
                return None
            found = list(renamed_by_stem.get(identity, ()))
            broken = False
            for path in candidates:
                result = read_source(path)
                if result is None or result[0] != identity:
                    broken = True
                else:
                    found.append(result)
            resolved[identity] = found[0] if not broken and len(found) == 1 else None
        return resolved[identity]

    for stem in requested:
        if not _STEM.fullmatch(stem):
            continue
        head = resolve(stem)
        if head is None:
            continue
        _, owner, entry = head
        if project is not None and entry["project"] != project:
            continue
        heads[stem] = entry
        frame = _context_frame(entry)
        if frame is None:
            continue
        for direction, delta, reciprocal in (("previous", -1, "next"), ("next", 1, "previous")):
            target = frame[direction]
            neighbor = resolve(target) if target is not None else None
            if neighbor is None:
                continue
            identity, target_owner, target_entry = neighbor
            target_frame = _context_frame(target_entry)
            if (target_owner != owner or target_entry["project"] != entry["project"]
                    or target_frame is None or target_frame["capture"] != frame["capture"]
                    or target_frame["position"] != frame["position"] + delta
                    or target_frame[reciprocal] != stem):
                continue
            out[stem].append({**target_entry, "stem": identity})
    return heads, out


def preserve_legacy(vault: Path, cache: dict, sources: dict) -> dict[str, dict]:
    """Export cache-only historical evidence before rebuild can replace it.

    Provenance marks already canonical entries: deleting their source must stay a
    deletion. Existing legacy annotations are preserved verbatim, not re-certified.
    """
    sources = dict(sources)
    for stem, entry in cache.items():
        if not stem.startswith("episode-") or not isinstance(entry, dict):
            continue
        if stem in sources or entry.get("episode_source"):
            continue
        owner = _digest("legacy:" + stem)
        clean = {k: v for k, v in entry.items() if k not in ("vec", "episode_source")}
        clean.setdefault("prevention", "")
        clean.setdefault("recurrence", 1)
        source = _write(vault, stem, owner, clean)
        sources[stem] = {**clean, "episode_source": source}
    return sources


def persist(vault: Path, session_id: str, project: str, records: list,
            occupied: dict) -> list:
    """Publish a session's redacted episodes before indexing or acknowledgment.

    Ordinary first-capture stems/titles remain unchanged. Retries reuse identical
    evidence; appended transcript tails allocate new ordinals. A full session hash
    separates actual collisions in the legacy six-character session suffix.
    """
    owner = _digest(json.dumps([project, session_id], ensure_ascii=False))
    own, sources, by_hash, file_owners = {}, {}, {}, {}
    owned_paths, other_names = [], []
    # Index filenames in one directory scan. Read foreign source bodies only on
    # identity collisions; renamed Markdown still participates as canonical data.
    for path in (vault / "Episodes").glob("*.md"):
        name = re.fullmatch(r"([0-9a-f]{32})-([0-9a-f]{16})\.md", path.name)
        if name:
            file_owners[path] = name[1]
            by_hash.setdefault(name[2], []).append(path)
            if name[1] == owner:
                owned_paths.append(path)
        else:
            other_names.append(path)
    loaded = set()

    def read_source(path: Path) -> None:
        if path in loaded:
            return
        stem, found_owner, entry = _read(path)
        source = path.relative_to(vault).as_posix()
        if path in file_owners and found_owner != file_owners[path]:
            raise ValueError(f"Conflicting episodic ownership: {path.name}")
        if stem in sources and sources[stem]["episode_source"] != source:
            raise ValueError(f"Duplicate episodic source identity: {stem}")
        sources[stem] = {**entry, "episode_source": source}
        if found_owner == owner:
            own[stem] = sources[stem]
        loaded.add(path)

    for path in sorted(owned_paths) + sorted(other_names):
        read_source(path)
    taken = {**occupied, **sources}

    def occupied_identity(stem: str) -> bool:
        for path in by_hash.get(_digest(stem)[:16], ()):
            read_source(path)
        if stem in sources:
            taken[stem] = sources[stem]
        return stem in taken
    planned = []
    used = set()
    for rec in records:
        stem, ntype, proj, title, desc, prevention, confidence = rec[:7]
        extra = rec[7] if len(rec) > 7 and isinstance(rec[7], dict) else {}
        entry = dict(ntype=ntype, project=proj, title=title, desc=desc,
                     prevention=prevention, confidence=confidence, recurrence=1)
        for opt_key in ("episode_role", "episode_prev_q"):
            opt_val = extra.get(opt_key)
            if isinstance(opt_val, str) and opt_val:
                entry[opt_key] = opt_val
        candidates = [stem, *(s for s in own if s != stem)]
        match = next((s for s in candidates if s in own and s not in used
                      and all(own[s].get(k) == entry.get(k) for k in
                             ("ntype", "project", "desc", "prevention", "confidence"))), None)
        if match:
            stem, entry = match, own[match]
        elif occupied_identity(stem):
            old = taken[stem]
            # Adopt an exact cache-only predecessor without changing its rank metadata.
            if isinstance(old, dict) and not old.get("episode_source") and all(
                    old.get(k) == entry.get(k) for k in (*_FIELDS, "desc", "confidence")):
                entry = {**old}
            else:
                prefix, ordinal = stem.rsplit("-", 1)
                if stem not in own:
                    prefix += "-" + owner[:12]
                ordinal = int(ordinal)
                while occupied_identity(f"{prefix}-{ordinal}"):
                    ordinal += 1
                stem = f"{prefix}-{ordinal}"
                entry["title"] = "Episode " + stem[len("episode-"):]
        occupied_identity(stem)
        entry = dict(entry)
        planned.append((stem, entry, sources.get(stem, {}).get("episode_source")))
        own[stem] = taken[stem] = entry
        used.add(stem)
    # Allocate all final identities before recording their exact capture order.
    # A replay may include old immutable sources with another frame; only a newly
    # created source receives this frame, and the read side requires reciprocity.
    capture = hashlib.sha256(json.dumps(
        [owner, [[stem, hashlib.sha256(entry["desc"].encode("utf-8")).hexdigest()]
                 for stem, entry, _ in planned]], ensure_ascii=False).encode("utf-8")).hexdigest()
    result = []
    for position, (stem, entry, source) in enumerate(planned):
        if source is None:
            entry["episode_context"] = {
                "capture": capture, "position": position,
                "previous": planned[position - 1][0] if position else None,
                "next": planned[position + 1][0] if position + 1 < len(planned) else None,
            }
            source = _write(vault, stem, owner, entry)
        entry = {**entry, "episode_source": source}
        result.append((stem, entry["ntype"], entry["project"], entry["title"], entry["desc"],
                       entry["prevention"], entry.get("confidence"),
                       {k: entry[k] for k in ("episode_source", "recurrence", "resolved",
                                              "episode_context", "episode_role", "episode_prev_q")
                        if k in entry}))
    return result
