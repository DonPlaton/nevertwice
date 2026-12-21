"""Hold an owned Q13 fixture vault lock until the parent closes stdin."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402 - isolate before engine import
import _test_q13_sqlite_concurrency as fixtures  # noqa: E402
from _test_q13_sqlite_concurrency import m  # noqa: E402

vault = Path(sys.argv[1]).resolve()
fixtures.bind_vault(vault)
if not m.acquire_lock(timeout_s=3):
    raise SystemExit("Could not acquire synthetic fixture lock")
try:
    print("READY", flush=True)
    sys.stdin.readline()
finally:
    m.release_lock()
