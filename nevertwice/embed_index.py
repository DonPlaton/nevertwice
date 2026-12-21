#!/usr/bin/env python3
"""Backfill / rebuild the embeddings cache for every live typed note in the vault.

Enables semantic + lexical SessionStart retrieval (audit F36/C3/H5). Stores the
note text (title + description + prevention) alongside each vector so lexical
fallback and fact injection work without re-reading files, and records the
prefix mode in .embeddings_meta.json so the query side always matches (audit H2).

    python embed_index.py              # incremental - only notes not yet cached
    python embed_index.py --rebuild    # from scratch (use after changing the model
                                       #   or to upgrade a legacy unprefixed cache)
    python embed_index.py --text-only  # offline: index Markdown/Episodes without any embedder
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
try:
    from . import memory_hook as m
except ImportError:                 # run as a script, not as a package
    import memory_hook as m

try:                                      # never crash printing → / Cyrillic on a cp1251 console
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def note_fields(p: Path) -> tuple[str, str, str]:
    """Parse (title, description, prevention) from a typed note for embedding - the shared
    body parser (m._parse_note_body), so this can't drift from _note_meta/_note_snippet."""
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
    except OSError:
        return p.stem, "", ""
    title, desc, prevention = m._parse_note_body(lines)
    return title or p.stem, desc, prevention


def main():
    text_only = "--text-only" in sys.argv
    rebuild = "--rebuild" in sys.argv
    force = "--force" in sys.argv
    if not text_only and not m.embedder_available():
        if m.EMBED_PROVIDER == "ollama":
            print("[embed_index] Ollama unreachable - aborting", file=sys.stderr)
        else:
            print(f"[embed_index] embedding provider {m.EMBED_PROVIDER!r} has no API key "
                  f"({m._EMBED_KEY_ENV.get(m.EMBED_PROVIDER, '?')}) - set it or "
                  "NEVERTWICE_EMBED_PROVIDER=ollama", file=sys.stderr)
        sys.exit(1)
    # single-writer lock around the whole cache read-modify-write, matching
    # consolidate_memory.py --apply (which locks the SAME .embeddings_cache.json). Without it
    # the two racing on one vault corrupted the cache: embed_index finished on a stale pre-merge
    # snapshot and resurrected an archived duplicate + reverted a merged recurrence (critic R3,
    # reproduced). A normal run is incremental (few new notes); a --rebuild is a deliberate,
    # rare operator action.
    if not m.acquire_lock(timeout_s=120):
        print("[embed_index] vault lock busy - another writer is active; aborting", file=sys.stderr)
        sys.exit(2)
    try:
        # Validate the generation we own: a preceding writer may have changed
        # provider/model while this process waited for the same vault lock.
        if not text_only and not rebuild and not m.embed_cache_usable():
            print(f"[embed_index] embedder changed to {m.embed_signature()} - forcing "
                  "--rebuild (old vectors are in a different space)", file=sys.stderr)
            rebuild = True
        try:
            if text_only:
                _run_embed(rebuild, text_only=True, force=force)
            else:
                _run_embed(rebuild)
        except m.CacheWriteUnavailable as exc:
            print(f"[embed_index] {exc}", file=sys.stderr)
            sys.exit(3)
    finally:
        m.release_lock()


def _checkpoint(cache: dict, rebuild: bool, stage_fp: Path) -> None:
    """Periodic progress save. A partial REBUILD must never touch the live cache:
    the old code's first 25-note checkpoint atomically overwrote both the primary
    and its .bak with a 25-entry cache, so a kill mid-rebuild left no valid
    generation anywhere (review 2026-08 B8). Rebuilds stage to a sibling file and
    swap only on completion; incremental runs still checkpoint in place (their
    cache is a superset of the live one)."""
    if rebuild:
        try:
            m.write_atomic(stage_fp, json.dumps(cache, ensure_ascii=False))
        except OSError:
            pass
    else:
        if m.save_embed_cache(cache) is False:
            raise m.CacheWriteUnavailable("Search cache update is incomplete; preserve memory files and inspect storage.")


def _run_embed(rebuild: bool, *, text_only: bool = False, force: bool = False,
               rebuild_scale: bool = True):
    old_cache = m.load_embed_cache()
    if not m._cache_generation_safe():
        raise m.CacheWriteUnavailable("Search cache is incomplete; preserve memory files and inspect storage.")
    if (text_only and rebuild and not force
            and any(isinstance(v, dict) and v.get("vec") for v in old_cache.values())):
        raise m.CacheWriteUnavailable(
            "Refusing --text-only --rebuild while cached vectors exist; "
            "drop --rebuild to preserve them or pass --force.")
    # Validate canonical evidence and export legacy cache-only episodes BEFORE
    # staging a new generation. Invalid sources/write failures leave live indexes
    # intact. A source deliberately deleted by its owner is never resurrected.
    episode_store = m._sibling("episodic_store")
    episode_sources = episode_store.preserve_legacy(m.VAULT, old_cache,
                                                   episode_store.load(m.VAULT))
    cache = {} if rebuild else old_cache.copy()
    if not rebuild:
        for stem, entry in old_cache.items():
            if (stem.startswith("episode-") and isinstance(entry, dict)
                    and entry.get("episode_source") and stem not in episode_sources):
                cache.pop(stem, None)
    stage_fp = m.EMBED_CACHE.with_name(m.EMBED_CACHE.name + ".rebuild")
    # On rebuild we (re)embed everything with the configured prefix mode; on an
    # incremental run we MATCH whatever the existing cache already uses so query
    # and document vectors never end up in different spaces (audit H2).
    prefixed = m.EMBED_USE_PREFIX if rebuild else m.cache_is_prefixed()
    kind = "document" if prefixed else None
    added = skipped = failed = 0
    for ntype, folder in m.TYPE_FOLDER.items():
        d = m.VAULT / folder
        if not d.exists():
            continue
        # B2: Archive/ too - an age-archived note stays recallable, and one the old rule dropped
        # from the cache comes back here. Superseded/ is retraction and stays out, and so does a
        # merged duplicate (`duplicate_of`): the consolidator archived it into its keeper.
        arch = d / "Archive"
        for p in sorted(d.glob("*.md")) + (sorted(arch.glob("*.md")) if arch.is_dir() else []):
            stem = p.stem
            in_archive = p.parent == arch
            # skip only if already VECTORISED; a text-only entry (a no-embedder
            # write, #32) is re-processed so it gets upgraded to a real vector
            if isinstance(cache.get(stem), dict) and cache[stem].get("vec"):
                skipped += 1
                continue
            parsed = m.parse_typed_stem(stem)
            project = parsed["project"] if parsed else "general"
            title, desc, prevention = note_fields(p)
            raw = ""
            try:
                raw = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
            fm, _ = m._read_frontmatter(raw)
            if in_archive and fm.get("duplicate_of"):
                continue
            resolved = bool(fm.get("resolved_by")) \
                or str(fm.get("status", "")).lower() == "resolved"
            conf = m._coerce_confidence(fm.get("confidence"))   # H2: read back in ranking
            # recurrence lives in the NOTE frontmatter (the source of truth, like resolved/
            # confidence) - read it from there, not from the cache, else `--rebuild` (cache={})
            # silently RESETS every recurrence to 1 (W15). Parsed by the ONE shared rule
            # (m._coerce_recurrence) - this block had drifted from the live readers, so a
            # note's count depended on which path last touched it (review 2026-08 R2).
            recur = m._coerce_recurrence(fm.get("recurrence")
                                         or (cache.get(stem) or {}).get("recurrence", 1))
            if text_only:
                entry = {"ntype": ntype, "project": project, "title": title,
                         "desc": desc, "prevention": prevention,
                         "resolved": resolved, "recurrence": recur}
                if in_archive:
                    entry["archived"] = True
                if conf is not None:
                    entry["confidence"] = conf
                cache[stem] = entry
                added += 1
                continue
            # project gates the cloud embedder: a local-only project is never shipped
            # to a cloud provider (audit 2026-06-18) - it stays text-only/lexical here
            vec = m.embed_text(f"{title}\n{desc}\n{prevention}".strip(), kind=kind, project=project)
            if vec:
                entry = {"vec": vec, "ntype": ntype, "project": project,
                         "title": title, "desc": desc, "prevention": prevention,
                         "resolved": resolved,   # M-3: down-weight solved mistakes
                         "recurrence": recur}
                if in_archive:
                    entry["archived"] = True
                if conf is not None:
                    entry["confidence"] = conf
                cache[stem] = entry
                added += 1
                if added % 25 == 0:
                    _checkpoint(cache, rebuild, stage_fp)
                    print(f"  ... {added} embedded", file=sys.stderr)
            else:
                failed += 1
                # Store a TEXT-ONLY entry (the same #32 fallback update_embeddings
                # uses): the note stays reachable via FTS/lexical recall and a later
                # run upgrades it to a vector. Dropping it entirely made a partial
                # rebuild shed the note from ALL recall paths (review 2026-08).
                entry = {"ntype": ntype, "project": project, "title": title,
                         "desc": desc, "prevention": prevention,
                         "resolved": resolved, "recurrence": recur}
                if in_archive:
                    entry["archived"] = True
                if conf is not None:
                    entry["confidence"] = conf
                cache[stem] = entry
                print(f"  [warn] no embedding for {stem} (stored text-only)",
                      file=sys.stderr)
    for stem, source_entry in episode_sources.items():
        if "source_fragment" in source_entry:
            cache[stem] = {k: v for k, v in source_entry.items() if k != "source_fragment"}
            cache[stem]["ntype"] = episode_store.FRAGMENT_TYPE
            continue
        current = cache.get(stem)
        if isinstance(current, dict) and current.get("vec") and all(
                current.get(k) == source_entry.get(k) for k in ("title", "desc", "prevention")):
            # Provenance/context changes do not alter embedding input. The public
            # entrypoint validates the embedding space before this incremental
            # worker runs; a forced full rebuild has an empty current generation.
            cache[stem] = {**source_entry, "vec": current["vec"]}
            skipped += 1
            continue
        entry = dict(source_entry)
        if text_only:
            cache[stem] = entry
            added += 1
            continue
        text = f"{entry['title']}\n{entry['desc']}\n{entry['prevention']}".strip()
        vec = m.embed_text(text, kind=kind, project=entry["project"])
        if vec:
            entry["vec"] = vec
            added += 1
        else:
            failed += 1
            print(f"  [warn] no embedding for {stem} (stored text-only)", file=sys.stderr)
        cache[stem] = entry
        if vec and added % 25 == 0:
            _checkpoint(cache, rebuild, stage_fp)
    if not text_only and rebuild and failed and failed >= added:
        # The embedder died mid-rebuild: swapping in a mostly-empty cache would make
        # every unreached note invisible to retrieval AND rebuild SQLite from the
        # shrunken set (review 2026-08 B8). Keep the previous generation; the staging
        # file is discarded and the operator re-runs after fixing the embedder.
        print(f"[embed_index] ABORT: {failed} failures vs {added} embedded - the "
              f"previous cache generation is left untouched; fix the embedder and "
              f"re-run --rebuild", file=sys.stderr)
        try:
            stage_fp.unlink(missing_ok=True)
        except OSError:
            pass
        sys.exit(3)
    if not cache:
        # An intentionally empty rebuild/deletion is different from a failed load.
        # Name the deletions through the existing cache API; keep its empty-save
        # protection intact for callers that have no such evidence or intent.
        saved = m.save_embed_cache(cache, delete=list(old_cache))
    else:
        saved = m.save_embed_cache(cache)
    if saved is False:
        raise m.CacheWriteUnavailable("Search cache update is incomplete; preserve memory files and inspect storage.")
    try:
        stage_fp.unlink(missing_ok=True)
    except OSError:
        pass
    if not text_only:
        meta = m.load_embed_meta()
        meta["model"] = m.embed_signature()
        meta["prefixed"] = prefixed
        if m.save_embed_meta(meta) is False:
            raise m.CacheWriteUnavailable("Search cache metadata was not saved; inspect the storage before retrying.")
    elif rebuild and force:
        for suffix in (".prev", ".bak", ""):
            meta_fp = m.EMBED_META.with_name(m.EMBED_META.name + suffix)
            try:
                meta_fp.unlink(missing_ok=True)
            except OSError:
                pass
    # rebuild the SQLite scale index so the retrieval hot path reflects the
    # refreshed cache (audit C2/C3) - derived & rebuildable, failures are ignored
    if rebuild_scale:
        m.rebuild_scale_index()
    if text_only:
        print(f"[embed_index] done (text-only): +{added} indexed, {skipped} cached with vectors, "
              f"{len(cache)} total", file=sys.stderr)
    else:
        print(f"[embed_index] done: +{added} new, {skipped} cached, {failed} failed, "
              f"{len(cache)} total (prefixed={prefixed})", file=sys.stderr)


if __name__ == "__main__":
    main()
