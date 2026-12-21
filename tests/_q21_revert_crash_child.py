"""Abruptly stop an owned synthetic revert at its second source-note move."""
import os
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from nevertwice import migrate  # noqa: E402

vault = Path(sys.argv[1]).resolve()
fixtures.bind_vault(vault)
batch, second = sys.argv[2], Path(sys.argv[3]).resolve()
if not second.is_relative_to(vault / "Patterns") or not second.is_file():
    raise SystemExit("Refusing a non-fixture source path")
real_replace = os.replace


def terminate_before_second_move(src, dst):
    if Path(src).resolve() == second:
        os._exit(77)
    return real_replace(src, dst)


with patch.object(os, "replace", side_effect=terminate_before_second_move):
    migrate.revert(batch, dry_run=False)
raise SystemExit("The expected interruption was not reached")
