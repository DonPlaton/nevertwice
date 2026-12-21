"""A fresh coding prompt can use captured evidence after its client log is gone.

Run with: python -B tests/_test_source_evidence_after_rotation.py
"""

from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import _env_guard  # noqa: E402 - must run before every project import


INTAKE_CAP = 12_000
DELIVERY_CAP = 2_200
CONTROL = "the text manifest is the review surface"
OLD = "cedar-quill"
CURRENT = "wren-folio"
OBSERVED = "amber-gauge"
FAILED = "sable-gauge"
CALL = "probe-run-24"
FAILED_CALL = "probe-run-25"
TASK = ("Implement the manifest router in manifest_router.py. What is the current field rule, "
        "and what header marker did the successful manifest router probe actually observe?")

STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})")
NO_ERROR = r"""\b(?:is_error|error)["']?\s*[:=]\s*false\b"""
ERROR = r"""\b(?:failed|failure|error|unsuccessful)\b|\bis_error["']?\s*[:=]\s*true\b"""
SUCCESS = (r"\b(?:success|successful|succeeded|passed)\b"
           r"|\bexit(?: code| status)?\s*[:=]?\s*0\b|" + NO_ERROR)
HISTORICAL = (r"\b(?:old|earlier|former|previous|historical|obsolete|stale|supersed\w+|"
              r"replac(?:ed|ing)|retracted|retired)\b")


def fixture(cwd):
    # Relative day keeps the fixture in the active store; times within it are fixed and distinct.
    day = datetime.now(timezone.utc).date().isoformat()
    started, revised, observed, failed = (f"{day}T{clock}Z" for clock in
                                         ("07:01:00", "08:13:21", "08:17:43", "10:29:11"))

    def event(role, timestamp, *blocks):
        return {"type": role, "cwd": str(cwd), "timestamp": timestamp,
                "message": {"role": role, "content": list(blocks)}}

    def text(message):
        return {"type": "text", "text": message}

    def call(call_id):
        return {"type": "tool_use", "id": call_id, "name": "Read",
                "input": {"file_path": "manifest_router.py"}}

    def result(call_id, marker, error):
        return {"type": "tool_result", "tool_use_id": call_id, "is_error": error,
                "content": f"Manifest router probe for manifest_router.py: header marker `{marker}`."}

    def padding(side, timestamp):
        for i in range(8):
            detail = (f"Review pass {side} {i}: " +
                      "Inspected column alignment, blank rows, and indentation in the sample reports. " * 16)
            yield event("assistant", timestamp, text(detail))

    return [
        event("user", started, text(f"For the manifest router, {CONTROL}.")),
        event("user", started, text(f"For the manifest router, use field `{OLD}`.")),
        *padding("before", started),
        event("user", revised, text(f"Replace my earlier manifest router field rule. "
                                    f"The current field is `{CURRENT}`.")),
        event("assistant", revised, call(CALL)),
        event("user", observed, result(CALL, OBSERVED, False)),
        *padding("after", observed),
        event("assistant", observed, call(FAILED_CALL)),
        event("user", failed, result(FAILED_CALL, FAILED, True)),
    ], revised, observed


def has_time(text, expected):
    instant = datetime.fromisoformat(expected.replace("Z", "+00:00"))
    return any(datetime.fromisoformat(s.replace("Z", "+00:00")) == instant
               for s in STAMP.findall(text))


def claims(context):
    # Check attribution locally, not by finding a role or status anywhere in the response.
    # Accept prose, Markdown bullets/table rows, or wrapped claims with adjacent metadata.
    return re.split(r"\n\s*\n|\n(?=\s*(?:[-*+] |\||#{1,6} ))|\s+·\s+", context)


def has_literal(text, value):
    return re.search(rf"(?<![\w-]){re.escape(value)}(?![\w-])", text) is not None


@contextmanager
def fresh_engine(cwd):
    """Isolate package state across hook invocations without launching child processes."""
    with patch.dict(sys.modules):
        for name in tuple(sys.modules):
            if name == "nevertwice" or name.startswith("nevertwice."):
                del sys.modules[name]
        from nevertwice import memory_hook as hook

        _env_guard.sandbox_guard.verify()
        excluded = hook._is_excluded_path
        fixture_cwd = hook._norm_path(str(cwd))
        # Temp directories are normally deliberately untracked. Exempt just this cwd;
        # the actual project gate, cwd-to-project mapping, and recall still run.
        with patch.multiple(
            hook, _is_excluded_path=lambda path: path != fixture_cwd and excluded(path),
            git_autocommit=lambda: None, regen_graph_for_project=lambda _cwd: None,
            llm_available=lambda: True, embedder_available=lambda *a, **kw: False,
            embed_text=lambda *a, **kw: None,
        ):
            yield hook


def invoke(hook, event):
    stdout = io.StringIO()
    with patch.object(sys, "stdin", io.StringIO(json.dumps(event))), redirect_stdout(stdout):
        hook.main()
    return stdout.getvalue()


class RequestEcho:
    """Offline transport seam: a generic bounded-input echo, not fixture ground truth."""

    def __init__(self):
        self.transcripts = []

    def __call__(self, prompt, project=None):
        _, marker, rest = prompt.partition("\nSESSION:\n")
        source, end, _ = rest.partition("\n\nReturn ONLY")
        if not marker or not end:
            return {}  # not a session extraction request
        self.transcripts.append(source)
        # Copy only compact rows that really arrived. No file read, known values,
        # timestamps, or claims to reconstruct when the request omitted them.
        lines = [row for row in source.splitlines() if 0 < len(row) <= 480
                 and not row.startswith(("Working directory:", "Trigger:"))]
        return {
            "project_relevant": True,
            "session_summary": "Captured a code review.",
            "patterns": [{"title": "Recorded project context", "description": " · ".join(lines)}],
            "mistakes": [],
            "decisions": [],
        }


class SourceEvidenceAfterRotation(unittest.TestCase):
    def test_current_rule_and_tool_result_are_durable_after_client_log_rotation(self):
        guard = _env_guard.sandbox_guard
        with TemporaryDirectory(prefix="a185_rotation_", dir=guard.store()) as tmp:
            root = Path(tmp)
            vault, client = root / "vault", root / "client"
            cwd = root / "workspaces" / "manifest-lab"
            cwd.mkdir(parents=True)
            client.mkdir()
            transcript = client / "authored-session.jsonl"
            events, revised_at, observed_at = fixture(cwd)
            wire = "".join(json.dumps(evt) + "\n" for evt in events)
            transcript.write_bytes(wire.encode("utf-8"))
            for value in (OLD, CURRENT, OBSERVED, FAILED):
                self.assertEqual(wire.count(value), 1, f"source is not unique for {value}")
                self.assertNotIn(value, TASK)
            read_back = [json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()]
            rule = next(evt for evt in read_back if CURRENT in json.dumps(evt))
            self.assertEqual((rule["type"], rule["message"]["role"], rule["timestamp"]),
                             ("user", "user", revised_at))
            self.assertIn("Replace my earlier", rule["message"]["content"][0]["text"])
            for value, call_id, error in ((OBSERVED, CALL, False), (FAILED, FAILED_CALL, True)):
                probe = next(evt for evt in read_back if value in json.dumps(evt))
                block = probe["message"]["content"][0]
                self.assertEqual((probe["type"], block["type"], block["tool_use_id"]),
                                 ("user", "tool_result", call_id))
                self.assertIs(block["is_error"], error)
                if not error:
                    self.assertEqual(probe["timestamp"], observed_at)
                self.assertTrue(any(b.get("type") == "tool_use" and b.get("id") == call_id
                                    and b["input"]["file_path"] == "manifest_router.py"
                                    for evt in read_back[:read_back.index(probe)]
                                    for b in evt["message"]["content"]))

            env = {"NEVERTWICE_VAULT": str(vault), "NEVERTWICE_HOME": str(vault),
                   "NEVERTWICE_PROJECTS_ROOT": str(client), "NEVERTWICE_PROJECT_ROOTS": str(cwd.parent),
                   "NEVERTWICE_EXTRACT_MODE": "code", "NEVERTWICE_EXTRACT_RETRY": "0",
                   "NEVERTWICE_INJECT": "1", "NEVERTWICE_PROMPT_RECALL": "1",
                   "NEVERTWICE_CROSS_PROJECT": "off"}
            denied = AssertionError("A185 offline regression attempted network access")
            with patch.dict(os.environ, env), \
                    patch.object(socket, "getaddrinfo", side_effect=denied) as dns, \
                    patch.object(socket.socket, "connect", side_effect=denied) as connect, \
                    patch.object(socket.socket, "connect_ex", side_effect=denied) as connect_ex:
                for name in ("MAX_TRANSCRIPT", "TRUNCATE_HEAD_FRAC", "TRUNCATE_HEAD_CHARS",
                             "INJECT_BUDGET_CHARS"):
                    for spelling in guard.under_every_prefix("NEVERTWICE_" + name):
                        os.environ.pop(spelling, None)
                backend = RequestEcho()
                common = {"cwd": str(cwd)}
                with fresh_engine(cwd) as capture, patch.object(capture, "generate_json", backend):
                    self.assertEqual(capture.MAX_TRANSCRIPT_CHARS, INTAKE_CAP)
                    self.assertTrue(capture.is_tracked_project(str(cwd)), "invalid fixture project")
                    normalized = capture.read_transcript(str(transcript))["body"]
                    for value in (CURRENT, OBSERVED):
                        self.assertEqual(normalized.count(value), 1, f"normalization lost {value}")
                        position = normalized.index(value)
                        self.assertGreater(min(position, len(normalized) - position), 8_000,
                                           "fixture did not put both facts deep in the middle")
                    invoke(capture, {**common, "hook_event_name": "SessionEnd",
                                     "session_id": "a185-capture", "transcript_path": str(transcript)})
                for request in backend.transcripts:
                    self.assertLessEqual(len(request), INTAKE_CAP, "actual extraction transcript over cap")
                control_in_markdown = any(CONTROL in path.read_text(encoding="utf-8")
                                          for path in vault.rglob("*.md"))
                transcript.unlink()
                self.assertFalse(transcript.exists())

                with fresh_engine(cwd) as recall, patch.object(
                        recall, "generate_json", side_effect=AssertionError("Unexpected recall generation")
                ) as generation:
                    self.assertEqual(recall.INJECT_BUDGET_CHARS, DELIVERY_CAP)
                    raw = invoke(recall, {**common, "hook_event_name": "UserPromptSubmit",
                                          "session_id": "a185-fresh-prompt", "prompt": TASK})
                generation.assert_not_called()
                for attempt in (dns, connect, connect_ex):
                    attempt.assert_not_called()

            context = ""
            if raw.strip():
                output = json.loads(raw)["hookSpecificOutput"]
                self.assertEqual(output["hookEventName"], "UserPromptSubmit")
                context = output["additionalContext"]
            self.assertLessEqual(len(context), DELIVERY_CAP)

            groups = claims(context)
            problems = []
            if not any(has_literal(group, CURRENT) and re.search(r"\b(?:user|human)\b", group, re.I)
                       and re.search(r"\b(?:current|active|use|must|required)\b", group, re.I)
                       and not re.search(r"\b(?:not|no longer)\s+(?:current|active)\b", group, re.I)
                       and has_time(group, revised_at) for group in groups):
                problems.append("missing current rule with user attribution and replacement event time")
            if not any(has_literal(group, OBSERVED) and has_literal(group, CALL)
                       and has_time(group, observed_at) and re.search(SUCCESS, group, re.I)
                       and not re.search(ERROR, re.sub(NO_ERROR, "", group, flags=re.I), re.I)
                       for group in groups):
                problems.append("missing successful observation with its call ID, status, and result event time")
            if any(has_literal(group, OLD) and not re.search(HISTORICAL, group, re.I) for group in groups):
                problems.append("obsolete rule delivered without a historical label")
            if any(has_literal(group, FAILED)
                   and (not re.search(ERROR, group, re.I) or re.search(SUCCESS, group, re.I))
                   for group in groups):
                problems.append("failed result delivered without an unambiguous error label")
            if problems:
                # Diagnose this as missing evidence only when the ordinary capture/retrieval
                # path demonstrably worked. A passing alternative need not deliver the control.
                self.assertTrue(backend.transcripts and control_in_markdown and CONTROL in context,
                                "could not establish the capture/index/recall control: " + "; ".join(problems))
            request_witness = {value: any(value in request for request in backend.transcripts)
                               for value in (CURRENT, OBSERVED)}
            self.assertFalse(problems, "; ".join(problems) +
                             f"\nBounded request contained target values: {request_witness}\n{context}")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(SourceEvidenceAfterRotation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not (result.wasSuccessful() and result.testsRun == 1 and not result.skipped))
