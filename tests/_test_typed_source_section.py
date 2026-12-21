"""Only the canonical Markdown body can authorize a typed expansion."""
from pathlib import Path
import sys
from unittest import TestCase, TestLoader, TextTestRunner

HERE = Path(__file__).resolve().parent
ROOT = next(path for path in HERE.parents if (path / "tests/_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before product imports
import _test_prompt_complete_delivery as fixture  # noqa: E402


class TypedSourceSection(TestCase):
    def setUp(self):
        self.delivery = fixture.CompleteDelivery()
        self.addCleanup(self.delivery.doCleanups)
        self.delivery.setUp()

    def test_metadata_and_shadow_delimiters_cannot_authorize_tail(self):
        fields = f"date: {fixture.TODAY}\nproject: {fixture.PROJECT}\ntype: decision\n"
        short_header = "extra_context: " + fixture.SHORT.removesuffix(" operators can see them.")
        for stem, header_extra, expected_short, canary in (
            ("shadow-delimiter", "---suffix\n# Foreign heading\n\n" + fixture.SHORT,
             fixture.SHORT, "Shadow section canary."),
            ("header-comment", "# Editor heading\nextra_context: " + fixture.SHORT,
             short_header, "Header metadata canary."),
        ):
            with self.subTest(case=stem):
                hit, source = self.delivery.lesson(
                    stem, "Ranked title", "The real canonical lesson.",
                    headers=f"{fields}{header_extra} {canary}\n")
                before = source.read_bytes()
                self.delivery.retrieve.return_value = [hit]
                context = self.delivery.emit(stem)
                state = self.delivery.state(stem)
                self.assertEqual((state["injected"], state["count"]), ([hit["stem"]], 1))
                self.assertEqual(source.read_bytes(), before)
                self.delivery.embed.assert_not_called()
                self.delivery.generate.assert_not_called()
                self.assertNotIn(canary, context)
                expected = fixture.payload((fixture.DECISIONS, fixture.line("Ranked title", expected_short)))
                self.assertEqual(context, expected)


if __name__ == "__main__":
    result = TextTestRunner(verbosity=2).run(TestLoader().loadTestsFromTestCase(TypedSourceSection))
    raise SystemExit(0 if result.testsRun == 1 and result.wasSuccessful() and not result.skipped else 1)
