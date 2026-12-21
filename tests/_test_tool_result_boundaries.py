"""Boundary regressions found by independent review of tool evidence intake."""
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from nevertwice import episodic, memory_hook as m  # noqa: E402


class ToolResultBoundaryContract(unittest.TestCase):
    def test_truncation_flag_requires_actual_content_loss(self):
        content = "x" * 1927
        lines = m._user_lines([{"type": "tool_result", "tool_use_id": "t",
                                "is_error": False, "content": content}], 2000)
        self.assertEqual(len(lines), 1)
        body = lines[0].removeprefix("tool: ")
        value = json.loads(body)
        self.assertLessEqual(len(body), 2000)
        self.assertTrue(content.startswith(value["content"]))
        self.assertEqual(value["truncated"], value["content"] != content)

    def test_non_wire_json_stays_in_legacy_prose(self):
        valid = '{"tool_use_id":"t","is_error":false,"content":"one","truncated":false}'
        repeated = '{"tool_use_id":"t","is_error":false,"content":"one","content":"two","truncated":false}'
        for line in ("tool:" + valid, "tool: " + repeated):
            with self.subTest(line=line):
                transcript = "user: Prior statement.\n" + line
                self.assertEqual(episodic.extract_episodic_chunks(transcript, session_date="2026-11-17"),
                                 ["[Date: 2026-11-17 | Speaker: user] Prior statement.\n" + line])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ToolResultBoundaryContract)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not (result.wasSuccessful() and result.testsRun == 2 and not result.skipped))
