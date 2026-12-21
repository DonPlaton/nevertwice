"""Independent P1 review: malformed optional context must remain safe omission.

Canonical role/body fields remain valid and match the derived payload. Only the
optional context value is changed; it cannot become a prerequisite for recall.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401, E402 - arm isolation before helper or product imports
from _test_episode_context_delivery import DeliveryFixture  # noqa: E402


class ContextDeliveryReview(DeliveryFixture):
    def test_malformed_optional_source_context_omits_expansion_without_breaking_recall(self):
        for frame in (None, "untrusted", 17, []):
            with self.subTest(frame=frame):
                self.install()
                path = self.vault / self.sources[self.head]["episode_source"]
                header, body = path.read_text(encoding="utf-8").removeprefix("---\n").split("\n---\n", 1)
                meta = {key: json.loads(value) for key, value in
                        (line.split(":", 1) for line in header.splitlines())}
                meta["entry"]["episode_context"] = frame
                path.write_text("---\n" + "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}"
                                for key, value in meta.items()) + "\n---\n" + body,
                                encoding="utf-8", newline="")
                before = path.read_bytes()
                try:
                    hits = self.recall()
                except Exception as exc:
                    self.fail(f"valid canonical evidence with optional context {frame!r} broke recall: {exc!r}")
                self.assertTrue(hits)
                self.assertEqual(hits[0]["stem"], self.head)
                self.assertFalse(any(hit.get("context_of") for hit in hits))
                self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
