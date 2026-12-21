"""D2: canonical, one-hop source context is bounded and fails closed.

Proposed public surface: context_neighbors(vault, stems, project=None) returns a
mapping from the first four unique requested stems to lists of flat canonical
entries with `stem`. Previous precedes next; sources are never rewritten.
The source store is role-neutral: retrieval eligibility belongs to P2/selection.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store as store, memory_hook as m, store_state  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    print(("PASS " if condition else "FAIL ") + label
          + (f" [{detail}]" if not condition and detail else ""))
    passed += int(bool(condition))
    failed += int(not condition)


def record(prefix, ordinal, project="audit", assistant=False):
    stem = f"episode-2026-10-01-{prefix}-{ordinal}"
    role = "[Assistant context]" if assistant else "[Speaker: Morgan]"
    desc = f"[Date: 2026-10-01] {role} Exact evidence {prefix} marker {ordinal}."
    return (stem, "pattern", project, f"Fixture {prefix} {ordinal}", desc, "", 0.55 if assistant else 0.9)


def tree(vault):
    return {p.relative_to(vault).as_posix(): p.read_bytes() for p in vault.rglob("*") if p.is_file()}


def edit_source(vault, entry, change):
    path = vault / entry["episode_source"]
    raw = path.read_bytes().decode("utf-8")
    header, body = raw.removeprefix("---\n").split("\n---\n", 1)
    meta = {k: json.loads(value) for k, value in
            (line.split(":", 1) for line in header.splitlines())}
    change(meta)
    path.write_text("---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}"
                    for k, v in meta.items()) + "\n---\n" + body,
                    encoding="utf-8", newline="")


def prepared_pair():
    vault = make_sandbox(m, offline=True)
    saved = store.persist(vault, "pair-session", "audit", [record("pair", 9), record("pair", 3)], {})
    entries = store.load(vault)
    stems = [r[0] for r in saved]
    # Explicit source fixtures make lookup negative tests independent of whether
    # the persistence implementation has already acquired its new metadata.
    for position, stem in enumerate(stems):
        frame = {"capture": "1" * 64, "position": position,
                 "previous": stems[position - 1] if position else None,
                 "next": stems[position + 1] if position + 1 < len(stems) else None}
        edit_source(vault, entries[stem], lambda meta, frame=frame:
                    meta["entry"].__setitem__("episode_context", frame))
    return vault, stems, store.load(vault)


lookup = getattr(store, "context_neighbors", None)
check("bounded canonical context lookup is available", callable(lookup))
if callable(lookup):
    vault = make_sandbox(m, offline=True)
    records = [record("order", i, assistant=(n == 2)) for n, i in enumerate((9, 3, 51, 2, 98))]
    saved = store.persist(vault, "ordered-context", "audit", records, {})
    entries = store.load(vault)
    stems = [r[0] for r in saved]
    before = tree(vault)
    with patch.object(store_state, "write_atomic", side_effect=AssertionError("lookup wrote source")), \
            patch.object(m, "embed_text", side_effect=AssertionError("lookup called embedding")), \
            patch.object(m, "generate_json", side_effect=AssertionError("lookup called extraction")), \
            patch.object(m, "load_embed_cache", side_effect=AssertionError("lookup read disposable cache")):
        result = lookup(vault, [stems[1]], project="audit")
    neighbors = result.get(stems[1], [])
    check("previous then next follow capture order despite numerical suffixes",
          [r.get("stem") for r in neighbors] == [stems[0], stems[2]], repr(result))
    check("lookup returns exact canonical body, project, source path and frame",
          len(neighbors) == 2 and all(all(row.get(k) == entries[row["stem"]].get(k)
                                        for k in ("desc", "project", "episode_source", "episode_context"))
                                    for row in neighbors))
    check("storage lookup preserves assistant role and confidence",
          any(r.get("stem") == stems[2] and r.get("confidence") == 0.55
              and "[Assistant context]" in r.get("desc", "") for r in neighbors))
    check("lookup is one hop only", stems[3] not in {r.get("stem") for r in neighbors})
    check("context lookup is byte-for-byte read-only", tree(vault) == before)
    check("wrong project filter cannot import the head or its context",
          not any(lookup(vault, [stems[1]], project="other").values()))
    check("omitted project still requires canonical owner and project agreement",
          [r.get("stem") for r in lookup(vault, [stems[1]]).get(stems[1], [])] == [stems[0], stems[2]])

    # Immutable old frames trade some coverage for proof. New sources in a full
    # replay cannot borrow a reciprocal edge that an older source never recorded.
    grown = store.persist(vault, "ordered-context", "audit",
                          [record("order", 101), *records, record("order", 102)], entries)
    growth_result = lookup(vault, [grown[0][0], grown[-1][0]], project="audit")
    check("overlapping full replay omits nonreciprocal new-to-old context",
          not any(growth_result.values()))
    check("overlapping full replay retains already proven old capture context",
          [r.get("stem") for r in lookup(vault, [stems[1]]).get(stems[1], [])] == [stems[0], stems[2]])

    # A long request does not expand its work bound. Every requested head has
    # two disjoint neighbors so the eight-candidate ceiling is actually exercised.
    vault = make_sandbox(m, offline=True)
    heads, expected = [], {}
    for group in range(6):
        rows = store.persist(vault, f"bounded-{group}", "audit",
                             [record(f"g{group}", i) for i in (7, 1, 20)], store.load(vault))
        heads.append(rows[1][0])
        expected[rows[1][0]] = [rows[0][0], rows[2][0]]
    # Many standard sources must not have their bodies opened by a context read.
    for group in range(40):
        store.persist(vault, f"unrelated-{group}", "audit", [record(f"noise{group}", 0)], {})
    inventory, read_sources = [], []
    real_scandir, real_listdir, real_read = os.scandir, os.listdir, Path.read_bytes

    def count_scandir(path):
        if Path(path) == vault / "Episodes":
            inventory.append("scandir")
        return real_scandir(path)

    def count_listdir(path):
        if Path(path) == vault / "Episodes":
            inventory.append("listdir")
        return real_listdir(path)

    def count_read(path):
        if path.parent == vault / "Episodes" and path.suffix == ".md":
            read_sources.append(path)
        return real_read(path)

    with patch("os.scandir", side_effect=count_scandir), patch("os.listdir", side_effect=count_listdir), \
            patch.object(Path, "read_bytes", count_read):
        bounded = lookup(vault, [heads[0], heads[0], *heads[1:]], project="audit")
    check("only first four unique heads are processed", list(bounded) == heads[:4], repr(bounded))
    check("four heads deliver their eight one-hop source candidates",
          sum(len(v) for v in bounded.values()) == 8 and all(
              [row.get("stem") for row in bounded.get(head, [])] == expected[head] for head in heads[:4]))
    check("one directory inventory is shared across the bounded request", len(inventory) <= 1, repr(inventory))
    check("standard unrelated source bodies are not scanned", len(read_sources) <= 12
          and all("noise" not in real_read(path).decode("utf-8") for path in read_sources), str(len(read_sources)))

    # Each corruption isolates one required check; the other endpoint remains
    # a valid canonical body. A bad edge must be omitted without rewriting it.
    mutations = {
        "capture mismatch": lambda meta: meta["entry"]["episode_context"].__setitem__("capture", "2" * 64),
        "nonconsecutive position": lambda meta: meta["entry"]["episode_context"].__setitem__("position", 8),
        "one-sided edge": lambda meta: meta["entry"]["episode_context"].__setitem__("previous", None),
        "cross-project target": lambda meta: meta["entry"].__setitem__("project", "other"),
        "filename-owner mismatch": lambda meta: meta.__setitem__("session", "f" * 32),
        "malformed frame": lambda meta: meta["entry"].__setitem__("episode_context", "untrusted"),
        "boolean position": lambda meta: meta["entry"]["episode_context"].__setitem__("position", True),
    }
    for label, mutation in mutations.items():
        vault, pair, entries = prepared_pair()
        edit_source(vault, entries[pair[1]], mutation)
        before = tree(vault)
        result = lookup(vault, [pair[0]], project="audit")
        check(label + ": unsupported context is omitted", not result.get(pair[0], []), repr(result))
        check(label + ": lookup does not repair canonical bytes", tree(vault) == before)
        if label == "cross-project target":
            check("cross-project target is also omitted without a project filter",
                  not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    (vault / entries[pair[1]]["episode_source"]).unlink()
    check("deleted neighbor is not resurrected from metadata", not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    (vault / entries[pair[0]]["episode_source"]).unlink()
    check("missing head has no inferred context", not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    edit_source(vault, entries[pair[1]], lambda meta: meta["entry"].pop("episode_context"))
    check("partially published capture metadata produces no edge",
          not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    edit_source(vault, entries[pair[0]], lambda meta:
                meta["entry"]["episode_context"].__setitem__("next", "episode-../../escape-0"))
    check("unsafe referenced identity is omitted", not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    # A malicious edge can copy the frame and reciprocal pointer; independent
    # session ownership must still prevent crossing to another session.
    foreign = store.persist(vault, "foreign-owner", "audit", [record("foreign", 0)], {})[0][0]
    entries = store.load(vault)
    edit_source(vault, entries[pair[0]], lambda meta:
                meta["entry"]["episode_context"].__setitem__("next", foreign))
    edit_source(vault, entries[foreign], lambda meta: meta["entry"].__setitem__("episode_context",
                {"capture": "1" * 64, "position": 1, "previous": pair[0], "next": None}))
    check("forged reciprocal frame cannot cross canonical owners",
          not lookup(vault, [pair[0]], project="audit").get(pair[0], []))

    vault, pair, entries = prepared_pair()
    path = vault / entries[pair[1]]["episode_source"]
    duplicate = path.with_name("duplicate-target.md")
    duplicate.write_bytes(path.read_bytes())
    check("conflicting duplicate source identity is omitted",
          not lookup(vault, [pair[0]]).get(pair[0], []))

    vault, pair, entries = prepared_pair()
    path = vault / entries[pair[1]]["episode_source"]
    path.rename(path.with_name("renamed-evidence.md"))
    renamed = lookup(vault, [pair[0]]).get(pair[0], [])
    check("uniquely renamed canonical source remains resolvable",
          [r.get("stem") for r in renamed] == [pair[1]]
          and renamed[0].get("episode_source") == "Episodes/renamed-evidence.md")

    # A renamed source has no identity index in its filename. Inspect at most
    # sixteen such bodies per request; beyond that, uniqueness cannot be proven
    # inside the budget. A seventeenth file may hide a duplicate of the target.
    vault, pair, entries = prepared_pair()
    for index in range(16):
        row = store.persist(vault, f"renamed-owner-{index}", "audit",
                            [record(f"renamed{index}", 0)], {})[0]
        path = vault / row[7]["episode_source"]
        path.rename(path.with_name(f"loose-{index:02d}.md"))
    at_limit = lookup(vault, [pair[0]], project="audit").get(pair[0], [])
    check("sixteen unrelated renamed sources still permit a proven unique edge",
          [r.get("stem") for r in at_limit] == [pair[1]])
    hidden = vault / "Episodes" / "zz-hidden-duplicate.md"
    hidden.write_bytes((vault / entries[pair[1]]["episode_source"]).read_bytes())
    renamed_reads, inventory = [], []
    real_read = Path.read_bytes

    def count_renamed_read(path):
        if path.parent == vault / "Episodes" and (
                path.name.startswith("loose-") or path.name == "zz-hidden-duplicate.md"):
            renamed_reads.append(path.name)
        return real_read(path)

    with patch.object(Path, "read_bytes", count_renamed_read), \
            patch("os.scandir", side_effect=count_scandir), patch("os.listdir", side_effect=count_listdir):
        over_limit = lookup(vault, [pair[0]], project="audit")
    check("over-limit renamed inventory cannot certify an ambiguous context edge",
          not any(over_limit.values()))
    check("renamed and malformed body inspection is capped at sixteen per request",
          len(renamed_reads) <= 16, repr(renamed_reads))
    check("over-limit renamed handling still shares one directory inventory",
          len(inventory) <= 1, repr(inventory))

    vault, pair, entries = prepared_pair()
    for stem in pair:
        edit_source(vault, entries[stem], lambda meta: meta["entry"].pop("episode_context", None))
    check("legacy sources gain no stem-guessed adjacency", not lookup(vault, [pair[0]]).get(pair[0], []))
    check("empty and unsafe requested identities produce no context",
          not lookup(vault, []) and not any(lookup(vault, ["episode-../../escape-0"]).values()))

    vault, pair, entries = prepared_pair()
    def denied(path):
        if Path(path) == vault / "Episodes":
            raise PermissionError("injected unavailable context directory")
        return real_scandir(path)
    with patch("os.scandir", side_effect=denied):
        unavailable = lookup(vault, [pair[0]], project="audit")
    check("unavailable canonical directory safely omits context", not any(unavailable.values()))

print(f"Episode context lookup: {passed} passed, {failed} failed")
raise SystemExit(bool(failed))
