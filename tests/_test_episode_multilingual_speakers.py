"""Named dialogue keeps source attribution across supported Unicode scripts.

This is source attribution, not an inference about who owns an object or whether
a statement is true. Agent-role transcripts retain their narrower role grammar.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from nevertwice.episodic import extract_episodic_chunks  # noqa: E402


class MultilingualSpeakers(unittest.TestCase):
    def chunks(self, text):
        return extract_episodic_chunks(text, session_date="2026-10-02", session_id="source-roles")

    def test_russian_speakers_do_not_become_the_anonymous_user(self):
        chunks = self.chunks("Ирина: Мои новые ботинки предназначены для прогулок.\n"
                             "Олег: Спасибо, Ирина! Мои новые ботинки для бега.")
        joined = "\n".join(chunks)
        self.assertIn("Speaker: Ирина", joined)
        self.assertIn("Speaker: Олег", joined)
        self.assertNotIn("Speaker: user", joined)
        for chunk in chunks:
            if "Мои новые ботинки для бега" in chunk:
                self.assertIn("Speaker: Олег", chunk)

    def test_other_alphabets_keep_their_literal_source_names(self):
        for first, second in (("Άννα", "Νίκος"), ("李明", "王芳"), ("Élodie", "François")):
            with self.subTest(first=first):
                joined = "\n".join(self.chunks(f"{first}: I may visit the coast.\n"
                                               f"{second}: I visited the coast yesterday."))
                self.assertIn(f"Speaker: {first}", joined)
                self.assertIn(f"Speaker: {second}", joined)
                self.assertIn("I may visit", joined)
                self.assertIn("I visited", joined)
                self.assertNotIn("Speaker: user", joined)

    def test_named_lines_inside_an_assistant_answer_stay_assistant_speech(self):
        joined = "\n".join(self.chunks("user: Please draft a dialogue.\nassistant: "
                                      "An invented example follows.\n"
                                      "Ирина: I chose the copper route.\nОлег: I disagree."))
        self.assertIn("[Assistant context]", joined)
        self.assertIn("Ирина: I chose the copper route", joined)
        self.assertNotIn("Speaker: Ирина", joined)
        self.assertNotIn("Speaker: Олег", joined)

    def test_lowercase_labels_and_numbers_are_not_new_speakers(self):
        joined = "\n".join(self.chunks("Ирина: I have a tentative plan.\n"
                                      "details: Still awaiting confirmation.\n"
                                      "2026: This is a label, not a person."))
        self.assertIn("Speaker: Ирина", joined)
        self.assertIn("details: Still awaiting confirmation", joined)
        self.assertIn("2026: This is a label", joined)
        self.assertNotIn("Speaker: details", joined)
        self.assertNotIn("Speaker: 2026", joined)


if __name__ == "__main__":
    result = unittest.main(verbosity=2, exit=False).result
    raise SystemExit(0 if result.testsRun > 0 and result.wasSuccessful() else 1)
