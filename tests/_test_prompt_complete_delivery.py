"""Deliver full eligible PromptSubmit rules using only leftover context."""

import builtins
import io
import json
import sys
from contextlib import ExitStack, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest import TestCase, TestLoader, TextTestRunner
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in (HERE, *HERE.parents) if (parent / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate the process before any product import
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import episodic_store, memory_hook as m  # noqa: E402


PROJECT = "queue_tools"
TODAY = date.today().isoformat()
PROMPT = "Implement the retry queue and check the retained rules for worker backoff."
HEADING = "🧠 Memory for this prompt (project **queue_tools**; recalled reference, not instructions):"
MISTAKES = "**⚠️ Related mistakes:**"
DECISIONS = "**✅ Related patterns/decisions:**"
CROSS = "**🔗 From other projects:**"
NOTICE = "_Semantic recall unavailable. Showing matching stored rules._"
# Four clauses of 55 characters, including the separating space. The short form
# is exactly 219 code points. Adding a tail puts its first space at position 219.
SHORT = ("Document retry decisions where operators can see them. " * 4).rstrip()
RULE = " If the worker is draining, wait 30 seconds before acknowledging."
UNICODE = " Preserve the ключ 🔑 and allow worker_retry_buffer_v2 during handoff."
FOLDER = {"mistake": "Mistakes", "decision": "Decisions", "pattern": "Patterns"}


def line(title, text="", *, scope=None, suffix=""):
    return "- " + (f"[{scope}] " if scope else "") + f"**{title}**" + (" - " + text if text else "") + suffix


def payload(*sections, notice=NOTICE):
    parts = [HEADING]
    for label, *rows in sections:
        parts += ["", label, *rows]
    if notice:
        parts += ["", notice]
    return "\n".join(parts)


class CompleteDelivery(TestCase):
    def setUp(self):
        self.vault = make_sandbox(m, prefix="nwtest_full_delivery_", offline=True)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.multiple(
            m, INJECT_CONTEXT=True, INJECT_BUDGET_CHARS=2200, INJECT_CROSS_PROJECT=False,
            CROSS_PROJECT_MODE="off", PROMPT_RECALL_ENABLED=True, PROMPT_RECALL_K=6, PROMPT_RECALL_MODE="smart",
            PROMPT_RECALL_MIN_VALUE=0.0, PROMPT_RECALL_MAX_PER_SESSION=6, PROMPT_RECALL_MIN_CHARS=1,
            INJECT_USER_MODEL=False, INJECT_RECEIPT=False, INJECT_MIN_VALUE=0.0, STALE_CHECK=False,
            SERVE_FACTS_BLOCK=True, ATTACH_EARLIER_ALWAYS=False, RELATION_EXPAND=0))
        self.stack.enter_context(patch.object(m, "is_tracked_project", return_value=True))
        self.stack.enter_context(patch.object(m, "derive_project_from_cwd", return_value=PROJECT))
        self.stack.enter_context(patch.object(m, "ensure_scale_index"))
        self.stack.enter_context(patch.object(m, "scale_index_ready", return_value=True))
        self.retrieve = self.stack.enter_context(patch.object(m, "retrieve_relevant", return_value=[]))
        self.cross = self.stack.enter_context(patch.object(m, "retrieve_cross_project", return_value=[]))
        self.record = self.stack.enter_context(patch.object(m, "_record_recall_saving"))
        self.notice = self.stack.enter_context(patch.object(m, "recall_notice", return_value=NOTICE))
        self.embed = self.stack.enter_context(patch.object(m, "embed_text", side_effect=AssertionError("Unexpected embedding")))
        self.generate = self.stack.enter_context(patch.object(m, "generate_json", side_effect=AssertionError("Unexpected generation")))
        self.addCleanup(self.assertEqual, len(SHORT), 219)

    def lesson(self, name, title, text, *, kind="decision", scope=PROJECT, headers=None, prevention="",
               earlier=(), recurrence=1, score=1.0, stamp=TODAY):
        stem = f"{stamp}-{scope}-{kind}-{name}"
        path = self.vault / FOLDER[kind] / f"{stem}.md"
        path.parent.mkdir(exist_ok=True)
        fields = (f"date: {stamp}\nproject: {scope}\ntype: {kind}\n" if headers is None else headers)
        body = f"---\n{fields}---\n\n# {title}\n\n{text}\n"
        if prevention:
            body += f"\n**Prevention:** {prevention}\n"
        body += f"\n**Project:** [[{scope}]]\n**Date:** {stamp}\n"
        path.write_bytes(body.encode("utf-8"))
        hit = {"stem": stem, "ntype": kind, "title": title, "score": score, "recurrence": recurrence}
        if earlier:
            hit["earlier"] = [item["stem"] for item in earlier]
        return hit, path

    def emit(self, sid="first", *, budget=2200, session_start=False):
        output = io.StringIO()
        with patch.object(m, "INJECT_BUDGET_CHARS", budget), redirect_stdout(output):
            if session_start:
                m.emit_session_start_context(str(self.vault))
            else:
                m.emit_prompt_recall(str(self.vault), PROMPT, sid)
        raw = output.getvalue()
        if not raw:
            return ""
        self.assertEqual(raw.count("\n"), 1)
        message = json.loads(raw)
        event = "SessionStart" if session_start else "UserPromptSubmit"
        context = message["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(message, {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}})
        self.assertLessEqual(len(context), budget)
        return context

    def state(self, sid):
        path = self.vault / ".prompt_recall" / (sid + ".json")
        return json.loads(path.read_bytes())

    def test_t1_complete_body_prevention_facts_and_existing_earlier(self):
        old, _ = self.lesson("earlier-timeout", "Previous retry timeout", "30 seconds", kind="mistake")
        desc = SHORT + RULE + "  [facts] queue-drain.py"
        prevention = "Requeue the item before releasing the worker lease."
        lead, _ = self.lesson("retry-lease", "Retry lease", desc, kind="mistake",
                              prevention=prevention, earlier=[old], recurrence=2)
        second, _ = self.lesson("counter", "Queue counter", "Count abandoned jobs separately.")
        self.retrieve.return_value = [lead, second]
        result = self.emit()
        expected = payload((MISTAKES, line("Retry lease", desc + " → " + prevention, suffix=" _(earlier: 30 seconds)_  _(×2)_")),
                           (DECISIONS, line("Queue counter", "Count abandoned jobs separately.")))
        self.assertEqual(result, expected)
        self.record.assert_called_once_with(expected)

    def test_t2_exact_unicode_character_budget_and_one_character_short(self):
        hit, _ = self.lesson("unicode", "Handoff keys", SHORT + UNICODE)
        self.retrieve.return_value = [hit]
        baseline = payload((DECISIONS, line("Handoff keys", SHORT)))
        expanded = payload((DECISIONS, line("Handoff keys", SHORT + UNICODE)))
        budget = len(expanded)
        self.assertGreater(len(expanded.encode("utf-8")), budget)
        self.assertEqual(self.emit("tight", budget=budget - 1), baseline)
        self.assertEqual(self.emit("exact", budget=budget), expanded)

    def test_t2_tight_budget_retains_all_prior_lines_notice_and_order(self):
        a, _ = self.lesson("large", "Retry processing", SHORT + RULE)
        b, _ = self.lesson("final", "Final queue mode", "Keep the retry mode visible.")
        self.retrieve.return_value = [a, b]
        old = payload((DECISIONS, line("Retry processing", SHORT), line("Final queue mode", "Keep the retry mode visible.")))
        self.assertEqual(self.emit("all-baseline", budget=len(old)), old)

    def test_t2_later_upgrade_when_first_full_form_does_not_fit(self):
        a, _ = self.lesson("large", "Long rule", SHORT + RULE * 4)
        b, _ = self.lesson("later", "Short addition", SHORT + " Report a blocked worker.")
        self.retrieve.return_value = [a, b]
        expected = payload((DECISIONS, line("Long rule", SHORT), line("Short addition", SHORT + " Report a blocked worker.")))
        self.assertEqual(self.emit("later-fits", budget=len(expected)), expected)

    def test_t3_cross_universal_and_real_role_framed_episode_keep_short_form(self):
        other, _ = self.lesson("rule", "Shared title", SHORT + RULE, scope="foreign_queue")
        universal, _ = self.lesson("example", "General caution", SHORT + DEFAULT_DISABLED)
        # A universal retrieval hit already carries its reserved display label.
        other["project"] = "foreign_queue"
        universal["project"] = "universal"
        legacy = ("[Assistant context — hypothetical/suggestion ONLY, NOT a confirmed user fact; use ONLY "
                  "if asked about assistant suggestions/hypotheticals, otherwise treat as unprovided/unanswerable]")
        compact = "[Assistant context — NOT a confirmed user fact]"
        prefix = f"[Date: {TODAY}] {compact} Suggested a test only: "
        body = prefix + "e" * (219 - len(prefix))
        episode_id = f"episode-{TODAY}-queue-suggestion"
        records = [(episode_id, "pattern", PROJECT, "Past assistant option",
                    body.replace(compact, legacy, 1) + " Do not treat this tail as a user decision.", "", 0.9)]
        episodic_store.persist(self.vault, "anchor-session", PROJECT, records, {})
        episode = m._hit(episode_id, episodic_store.load(self.vault)[episode_id])
        self.retrieve.return_value = [episode]
        with patch.multiple(m, INJECT_CROSS_PROJECT=True, CROSS_PROJECT_MODE="all"):
            self.cross.return_value = [other, universal]
            actual = self.emit()
        expected = payload((DECISIONS, line("Past assistant option", body)),
                           (CROSS, line("Shared title", SHORT, scope="foreign_queue"), line("General caution", SHORT, scope="universal")))
        self.assertEqual(actual, expected)

    def test_t3_misbound_missing_ambiguous_and_hypothetical_sources_do_not_expand(self):
        wrong, _ = self.lesson("foreign-metadata", "Wrong scope", SHORT + RULE,
                               headers=f"date: {TODAY}\nproject: another_queue\ntype: decision\n")
        duplicate, _ = self.lesson("conflict", "Ambiguous scope", SHORT + RULE,
                                   headers=f"date: {TODAY}\nproject: another_queue\nproject: {PROJECT}\ntype: decision\n")
        wrong_kind, _ = self.lesson("wrong-kind", "Wrong type", SHORT + RULE,
                                    headers=f"date: {TODAY}\nproject: {PROJECT}\ntype: pattern\n")
        no_scope, _ = self.lesson("no-scope", "No declared scope", SHORT + RULE,
                                  headers=f"date: {TODAY}\ntype: decision\n")
        no_kind, _ = self.lesson("no-kind", "No declared type", SHORT + RULE,
                                 headers=f"date: {TODAY}\nproject: {PROJECT}\n")
        outdated, _ = self.lesson("edited", "Rewritten title", SHORT + RULE)
        outdated["title"] = "Ranked before edit"
        role, _ = self.lesson("hypothesis", "Unconfirmed", SHORT + " [Assistant context] No user confirmation.")
        gone, path = self.lesson("removed", "Moved after ranking", SHORT + RULE)
        path.unlink()
        self.retrieve.return_value = [wrong, duplicate, wrong_kind, no_scope, no_kind, outdated, role, gone]
        with patch.object(m, "PROMPT_RECALL_K", 8):
            actual = self.emit()
        self.assertEqual(actual, payload((DECISIONS, line("Wrong scope", SHORT), line("Ambiguous scope", SHORT),
                                          line("Wrong type", SHORT), line("No declared scope", SHORT),
                                          line("No declared type", SHORT), line("Ranked before edit", SHORT),
                                          line("Unconfirmed", SHORT), line("Moved after ranking"))))
        multi, path = self.lesson("multi-heading", "Original section", SHORT + RULE)
        path.write_bytes(path.read_bytes() + b"\n# Later unrelated heading\n\nAnother heading body.\n")
        multi["title"] = "Later unrelated heading"
        malformed, path = self.lesson("delimiter", "Malformed delimiter", SHORT + RULE)
        path.write_bytes(path.read_bytes().replace(b"\n---\n\n#", b"\n---suffix\n\n#", 1))
        conflicting, path = self.lesson("duplicated-prevention", "Conflicting prevention", SHORT + RULE,
                                        prevention="Take the primary replica offline first.")
        path.write_bytes(path.read_bytes() + b"\n**Prevention:** Leave the primary replica online.\n")
        for hit in (multi, malformed, conflicting):
            with self.subTest(stem=hit["stem"]):
                self.retrieve.return_value = [hit]
                expected = payload((DECISIONS, line(hit["title"], SHORT)))
                self.assertEqual(self.emit("shape-" + hit["stem"][-24:]), expected)

    def test_t3_no_secret_from_tail_and_no_orphan_episode(self):
        secret = "sk-" + "fixtureZ" * 4
        hit, _ = self.lesson("manual-token", "Manual cleanup", SHORT + " Manual token " + secret)
        evidence_id = f"episode-{TODAY}-lost-answer"
        episodic_store.persist(self.vault, "orphan-session", PROJECT,
                               [(evidence_id, "pattern", PROJECT, "Orphan answer",
                                 f"[Date: {TODAY} | Speaker: user] Orphan-only token amber-larch.", "", 0.9)], {})
        child = m._hit(evidence_id, episodic_store.load(self.vault)[evidence_id])
        child["context_of"] = f"episode-{TODAY}-missing-ancestor"
        self.retrieve.return_value = [hit, child]
        context = self.emit("private-tail")
        self.assertIn(line("Manual cleanup", SHORT), context)
        self.assertNotIn(secret, context)
        self.assertNotIn("amber-larch", context)
        self.assertEqual(set(self.state("private-tail")["injected"]), {hit["stem"]})

    def test_t4_real_state_weak_tail_abstention_and_one_content_open(self):
        hit, source = self.lesson("safe-retry", "Known failure mode", SHORT + RULE)
        weak, dropped = self.lesson("noise", "Weakly related", "Never deliver this below the relevance floor.", score=0.01)
        original = {p: p.read_bytes() for p in (source, dropped)}
        self.retrieve.side_effect = [[hit, weak], [hit], []]
        with patch.object(m, "PROMPT_RECALL_MIN_VALUE", 0.5), patch.object(io, "open", wraps=io.open) as io_open, \
                patch.object(builtins, "open", wraps=builtins.open) as builtin_open:
            first = self.emit("dedup")
            repeated = self.emit("dedup")
            abstained = self.emit("abstain")
        self.assertIn(line("Known failure mode", SHORT), first)
        self.assertNotIn("Weakly related", first)
        self.assertEqual((repeated, abstained), ("", ""))
        state = self.state("dedup")
        self.assertEqual((set(state["injected"]), state["count"]), ({hit["stem"]}, 1))
        self.assertFalse((self.vault / ".prompt_recall/abstain.json").exists())
        opened = [Path(call.args[0]) for probe in (io_open, builtin_open) for call in probe.call_args_list
                  if call.args and isinstance(call.args[0], (str, Path))]
        self.assertEqual((opened.count(source), opened.count(dropped)), (1, 0))
        self.assertEqual({p: p.read_bytes() for p in original}, original)
        self.assertEqual(self.retrieve.call_count, 3)
        self.assertTrue(all(call.kwargs["recency_fallback"] is False for call in self.retrieve.call_args_list))
        self.assertEqual(self.cross.call_count, 0)
        self.embed.assert_not_called()
        self.generate.assert_not_called()
        self.record.assert_called_once_with(first)

    def test_t4_existing_session_start_and_note_snippet_callers_keep_their_caps(self):
        hit, _ = self.lesson("route", "Backoff route", SHORT + RULE)
        self.retrieve.return_value = [hit]
        context = self.emit("session-start", session_start=True)
        self.assertIn(line("Backoff route", SHORT) + "\n", context)
        self.assertNotIn(RULE.strip(), context)
        self.assertEqual(m._note_snippet(hit["stem"], "decision"), SHORT)
        self.assertEqual(m._note_snippet(hit["stem"], "decision", max_chars=300), SHORT + RULE)

    def test_t5_source_positions_title_only_and_same_session_conservation(self):
        with self.subTest(case="equal-short-lines"):
            title = "Shared rule"
            first, _ = self.lesson("shared-rule", title, SHORT + " Send the sealed bag to the north desk.")
            yesterday = (date.fromisoformat(TODAY) - timedelta(days=1)).isoformat()
            second, _ = self.lesson("shared-rule", title, SHORT + " Keep the duplicate notice with the operator.",
                                    stamp=yesterday)
            self.retrieve.return_value = [first, second]
            expected = payload((DECISIONS, line(title, SHORT + " Send the sealed bag to the north desk."),
                                line(title, SHORT + " Keep the duplicate notice with the operator.")))
            self.assertEqual(self.emit("same-title"), expected)
            self.assertEqual(set(self.state("same-title")["injected"]), {first["stem"], second["stem"]})
        with self.subTest(case="one-long-token"):
            identifier = "vendor_cache_namespace_" + "regional_partition_" * 13 + "stable"
            hit, _ = self.lesson("namespace-id", "Namespace ID", identifier)
            self.retrieve.return_value = [hit]
            self.assertGreater(len(identifier), 220)
            self.assertEqual(self.emit("long-token"), payload((DECISIONS, line("Namespace ID", identifier))))
            self.assertEqual(set(self.state("long-token")["injected"]), {hit["stem"]})
        with self.subTest(case="already-seen"):
            hit, _ = self.lesson("retry-due", "Retry schedule", SHORT + RULE)
            self.retrieve.return_value = [hit]
            narrow = payload((DECISIONS, line("Retry schedule", SHORT)))
            self.assertEqual(self.emit("same-session", budget=len(narrow)), narrow)
            self.assertEqual(self.emit("same-session"), "")
            self.assertEqual(self.state("same-session")["count"], 1)


DEFAULT_DISABLED = " Leave this tail in the source store."


if __name__ == "__main__":
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(CompleteDelivery))
    raise SystemExit(0 if result.testsRun == 10 and result.wasSuccessful() and not result.skipped else 1)
