"""Actual standalone template imports with deterministic dependency-exec barriers."""
from __future__ import annotations

import hashlib
import importlib.util
import shutil
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / "tests" / "_env_guard.py").is_file())
sys.path.insert(0, str(ROOT / "tests"))
import _env_guard  # noqa: F401,E402

SOURCE = ROOT / "research" / "v3"
DEPENDENCIES = ("corpus_pin_v3.py", "loaders.py")
LOCOMO_PIN = "locomo_answer_prompt"
LOCOMO_PATH = "github/3eb6f2c585f5e1699204e3c3bdf7adc5c28cb376/task_eval/gpt_utils.py"
LOCOMO_SHA = "5fc977375878199735acd28fba5ae6f4d657fa0e000c0d2918a90c07b6035793"
AMA_PATH = "github/ddfd319e0be33424288c13806f1eafc63e625b59/src/method/longcontext.py"
AMA_SHA = "1ca39ff291ae22c533a540513ac0b52a07ce367d96f07c9c93351d0ddfa39103"
QUESTION = "When did it happen?"
DATE_SUFFIX = " Use DATE of CONVERSATION to answer with an approximate date."
WAIT_SECONDS = 10


class AbortImport(BaseException):
    """An interrupted import outside the ordinary Exception family."""


class TemplateImportRepair(unittest.TestCase):
    maxDiff = None
    # This observer does not choose the outcome. The first exec is released after
    # a second return, duplicate exec or actual contention on a real RLock.
    _contender_progress = None

    @classmethod
    def setUpClass(cls):
        actual_rlock = threading.RLock
        cls.fixture_paths = set()

        class ObservedRLock:
            def __init__(self, lock):
                self.lock = lock

            def __enter__(self):
                if not self.lock.acquire(blocking=False):
                    if cls._contender_progress is not None:
                        cls._contender_progress.set()
                    self.lock.acquire()
                return self

            def __exit__(self, *exc):
                self.lock.release()

        def observe_rlock(*args, **kwargs):
            lock = actual_rlock(*args, **kwargs)
            caller = sys._getframe(1).f_code.co_filename
            return ObservedRLock(lock) if caller in cls.fixture_paths else lock

        lock_observer = patch.object(threading, "RLock", observe_rlock)
        lock_observer.start()
        cls.addClassCleanup(lock_observer.stop)

    @contextmanager
    def workspace(self):
        with tempfile.TemporaryDirectory(prefix="v3_template_import_") as directory:
            root = Path(directory).resolve()
            try:
                yield root
            finally:
                for name, mod in list(sys.modules.items()):
                    origin = getattr(getattr(mod, "__spec__", None), "origin", None)
                    if isinstance(origin, str) and Path(origin).is_relative_to(root):
                        del sys.modules[name]
                self.fixture_paths.difference_update(
                    path for path in tuple(self.fixture_paths) if Path(path).is_relative_to(root)
                )

    def copy_tree(self, directory):
        directory.mkdir()
        for name in ("templates.py", *DEPENDENCIES):
            shutil.copyfile(SOURCE / name, directory / name)
        path = directory / "templates.py"
        self.fixture_paths.add(str(path))
        return path

    def load_template(self, path, label):
        name = f"_test_template_import_{label}"
        self.assertNotIn(name, sys.modules)
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    @contextmanager
    def observe_exec(self, paths, observer):
        actual_spec = importlib.util.spec_from_file_location

        def wrapped_spec(name, location=None, *args, **kwargs):
            spec = actual_spec(name, location, *args, **kwargs)
            if location is not None and Path(location) in paths:
                execute = spec.loader.exec_module
                spec.loader.exec_module = lambda module: observer(module, execute)
            return spec

        with patch.object(importlib.util, "spec_from_file_location", wrapped_spec):
            yield

    def result(self, module, dependency, pins_root):
        if dependency == "corpus_pin_v3.py":
            return module._pinned(LOCOMO_PIN, pins_root)
        return module.locomo_question(QUESTION, "5", pins_root=pins_root)

    def expected(self, dependency, pins_root):
        if dependency == "corpus_pin_v3.py":
            return pins_root / LOCOMO_PATH, LOCOMO_SHA
        return QUESTION

    def test_contended_standalone_instances_get_completed_modules(self):
        for dependency in DEPENDENCIES:
            with self.subTest(dependency=dependency), self.workspace() as root:
                path = self.copy_tree(root / "src")
                first = self.load_template(path, "first")
                second = self.load_template(path, "second")
                first_exec, release, progress = threading.Event(), threading.Event(), threading.Event()
                executions = []
                outcomes = {}
                workers = []

                def observe(module, execute):
                    executions.append(module.__spec__.origin)
                    if len(executions) == 1:
                        first_exec.set()
                        if not release.wait(WAIT_SECONDS):
                            raise AssertionError("the test did not release dependency exec")
                    else:
                        progress.set()
                    execute(module)

                def invoke(which, template):
                    try:
                        outcomes[which] = self.result(template, dependency, root)
                    except BaseException as exc:
                        outcomes[which] = exc
                    finally:
                        if which == "second":
                            progress.set()

                def start(which, template):
                    worker = threading.Thread(target=invoke, args=(which, template), daemon=True)
                    worker.start()
                    workers.append(worker)

                type(self)._contender_progress = progress
                try:
                    with self.observe_exec({path.with_name(dependency)}, observe):
                        try:
                            start("first", first)
                            self.assertTrue(first_exec.wait(WAIT_SECONDS), "first dependency did not enter exec")
                            start("second", second)
                            self.assertTrue(progress.wait(WAIT_SECONDS), "second caller made no observed progress")
                        finally:
                            release.set()
                            for worker in workers:
                                worker.join(WAIT_SECONDS)
                finally:
                    type(self)._contender_progress = None

                self.assertFalse(any(worker.is_alive() for worker in workers), "dependency load did not terminate")
                wanted = self.expected(dependency, root)
                self.assertEqual(outcomes, {"first": wanted, "second": wanted})
                self.assertEqual(executions, [str(path.with_name(dependency))])

    def test_failed_exec_unregisters_and_retries_each_dependency(self):
        for dependency, error in zip(DEPENDENCIES, (RuntimeError("broken import"), AbortImport("interrupted import"))):
            with self.subTest(dependency=dependency), self.workspace() as root:
                path = self.copy_tree(root / "src")
                template = self.load_template(path, "retry")
                executions = []

                def observe(module, execute):
                    executions.append(module)
                    self.assertIs(sys.modules.get(module.__name__), module)
                    if len(executions) == 1:
                        raise error
                    execute(module)

                with self.observe_exec({path.with_name(dependency)}, observe):
                    with self.assertRaises(type(error)) as caught:
                        self.result(template, dependency, root)
                    self.assertIs(caught.exception, error)
                    failed_name = executions[0].__name__
                    left_registered = failed_name in sys.modules
                    try:
                        retried = self.result(template, dependency, root)
                    except Exception as exc:
                        retried = exc

                self.assertEqual((left_registered, retried, len(executions)),
                                 (False, self.expected(dependency, root), 2))
                self.assertIsNot(executions[0], executions[1])

    def test_distinct_source_trees_load_their_own_exact_siblings(self):
        with self.workspace() as root:
            one, two = self.copy_tree(root / "one"), self.copy_tree(root / "two")
            expected = [path.with_name(dep) for path in (one, two) for dep in DEPENDENCIES]
            origins = []

            def observe(module, execute):
                execute(module)
                origins.append(Path(module.__spec__.origin))

            with self.observe_exec(set(expected), observe):
                for label, path in (("one", one), ("two", two), ("alias", one)):
                    template = self.load_template(path, label)
                    for dependency in DEPENDENCIES:
                        self.assertEqual(self.result(template, dependency, root), self.expected(dependency, root))

            self.assertEqual(origins, expected)

    def test_pin_tables_category_validation_and_rendering_stay_exact(self):
        with self.workspace() as root:
            template = self.load_template(self.copy_tree(root / "src"), "compatibility")
            pins = root / "pins"
            self.assertEqual(template._pinned(LOCOMO_PIN, pins), (pins / LOCOMO_PATH, LOCOMO_SHA))
            self.assertEqual(template._pinned("ama_method_longcontext", pins), (pins / AMA_PATH, AMA_SHA))

            pin_path = pins / LOCOMO_PATH
            pin_path.parent.mkdir(parents=True)
            raw = ("QA_PROMPT = '\\nBased on the above context.\\nQuestion: {} Short answer:'\n"
                   f"DATE_SUFFIX = {DATE_SUFFIX!r}\n").encode("utf-8")
            pin_path.write_bytes(raw)
            with self.assertRaisesRegex(template.TemplateError, "the pinned file is not the pin"):
                template.locomo_question(QUESTION, 2, pins_root=pins)

            # Use the actual pin table and path resolver, substituting only the digest of this local fixture.
            with patch.dict(template._cp().PINS[LOCOMO_PIN], sha256=hashlib.sha256(raw).hexdigest()):
                for category in (2, " 2 "):
                    self.assertEqual(template.locomo_question(QUESTION, category, pins_root=pins),
                                     QUESTION + DATE_SUFFIX)
                for category in (5, "5", None):
                    self.assertEqual(template.locomo_question(QUESTION, category, pins_root=pins), QUESTION)
                for category, reason in ((True, "is a bool, not a category number"),
                                         ("two", "is not a category number"), ("٢", "is not a category number")):
                    with self.assertRaisesRegex(template.TemplateError, reason):
                        template.locomo_question(QUESTION, category, pins_root=pins)

                stand = template.stand_template("S4", pins_root=pins)
                self.assertEqual(template.render(stand, {"context": "note {A}", "question": QUESTION}),
                                 "note {A}\n\n\nBased on the above context.\nQuestion: When did it happen?\n"
                                 "Finish your reply with one line: SHORT ANSWER: <at most 15 words>")


if __name__ == "__main__":
    try:
        unittest.main(verbosity=2)
    except SystemExit as status:
        sys.exit(status.code)
