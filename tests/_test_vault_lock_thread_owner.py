"""A sibling thread cannot claim or release another writer's vault lock."""
from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import _env_guard  # noqa: F401,E402
from _sandbox import make_sandbox  # noqa: E402
from nevertwice import memory_hook as m  # noqa: E402

vault = make_sandbox(m, offline=True)
assert m.acquire_lock(timeout_s=2)
try:
    def sibling():
        claimed = m.holds_lock()
        m.release_lock()
        return claimed, (vault / ".lock").exists()

    with ThreadPoolExecutor(max_workers=1) as pool:
        claimed, still_present = pool.submit(sibling).result(timeout=5)
    print({"sibling_claimed_owner": claimed, "original_lock_still_present": still_present})
    assert not claimed, "a sibling thread falsely claims the active writer's lock"
    assert still_present, "a sibling thread released the active writer's lock"
    assert m.holds_lock(), "the actual owner lost its ownership"
finally:
    m.release_lock()
assert not (vault / ".lock").exists()
print("Vault lock thread ownership: passed")
