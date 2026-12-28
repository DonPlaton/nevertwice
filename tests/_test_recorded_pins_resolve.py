#!/usr/bin/env python3
"""Every provenance pin an artifact records, against the thing it claims to pin.

The night's most repeated defect was a quantity written down as evidence that stands in no check:
`code_sha` in a commit message, locomo's `embed_cache.sha256`, the half-life artifact's
`manifest_sha256`. Each was found one at a time, by someone noticing. This asks the question of
every artifact at once.

    artifacts scanned                    163
    pin KINDS (a list of rows is one)    145   over 228 recorded values
    named in no suite and no tool          3   guards_pack.universal_pack_size,
                                               and `bench_commit` in both supersession baselines
    commit pins that are ours             28   all resolve
    commit pins from other histories     103   corpora, not asked of this repository
    sha256 pins verified against a file   19

`bench_commit` is the fourth instance of the shape: the commit the baseline bench was run at,
recorded beside `engine_commit` - which IS read - and itself read by nothing. Both values happen
to resolve today, so nothing is wrong; what was missing is any way to know that.

So this suite checks the pins rather than the prose about them:

* every commit-shaped pin resolves to an object in this repository - a pin naming a commit that
  does not exist is a pin nobody ever followed;
* every `sha256` recorded beside a `path` matches that file's digest, where the file is present
  (third-party corpora are hash-pinned and NOT committed, so an absent file is counted, not
  failed);
* the inventory itself is pinned, so a new artifact cannot quietly arrive with pins nobody
  checks - and the population is asserted non-empty, because "no bad pins" and "no pins looked
  at" print the same.

    python tests/_test_recorded_pins_resolve.py
"""
import _env_guard  # noqa: F401
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILS = 0


def check(name, cond, detail=""):
    global FAILS
    print(f"  {'ok  ' if cond else 'FAIL'} {name}" + (f"  ({detail})" if detail and not cond else ""))
    if not cond:
        FAILS += 1


#: A field whose NAME claims provenance. Matched on the whole name or its last underscore-part,
#: so `bench_commit` and `manifest_sha256` are in and `commits_scanned` is not.
PIN = re.compile(r"(^|_)(sha256|sha|digest|hash|commit|head|mtime|identity|pinned)$", re.I)
HEXISH = re.compile(r"^[0-9a-f]{7,64}$")


def tracked(*paths: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", *paths], cwd=ROOT, capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout.split()
    return out


#: A node that names a repository, a URL or a remote is describing somebody ELSE'S history, and
#: so is everything beneath it: `corpus_census.json` puts `repo` on the parent and the commit on
#: `repos[0].eligible[0].sha`, so asking only the immediate holder still sent fifty foreign
#: commits to `git cat-file` here. The flag descends.
FOREIGN_KEYS = ("repo", "url", "remote", "upstream")


def walk(node, path="", foreign=False):
    """(dotted path, key, value, containing dict, foreign?) for every pin-named scalar."""
    if isinstance(node, dict):
        here_foreign = foreign or any(k in node for k in FOREIGN_KEYS)
        for k, v in node.items():
            here = f"{path}.{k}" if path else k
            if isinstance(v, (dict, list)):
                yield from walk(v, here, here_foreign)
            elif PIN.search(str(k)):
                yield here, k, v, node, here_foreign
    elif isinstance(node, list):
        for i, v in enumerate(node[:3]):          # the shape repeats; three rows is the sample
            if isinstance(v, (dict, list)):
                yield from walk(v, f"{path}[{i}]", foreign)


artifacts = [f for f in tracked("research", "docs") if f.endswith(".json")]
pins: list[tuple[str, str, str, object, bool]] = []
HOLDER_PATH: dict[tuple[str, str], str] = {}
for rel in artifacts:
    p = ROOT / rel
    try:
        if p.stat().st_size > 12_000_000:
            continue
        blob = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        continue
    for dotted, key, value, holder, is_foreign in walk(blob):
        if isinstance(value, (str, int, float)):
            pins.append((rel, dotted, key, value, is_foreign))
            #: The sibling the digest is ABOUT, kept beside the pin so the file check does not
            #: have to walk the document again.
            sibling = holder.get("path") or holder.get("file")
            if isinstance(sibling, str) and sibling:
                HOLDER_PATH[(rel, dotted)] = sibling

#: One entry per (artifact, path with its indices stripped): a list of 345 rows carries ONE kind
#: of pin, not 345, and counting rows would make the inventory move whenever a corpus grows.
INDEX = re.compile(r"\[\d+\]")
kinds = {(rel, INDEX.sub("[]", dotted)) for rel, dotted, _, _, _ in pins}

print("\n- the population this suite looks at, so a green line is not an empty one -")
check("there are artifacts with pins to check", len(artifacts) >= 100, str(len(artifacts)))
check("and the pins number in the dozens", len(kinds) >= 80,
      f"{len(kinds)} kinds over {len(pins)} values")

print("\n- every commit-shaped pin resolves to an object in this repository -")
#: FOREIGN commits are excluded by a fact about the row, not by a guess: a holder that names a
#: `repo`, `url` or `remote` is describing somebody else's history. `blast_radius_d5.json` holds
#: 345 rows of django/django commits, and the first draft of this check demanded that git resolve
#: them here - a rule applied to a context it had never been asked about, which is mechanism 5 of
#: the night's catalogue, caught by its own red line before it was published.
def is_commit_pin(key: str, value) -> bool:
    return (("commit" in key.lower() or key.lower() in ("head", "sha"))
            and isinstance(value, str) and bool(HEXISH.match(value)))


#: Ours are the commits recorded ABOUT the artifact - `engine_commit`, `bench_commit`, `head` -
#: and they sit at the document's own level. A commit inside a LIST is a row of a corpus: 345
#: django commits in `blast_radius_d5`, 68 more across the census, a `head` per cloned repository
#: in `heldout_clone_log`. Two drafts of this rule tried to tell them apart by sibling key names
#: (`repo`, `url`) and each time a third shape appeared that used neither - so the rule is now
#: structural: not inside a list, and not under a node that names someone else's repository.
def ours(dotted: str, is_foreign: bool) -> bool:
    return "[" not in dotted and not is_foreign


commitish = [(rel, dotted, str(v)) for rel, dotted, key, v, is_foreign in pins
             if is_commit_pin(key, v) and ours(dotted, is_foreign)]
foreign_n = sum(1 for _, dotted, key, v, is_foreign in pins
                if is_commit_pin(key, v) and not ours(dotted, is_foreign))
#: One artifact records a commit that is NOT an object here, for a reason worth keeping rather
#: than papering over: `installed_engine.json` describes the hook INSTALLED in the user's
#: `~/.claude/scripts`, built from the installer's own checkout. Its `repo_head` (9b0b700) does
#: resolve here; its `commit` (5687219) does not, and the subject it carries names a dev commit
#: (bac8b79) that does. So the pin is honest and unfollowable from this repository - an inventory
#: of one, which fails the moment a second such pin appears.
#: A SECOND such pin appeared on 2026-09-22, exactly as the sentence above predicted. It is
#: exempted by COMMIT rather than by artifact, because the artifact is not what is unfollowable:
#: `f0ed0809` is a real commit on `invariants/v3-preclean`, a branch that was never pushed, and
#: it is pinned by three files. Exempting the files would also exempt their other pins, which
#: resolve everywhere and must keep being checked. CI's first matrix run reported it `(unknown)`
#: on every job; the fix is to publish that ref or re-stamp the artifacts, and both are the
#: owner's call.
UNPUBLISHED = {"f0ed0809ae3b30c6a596ec438c5d45496e023ce4"}

KNOWN_ELSEWHERE = {"research/results/installed_engine.json"}

missing = []
for rel, dotted, value in commitish:
    if rel in KNOWN_ELSEWHERE or value in UNPUBLISHED:
        continue
    kind = subprocess.run(["git", "cat-file", "-t", value], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if kind.stdout.strip() != "commit":
        missing.append(f"{rel}:{dotted} = {value[:12]} ({kind.stdout.strip() or 'unknown'})")
check(f"{len(commitish) - len(KNOWN_ELSEWHERE)} commit pins here, and each names a commit that "
      "exists", not missing, " | ".join(missing[:3]))
#: The exemption is an inventory, so it cannot grow quietly.
check("exactly one artifact pins a commit from another checkout",
      len(KNOWN_ELSEWHERE) == 1, str(sorted(KNOWN_ELSEWHERE)))
check("and exactly one commit is real here but on no pushed branch",
      len(UNPUBLISHED) == 1, str(sorted(UNPUBLISHED)))
check("there were commit pins to resolve", len(commitish) >= 5, str(len(commitish)))

#: And the condition itself, counted rather than left inside the inventory: a pin that resolves
#: HERE but sits on no remote-tracking branch is provenance only this machine can check.
#:
#: The unit matters more than the number, and the first version of this got it wrong: it counted
#: OCCURRENCES (12), which conflates "a second unverifiable commit appeared" with "the same one
#: is written in four more places". Two units answer the two questions anyone would ask, and
#: both are pinned: how many distinct COMMITS nobody else can follow (one - `f0ed0809`, on the
#: unpushed `invariants/v3-preclean`), and what it costs in CLAIMS (sixty, across three
#: artifacts). Occurrences answer neither. Named by the auditing session, which counted the same
#: twelve and found them spread over three files rather than one.
_unpublished_shas, _unpublished_files = set(), set()
for rel, dotted, value in commitish:
    if subprocess.run(["git", "cat-file", "-t", value], cwd=ROOT, capture_output=True,
                      text=True).stdout.strip() != "commit":
        continue
    if not subprocess.run(["git", "branch", "-r", "--contains", value], cwd=ROOT,
                          capture_output=True, text=True).stdout.strip():
        _unpublished_shas.add(value[:12])
        _unpublished_files.add(rel)
check(f"distinct commits that no clone can follow ({len(_unpublished_shas)})",
      len(_unpublished_shas) <= 1, ", ".join(sorted(_unpublished_shas)))
check(f"and the artifacts carrying them ({len(_unpublished_files)})",
      len(_unpublished_files) <= 3, ", ".join(sorted(_unpublished_files)))
if _unpublished_shas:
    _man = json.loads((ROOT / "research" / "evidence_manifest.json").read_text(encoding="utf-8"))
    _at_risk = [c for c in _man["claims"] if c.get("raw") in _unpublished_files]
    check(f"and the claims standing on them ({len(_at_risk)})", len(_at_risk) <= 60,
          f"{len(_at_risk)} claims on {sorted(_unpublished_files)}")
    print(f"       ({len(_unpublished_shas)} commit(s) exist only on this machine, carried by "
          f"{len(_unpublished_files)} artifact(s) under {len(_at_risk)} claim(s) - publish the "
          f"ref or re-stamp)")

print("\n- every sha256 recorded beside a path matches that file, where the file is here -")
checked = absent = 0
wrong = []
#: A digest whose holder (or an ancestor) names a `repo`, `url`, `remote` or `upstream` pins a file of ANOTHER repository -
#: research/v3/freeze_a3.json's v3 pins name `LICENSE` inside AMA-Bench's, A-mem's and mem0's trees, and resolving that
#: against this repository's own LICENSE compared two different files (the auditor, 8a5d7e9). The same structural rule
#: the commit check uses above: never resolved here, counted, and the artifacts carrying such pins are an inventory.
upstream, upstream_files = 0, set()
for rel, dotted, key, value, is_foreign in pins:
    if key.lower() not in ("sha256", "digest", "hash") or not isinstance(value, str):
        continue
    target = HOLDER_PATH.get((rel, dotted))
    if not isinstance(target, str) or not target:
        continue
    if is_foreign:
        upstream += 1
        upstream_files.add(rel)
        continue
    f = ROOT / target
    if not f.exists():
        absent += 1
        continue
    checked += 1
    digest = hashlib.sha256(f.read_bytes()).hexdigest()
    if digest != value:
        wrong.append(f"{rel}:{dotted} -> {target}: recorded {value[:12]}, file {digest[:12]}")
check(f"{checked} digests verified against the file they name", not wrong, " | ".join(wrong[:2]))
#: An absent file is the normal case for a hash-pinned third-party corpus: the pin exists SO THAT
#: a stranger can fetch and compare. Counted rather than passed over in silence.
print(f"       ({absent} named a file that is not in this clone - third-party corpora, by design)")
print(f"       ({upstream} named a file inside another repository - never resolved here)")
check("the digests of other repositories' files sit only in the v3 pin table's freeze (research/v3/freeze_a3.json)",
      upstream_files <= {"research/v3/freeze_a3.json"}, str(sorted(upstream_files)))

print("\n- and the inventory is pinned, so new pins cannot arrive unnoticed -")
#: Measured 2026-09-22 at `b956966`. A change here is a decision: either a new artifact arrived
#: with provenance, or one lost it.
#: 2026-09-23, restore #1 at 358fa75: +1 artifact (research/results/token_floor.json, block A - its
#: code_sha, measured_by[].code_sha and the oracle corpus sha256) and +2 kinds on locomo_raw.json
#: (embed_cache.mtime/.sha256, which the stand now records beside its cache). Diffed against a
#: worktree at HEAD, none lost.
#: 2026-09-24, the step-4 merge of q5/principle-layer: +4 artifacts, Q5's cross-project bench
#: datasets under research/data/ - cross_project_v1.json (bf01e0d), cross_project_ib_v1.json
#: (8c4bdf0), principle_twins_v1.json (32248df), cross_project_df_v1.json (4b859c6). Each is a
#: deterministically GENERATED fixture (research/gen_cross_project_dataset.py) with no pin of its
#: own, counted because it is a committed .json under research/. Both counts re-measured on the
#: merged tree, not taken from either side (q5 alone read 167 / 145 on its older base).
#: 2026-09-25, restore #2 of campaign v2 at fe6ddff: +25 artifacts - the constituent run files the
#: pooled artifacts and the two-run claims name (research/results/v2_runs/, 17; the per-run files of
#: abstention_ab x3, asof_v1 x2, asof_recent x2) and heldout/truncation_v1.json (b4_truncation's
#: new output). +83 kinds, all gained: the campaign's artifacts record measured_at {commit, utc},
#: the store provenance K42 added and the corpus pins of the run files. Diffed against HEAD with
#: this file's own walk(): none lost (the three kinds of corpus_census_heldout.json that a plain
#: diff reports are the 12 MB skip above - that file is 33 MB and unchanged).
#: 2026-09-26, stage D (б) b-b: +1 kind, all gained - research/results/draw_divergence.json now
#: records `inputs[].sha256`, the four supersession artifacts it is computed from.
#: 2026-09-26, PREREG-V3 A3.d: +1 artifact, no kind - research/v3/fetch_manifest.json, the declared A3 fetch
#: windows (hosts and pins by name; no pin-named key, so the kinds do not move).
#: 2026-09-27, PREREG-V3 A3.k data: +1 artifact (research/v3/freeze_a3.json, the A3 freeze fragment) and +66 kinds, all
#: gained, all in it - its pins.<name>.{sha256, revision, ...}, venvs.*, models.*, d1_tag.*, local_v2.* and facts.sha256.
#: Diffed with this file's own walk() against bc61ee6: none lost (234 -> 300 kinds over 385 values).
#: 2026-09-28, PREREG-V3 A6 ls1 (0ed5f1a): +1 artifact (research/v3/lists/S1.json, the S1/S2 nested order) and +1 kind,
#: gained - its ids_sha256, the reference the auditor verified. Diffed with this file's own walk() against d5667da:
#: none lost (195 -> 196 artifacts, 300 -> 301 kinds over 386 values).
#: 2026-09-29, PREREG-V3 A8 a7-docs (the auditor's Q-A8-10, plan d4): no artifact, +2 kinds, gained - the manifest's
#: windows.a7-docs.commit (the tag server-v0.0.8's commit) and windows.a7-docs.head (the head the discovery found), both
#: foreign (the entry names its repo, so neither is cat-filed here). Diffed with this file's own walk() against 0774ad7:
#: none lost (196 artifacts, 301 -> 303 kinds over 388 values).
#: 2026-09-29, PREREG-V3 A7 a7-cognee-tag (the auditor's R2, plan d5): no artifact, +1 kind, gained - the manifest's
#: windows.a7-cognee-tag.commit (the commit cognee's tag v1.6.1 names per the discovery), foreign (its entry names the
#: repo). Diffed with this file's own walk() against b7deaf6: none lost (196 artifacts, 303 -> 304 kinds over 389 values).
#: 2026-09-30, PREREG-V3 A8 T32 a8-supermemory-bin (the auditor's Q-SM-1..4): no artifact, +2 kinds, gained - the
#: manifest's windows.a8-supermemory-bin.commit (the tag server-v0.0.8's commit, foreign: its entry names the repo) and
#: windows.a8-supermemory-bin.docs_record_sha256 (the a7-docs record d1 the auditor fixed, a file outside git). Against
#: 486358f: none lost (196 artifacts, 304 -> 306 kinds over 391 values).
#: 2026-09-30, PREREG-V3 A8 a7-docs-2 (the auditor's Q-SM-API = O-a, plan d4 by window): no artifact, +2 kinds, gained -
#: the manifest's windows.a7-docs-2.commit (the tag server-v0.0.8's commit) and windows.a7-docs-2.head (the head the
#: discovery found), both foreign (the entry names its repo, so neither is cat-filed here) - a7-docs' own two, for the
#: API reference. The auditor's census on c7e66f0: 308 kinds over 393 values (196 artifacts, 306 -> 308).
#: 2026-09-30, PREREG-V3 A8 a8-sm-tag (the auditor's Q-A8S-SRC = c, plan d5 by window): no artifact, +1 kind, gained -
#: the manifest's windows.a8-sm-tag.commit (the commit supermemory's tag server-v0.0.8 names), foreign (its entry names
#: the repo). Diffed with this file's own walk() against the manifest before it: none lost (196 artifacts, 308 -> 309
#: kinds over 394 values).
#: 2026-10-26, embed v2 3-axis (2f431d3): +1 artifact, no kind - research/embed_universal/heldout/
#: v2_3axis_eval.json, the nevertwice-embed v2 3-axis LoRA r=4 + Matryoshka evaluation artifact (its keys
#: are metrics and per-axis rows, none pin-named). Diffed with this file's own walk() against e47a0d6:
#: none lost (196 -> 197 artifacts; 309 kinds over 394 values, both unchanged).
#: 2026-12-23, M4.3 confirmatory-2026-12: +1 artifact (docs/confirmatory-2026-12/summary.json) and
#: +2 kinds (code_head, m4_2_guard_bench_v1_deterministic.corpus_sha256) over 401 values; diffed
#: against f844a31 with none lost (200 -> 201 artifacts; 312 -> 314 kinds).
#: 2026-12-24, V5 confirmatory-2026-12 update: no new artifact, +1 kind (v4_code_head in
#: docs/confirmatory-2026-12/summary.json); 201 artifacts unchanged; 314 -> 315 kinds.
#: 2026-12-28, V5 confirmatory-2026-12 A8: no new artifact, +4 kinds, all gained in
#: docs/confirmatory-2026-12/summary.json under v5_confirmatory_2026_12.{code_head, b0_head,
#: prereg_sha256, splits_sha256}; diffed against e32c1a1 with zero keys removed (201 artifacts
#: unchanged; 315 -> 319 kinds over 406 values).
check("the number of pinned artifacts has not moved", len(artifacts) == 201, str(len(artifacts)))
check("and the number of pin KINDS has not moved", len(kinds) == 319,
      f"{len(kinds)} kinds over {len(pins)} values")

print(f"\n{'ALL OK' if not FAILS else f'{FAILS} FAILED'}")
sys.exit(1 if FAILS else 0)
