"""The documented QA command must reach evaluation on a valid oracle fixture."""
import io
import sys
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "research")]
import _env_guard  # noqa: F401,E402
import qa_eval as qa  # noqa: E402

data = [{"question_id": "fixture-1", "question_type": "single-session-user",
         "question": "What color is the shed?", "answer": "blue",
         "answer_session_ids": ["fixture-session"]}]
pool = {"fixture-session": "user: My shed is blue."}


def llm(prompt, **kwargs):
    return {"correct": True} if "REFERENCE ANSWER:" in prompt else {"answer": "blue"}


output, error = io.StringIO(), None
with ExitStack() as stack:
    for key, value in {"SETTING": "oracle", "SAVE": False, "XRERANK": False,
                       "REASONER": False, "CLOUD_PACED": False, "CONCURRENCY": 1,
                       "LIMIT": None, "STRATIFY": None}.items():
        stack.enter_context(patch.object(qa, key, value))
    stack.enter_context(patch.object(qa.le, "load", return_value=(data, pool, 0)))
    stack.enter_context(patch.object(qa, "_load_cache", return_value={}))
    stack.enter_context(patch.object(qa, "_save_cache", lambda *a: None))
    stack.enter_context(patch.object(qa.m, "generate_json", llm))
    try:
        with redirect_stdout(output):
            qa.run()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"

ok = error is None and "overall accuracy: 1.000   (n=1)" in output.getvalue()
print(("ok " if ok else "FAIL ") + "QA run evaluates and reports the oracle fixture")
if not ok:
    print(error or output.getvalue())
raise SystemExit(not ok)
