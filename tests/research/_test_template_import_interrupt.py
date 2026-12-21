"""Publication interruption and filesystem path regressions for the real template loaders."""
from __future__ import annotations

import importlib.util
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path.insert(0, str(ROOT / "tests"))
import _env_guard  # noqa: F401,E402

SOURCE = ROOT / "research" / "v3"
PIN_REL = "github/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/task_eval/gpt_utils.py"
PIN_SHA = "5fc977375878199735acd28fba5ae6f4d657fa0e000c0d2918a90c07b6035793"
QUESTION = "Where did we meet?"


class PublicationInterrupt(BaseException):
    """A fault at the next template line after an incomplete module becomes visible."""


class TemplateImportInterrupt(unittest.TestCase):
    @contextmanager
    def tree(self, folder):
        with tempfile.TemporaryDirectory(prefix="v3_template_interrupt_") as directory:
            root = Path(directory).resolve()
            source = root / folder
            source.mkdir()
            for name in ("templates.py", "corpus_pin_v3.py", "loaders.py"):
                shutil.copyfile(SOURCE / name, source / name)
            try:
                yield source / "templates.py", root / "pins"
            finally:
                for name, module in list(sys.modules.items()):
                    origin = getattr(getattr(module, "__spec__", None), "origin", None)
                    if isinstance(origin, str) and Path(origin).is_relative_to(root):
                        del sys.modules[name]

    def load_template(self, path):
        alias = "_test_template_import_interrupt_fixture"
        self.assertNotIn(alias, sys.modules)
        spec = importlib.util.spec_from_file_location(alias, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[alias] = module
        spec.loader.exec_module(module)
        return module

    def test_interrupt_after_publication_cleans_both_real_dependencies(self):
        for dependency, ready_attr in (("corpus_pin_v3.py", "PINS"), ("loaders.py", "locomo_category")):
            with self.subTest(dependency=dependency), self.tree("source") as (path, pins):
                template = self.load_template(path)
                if dependency == "corpus_pin_v3.py":
                    call = lambda: template._pinned("locomo_answer_prompt", pins)
                    wanted = pins / PIN_REL, PIN_SHA
                else:
                    call = lambda: template.locomo_question(QUESTION, "5", pins_root=pins)
                    wanted = QUESTION

                fault = PublicationInterrupt(dependency)
                observed = []
                attempts = []
                actual_create = importlib.util.module_from_spec

                def track_creation(spec):
                    module = actual_create(spec)
                    if spec.origin == str(path.with_name(dependency)):
                        attempts.append(module)
                    return module

                def interrupt_on_publication(frame, event, arg):
                    if event == "line" and attempts and not observed:
                        module = attempts[0]
                        if sys.modules.get(module.__name__) is module and not hasattr(module, ready_attr):
                            observed.append(module)
                            raise fault
                    return interrupt_on_publication

                def select_template_frames(frame, event, arg):
                    if event == "call" and frame.f_code.co_filename == str(path):
                        return interrupt_on_publication
                    return None

                with patch.object(importlib.util, "module_from_spec", track_creation):
                    before = sys.gettrace()
                    try:
                        sys.settrace(select_template_frames)
                        with self.assertRaises(PublicationInterrupt) as caught:
                            call()
                    finally:
                        sys.settrace(before)
                    self.assertIs(caught.exception, fault)
                    self.assertEqual(observed, attempts)
                    self.assertEqual(len(observed), 1)
                    stranded = observed[0].__name__ in sys.modules
                    try:
                        retried = call()
                    except AttributeError as exc:
                        retried = exc

                self.assertEqual((stranded, retried, len(attempts)), (False, wanted, 2))
                self.assertIsNot(attempts[0], attempts[1])

    def test_file_load_accepts_filesystem_path_spelling(self):
        with self.subTest(path="ordinary Unicode"), self.tree("копия café") as (path, pins):
            template = self.load_template(path)
            self.assertEqual(template._pinned("locomo_answer_prompt", pins), (pins / PIN_REL, PIN_SHA))
            self.assertEqual(template.locomo_question(QUESTION, "5", pins_root=pins), QUESTION)

        with self.subTest(path="surrogate-escaped resolution"), self.tree("source") as (path, _pins):
            # Execute the actual source bytes. Supply the filesystem spelling at the
            # resolution boundary so Windows need not create a surrogate filename.
            resolved = path.with_name("source_\udcff") / path.name
            actual_resolve = Path.resolve

            def resolved_template(self, *args, **kwargs):
                if self == path:
                    return resolved
                return actual_resolve(self, *args, **kwargs)

            with patch.object(Path, "resolve", resolved_template):
                try:
                    template = self.load_template(path)
                except UnicodeEncodeError as exc:
                    self.fail(f"Template initialization rejected the resolved filesystem path: {exc}")
            self.assertEqual(template.HERE, resolved.parent)


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    except SystemExit as status:
        sys.exit(status.code)
