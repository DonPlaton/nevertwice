#!/usr/bin/env python3
"""Optional trained cross-encoder reranker - the one precision lever that actually works.

Measured on LongMemEval-oracle (940 sessions / 500 questions, external ground truth):
reranking the calibrated-fusion top-10 with the purpose-trained cross-encoder bge-reranker-v2-m3
lifts recall@1 0.550 → 0.614 and MRR 0.657 → 0.712. This is the
opposite of a *promptable* LLM reranker, which DEGRADES recall@1 - see
research/W2_PRECISION.md. So this is the reranker Nevertwice ships.

Opting in: `pip install nevertwice[reranker]`, then one run with NEVERTWICE_XRERANK=1
(that first run downloads the ~2 GB model from HuggingFace). From then on it stays on by
itself - `auto` means "deps installed, model already cached, AND torch built for a GPU", so a
machine that merely has torch for other work never gets a surprise download and a machine
without a GPU never gets a surprise nine seconds a query. NEVERTWICE_XRERANK=1/0 forces it
either way. Heavy deps (torch + transformers) import lazily ONLY when a rerank actually
runs, so the stdlib core stays dependency-free for everyone else.

It does not run *best* on a GPU; outside one it does not run. Measured 2026-09-22 at the
shipped pool of 15 candidates: **36.7 ms on a GPU, 8 911 ms on the CPU** - a factor of 243,
linear in the pool at 2.45-2.56 ms a passage on the GPU. Model load is ~9.1 s on the GPU and
~6.7 s on the CPU, so a process that lives for one query cannot use this at all regardless of
device: the reranker needs a resident process AND a GPU, which is an architecture and not a
setting.

`ResidentReranker` keeps the loaded model alive across queries inside a single-flight,
thread-safe worker with lazy startup, bounded request timeout, idle auto-unload, explicit
`close()` / `atexit` shutdown, and deterministic fallback accounting.
"""
import atexit
import concurrent.futures
import importlib.util
import math
import os
import re
import sys
import threading
import time
from pathlib import Path

MODEL = os.environ.get("NEVERTWICE_XRERANK_MODEL", "BAAI/bge-reranker-v2-m3")
try:                                     # optional module stays standalone; degrade, don't crash
    MAX_LEN = int(os.environ.get("NEVERTWICE_XRERANK_MAXLEN", "") or 512)
except ValueError:
    MAX_LEN = 512


def _parse_float_env(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        val = float(raw)
    except ValueError:
        return default
    if not math.isfinite(val) or val < minimum:
        return default
    return val


DEFAULT_REQUEST_TIMEOUT_S = _parse_float_env("NEVERTWICE_XRERANK_TIMEOUT_S", 30.0, minimum=0.001)
DEFAULT_IDLE_TIMEOUT_S = _parse_float_env("NEVERTWICE_XRERANK_IDLE_S", 300.0, minimum=0.0)
_CUDA_DEVICE_RE = re.compile(r"^cuda(?::\d+)?$")

_state_lock = threading.Lock()
_fallback_lock = threading.Lock()
_fallback_tls = threading.local()

_state: dict = {
    "last_fallback": False,
    "last_error": None,
    "fallback_count": 0,
}


def last_fallback() -> bool:
    """True when this thread's most recent ``reorder()`` degraded without scoring."""
    return bool(getattr(_fallback_tls, "last_fallback", False))


def last_error() -> str | None:
    """Error string from this thread's most recent fallback ``reorder()``, or None."""
    return getattr(_fallback_tls, "last_error", None)


def fallback_count() -> int:
    """Cumulative count of ``reorder()`` fallbacks across all threads in this process."""
    with _fallback_lock:
        return int(_state.get("fallback_count", 0))


def _record_fallback(exc_or_msg: BaseException | str) -> None:
    msg = (f"{type(exc_or_msg).__name__}: {exc_or_msg}"
           if isinstance(exc_or_msg, BaseException) else str(exc_or_msg))
    _fallback_tls.last_fallback = True
    _fallback_tls.last_error = msg
    with _fallback_lock:
        _state["last_fallback"] = True
        _state["last_error"] = msg
        _state["fallback_count"] = int(_state.get("fallback_count", 0)) + 1
    try:
        sys.stderr.write(f"[nevertwice] cross-encoder fallback: {msg}\n")
    except Exception:                    # noqa: BLE001 - stderr failure must not break recall
        pass


def _clear_state_bundle() -> None:
    with _state_lock:
        for key in ("tok", "model", "dev", "torch", "_config"):
            _state.pop(key, None)


def _commit_state_bundle(bundle: dict) -> None:
    if not isinstance(bundle, dict) or bundle is _state:
        return
    with _state_lock:
        for key in ("tok", "model", "dev", "torch", "_config"):
            if key in bundle:
                _state[key] = bundle[key]


def _model_cached() -> bool:
    """True when the reranker model is already in the local HuggingFace cache. The auto
    switch requires this so it can never trigger a surprise ~2 GB download: torch on the
    machine proves nothing (every ML box has torch for other reasons)."""
    # HF_HUB_CACHE is the CURRENT canonical override (huggingface_hub gives it
    # precedence); HUGGINGFACE_HUB_CACHE is its legacy alias; HF_HOME moves the
    # whole tree. Missing HF_HUB_CACHE made auto-enable never engage for users
    # who relocated the cache with the modern variable.
    hub = Path(os.environ.get("HF_HUB_CACHE")
               or os.environ.get("HUGGINGFACE_HUB_CACHE")
               or Path(os.environ.get("HF_HOME") or Path.home() / ".cache" / "huggingface") / "hub")
    leaf = "models--" + MODEL.replace("/", "--")
    try:
        return (hub / leaf).is_dir()
    except OSError:
        return False


def _torch_has_gpu_build() -> bool:
    """True when the INSTALLED torch was built for a GPU, read without importing torch.

    `torch/version.py` is a handful of lines that assign `cuda = '12.8'` (or, annotated,
    `cuda: Optional[str] = '12.8'`) for a CUDA wheel and `cuda = None` for a CPU-only one, with
    `hip` saying the same for ROCm. Reading it costs a file open; importing torch to ask
    `torch.cuda.is_available()` costs a second or more and would put that on the recall path of
    every machine, including the ones this check exists to keep the reranker OFF for.

    Both fields, not only `cuda`: on an AMD build `cuda` is None and `hip` names the ROCm
    version, and a check that read `cuda` alone would answer "no GPU" on a machine with a
    working one - wrong in exactly the sense the docstring claims to be right about.

    It answers "was this build made for a GPU", not "is a GPU plugged in". That is the weaker
    question, and it is the one that separates the case this guards against - `pip install
    torch` hands out CPU wheels on many platforms - from the rest. `_load` covers the remainder
    by saying out loud when it lands on the CPU anyway.
    """
    try:
        spec = importlib.util.find_spec("torch")
        if spec is None or not spec.origin:
            return False
        version_py = Path(spec.origin).with_name("version.py")
        for line in version_py.read_text(encoding="utf-8", errors="replace").splitlines():
            #: `cuda:` catches the annotated form; `cuda ` and `cuda=` the bare one. Anchored so
            #: a future `cuda_version = ...` is not read as the field.
            head = line.strip().split("=", 1)
            if len(head) == 2 and head[0].strip().rstrip(":").split(":")[0].strip() in (
                    "cuda", "hip"):
                if head[1].strip().strip("'\"") not in ("None", ""):
                    return True
        return False
    except Exception:                    # noqa: BLE001 - a broken install must not kill recall
        return False


def _requested_device(device: str | None = None) -> str:
    raw = os.environ.get("NEVERTWICE_XRERANK_DEVICE", "auto") if device is None else device
    norm = str(raw).strip().lower()
    if not norm:
        return "auto"
    if norm in ("auto", "cpu") or _CUDA_DEVICE_RE.match(norm):
        return norm
    raise ValueError(f"Unsupported cross-encoder device: {raw!r} (expected 'auto', 'cpu', or 'cuda[:N]')")


def _resolve_device(device: str | None = None, *, cuda_available: bool | None = None) -> str:
    """Resolve requested CE device ('auto', 'cpu', 'cuda', 'cuda:N').

    Explicit 'cuda'/'cuda:N' fails visibly when CUDA is unavailable rather than silently
    degrading to ~8.9 s CPU scoring.
    """
    req = _requested_device(device)
    if req == "cpu":
        return "cpu"
    if cuda_available is None:
        import torch
        cuda_available = bool(torch.cuda.is_available())
    if req == "auto":
        return "cuda" if cuda_available else "cpu"
    if not cuda_available:
        raise RuntimeError(
            f"CUDA device {req!r} requested for cross-encoder reranker, "
            "but torch.cuda.is_available() is False"
        )
    return req


def enabled() -> bool:
    """Resolve the switch: an explicit NEVERTWICE_XRERANK=1/0 always wins. Unset (or
    'auto') means ON when the deps are installed, the model is already downloaded AND torch was
    built for a GPU - so one `NEVERTWICE_XRERANK=1` run fetches it, and from then on it stays on
    by itself, while a machine that merely has torch for other work is never surprised with a
    2 GB download. Any other value reads as auto. find_spec plus two file checks keep this to a
    few ms.

    The GPU condition is not a preference. Measured 2026-09-22 on this model at the shipped pool
    of 15 candidates: **36.7 ms on a GPU against 8 911 ms on the CPU**, a factor of 243, and the
    cost scales linearly with the pool (2.45-2.56 ms per passage on the GPU). Auto-enable used to
    ask only whether torch and transformers imported, on the premise that having them means the
    reranker pays for itself - and that premise is decided by a GPU the check never looked at.
    `pip install torch` hands out CPU-only wheels on many platforms, so a user who ran once with
    `NEVERTWICE_XRERANK=1` to try it got nine seconds a query, forever, silently. A threshold
    that does not look at the quantity its own premise rests on is the defect class this project
    keeps finding; this is one of them.

    Forcing it on with `NEVERTWICE_XRERANK=1` still works and is the documented way to use it on
    a CPU, or on a GPU box whose torch reports no CUDA."""
    v = os.environ.get("NEVERTWICE_XRERANK", "auto").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    try:
        return bool(importlib.util.find_spec("torch")
                    and importlib.util.find_spec("transformers")
                    and _torch_has_gpu_build()
                    and _model_cached())
    except Exception:                    # a broken package on sys.path must not kill recall
        return False


def available() -> bool:
    """True iff torch + transformers import - the opt-in deps. Never required by core."""
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
        return True
    except Exception:
        return False


def _score_with_bundle(bundle: dict, query: str, passages, batch_size: int = 16,
                       max_len: int | None = None) -> list[float]:
    tok, model, dev, torch = bundle["tok"], bundle["model"], bundle["dev"], bundle["torch"]
    eff_max_len = MAX_LEN if max_len is None else max_len
    out: list[float] = []
    with torch.no_grad():
        for i in range(0, len(passages), batch_size):
            chunk = passages[i:i + batch_size]
            inp = tok([[query, p] for p in chunk], padding=True, truncation=True,
                      max_length=eff_max_len, return_tensors="pt").to(dev)
            out.extend(model(**inp).logits.view(-1).float().tolist())
    return out


def _release_bundle(bundle: dict | None, executor: concurrent.futures.ThreadPoolExecutor | None,
                    *, wait_executor: bool) -> None:
    if executor is not None:
        try:
            executor.shutdown(wait=wait_executor, cancel_futures=True)
        except Exception:                # noqa: BLE001
            pass
    if wait_executor and isinstance(bundle, dict):
        dev = str(bundle.get("dev") or "")
        torch_mod = bundle.get("torch")
        if dev.startswith("cuda") and torch_mod is not None:
            try:
                cuda = getattr(torch_mod, "cuda", None)
                if cuda is not None and hasattr(cuda, "empty_cache"):
                    cuda.empty_cache()
            except Exception:            # noqa: BLE001
                pass


def _load(model_name: str | None = None, device: str | None = None, max_len: int | None = None):
    target_model = MODEL if model_name is None else model_name
    target_max_len = MAX_LEN if max_len is None else max_len
    req_dev = _requested_device(device)
    cfg = (target_model, target_max_len, req_dev)
    with _state_lock:
        if "model" in _state and _state.get("_config") == cfg:
            return _state
        if "model" in _state:
            for key in ("tok", "model", "dev", "torch", "_config"):
                _state.pop(key, None)
    bundle = _load_standalone(target_model, req_dev, target_max_len)
    with _state_lock:
        _state.update(bundle)
        return _state


_ORIGINAL_LOAD = _load


def _load_standalone(model_name: str | None = None, device: str | None = None,
                     max_len: int | None = None) -> dict:
    """Load tokenizer + cross-encoder into a standalone bundle dict (no global mutation)."""
    target_model = MODEL if model_name is None else model_name
    target_max_len = MAX_LEN if max_len is None else max_len
    req_dev = _requested_device(device)
    cfg = (target_model, target_max_len, req_dev)
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    dev = _resolve_device(req_dev, cuda_available=bool(torch.cuda.is_available()))
    tok = AutoTokenizer.from_pretrained(target_model)
    use_cuda = dev.startswith("cuda")
    dtype = torch.float16 if use_cuda else torch.float32
    try:                                     # transformers >=5 renamed torch_dtype → dtype
        model = AutoModelForSequenceClassification.from_pretrained(target_model, dtype=dtype)
    except TypeError:
        model = AutoModelForSequenceClassification.from_pretrained(target_model, torch_dtype=dtype)
    model = model.to(dev).eval()
    bundle = {"tok": tok, "model": model, "dev": dev, "torch": torch, "_config": cfg}
    if not use_cuda:
        # `enabled()` keeps auto off for a CPU-only torch build, but a CUDA build on a box with
        # no visible GPU reaches here, and so does an explicit NEVERTWICE_XRERANK=1. Measured
        # 2026-09-22 at the shipped pool of 15: 8 911 ms against 36.7 ms on a GPU. Nine seconds
        # a query is a decision someone should be making on purpose, so it is said out loud
        # rather than absorbed.
        sys.stderr.write(
            "[nevertwice] cross-encoder reranking is running on the CPU: measured ~8.9 s per "
            "query at the default pool against ~37 ms on a GPU. Set NEVERTWICE_XRERANK=0 to "
            "turn it off.\n")
    return bundle


class ResidentReranker:
    """Single-flight, lazily-started resident cross-encoder worker.

    - Zero background threads or heavy imports at construction time.
    - Loads model once on the first non-empty request and reuses it across calls.
    - Serializes concurrent calls with a ``threading.Lock`` and runs inference on a
      persistent single worker thread (keeps CUDA context affinity, avoids cold reloads).
    - Enforces bounded request timeout; on timeout detaches the tainted executor so the
      next request recovers cleanly instead of deadlocking behind a hung call.
    - Supports optional idle auto-unload and idempotent explicit ``close()`` + restart.
    """

    def __init__(
        self,
        *,
        model: str | None = None,
        device: str | None = None,
        max_len: int | None = None,
        request_timeout_s: float | None = None,
        idle_timeout_s: float | None = None,
        loader=None,
        scorer=None,
        on_load=None,
        on_unload=None,
    ):
        self._model = model
        self._device = device
        self._max_len = max_len
        self._request_timeout_s = request_timeout_s
        self._idle_timeout_s = idle_timeout_s
        self._loader = loader
        self._scorer = scorer
        self._on_load = on_load
        self._on_unload = on_unload

        self._lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._bundle: dict | None = None
        self._config: tuple | None = None
        self._executor: concurrent.futures.ThreadPoolExecutor | None = None
        self._timer: threading.Timer | None = None
        self._last_used = 0.0
        self._generation = 0
        self._stats = {
            "loads": 0,
            "calls": 0,
            "timeouts": 0,
            "errors": 0,
            "closes": 0,
            "idle_closes": 0,
        }

    def _inc_stat(self, key: str) -> None:
        with self._stats_lock:
            self._stats[key] = int(self._stats.get(key, 0)) + 1

    def _effective_config(self) -> tuple[str, int, str]:
        target_model = MODEL if self._model is None else self._model
        target_max_len = MAX_LEN if self._max_len is None else self._max_len
        req_dev = _requested_device(self._device)
        return (target_model, target_max_len, req_dev)

    def _effective_request_timeout(self, override: float | None) -> float:
        if override is not None:
            timeout = float(override)
        elif self._request_timeout_s is not None:
            timeout = float(self._request_timeout_s)
        else:
            timeout = DEFAULT_REQUEST_TIMEOUT_S
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"request timeout must be positive, got {timeout!r}")
        return timeout

    def _effective_idle_timeout(self) -> float:
        val = DEFAULT_IDLE_TIMEOUT_S if self._idle_timeout_s is None else float(self._idle_timeout_s)
        return max(0.0, val) if math.isfinite(val) else 0.0

    def is_loaded(self) -> bool:
        return self._bundle is not None

    def stats(self) -> dict:
        with self._stats_lock:
            snap = dict(self._stats)
        bundle = self._bundle
        cfg = self._config
        gen = self._generation
        snap.update({
            "loaded": bundle is not None,
            "device": bundle.get("dev") if isinstance(bundle, dict) else None,
            "model": cfg[0] if cfg else (MODEL if self._model is None else self._model),
            "generation": gen,
        })
        return snap

    def _cancel_timer_locked(self) -> None:
        if self._timer is not None:
            try:
                self._timer.cancel()
            except Exception:                # noqa: BLE001
                pass
            self._timer = None

    def _schedule_idle_timer_locked(self) -> None:
        self._cancel_timer_locked()
        idle_s = self._effective_idle_timeout()
        if idle_s <= 0 or self._bundle is None:
            return
        gen = self._generation
        timer = threading.Timer(idle_s, self._idle_close, args=(gen,))
        timer.daemon = True
        self._timer = timer
        timer.start()

    def _idle_close(self, expected_gen: int) -> None:
        if not self._lock.acquire(blocking=False):
            return
        bundle = executor = None
        try:
            idle_s = self._effective_idle_timeout()
            if (self._bundle is None
                    or self._generation != expected_gen
                    or idle_s <= 0
                    or (time.monotonic() - self._last_used) < idle_s):
                return
            self._cancel_timer_locked()
            bundle, executor = self._bundle, self._executor
            self._bundle = None
            self._config = None
            self._executor = None
            self._generation += 1
            self._inc_stat("idle_closes")
            if self._on_unload is not None:
                self._on_unload()
        finally:
            self._lock.release()
        _release_bundle(bundle, executor, wait_executor=True)

    def close(self) -> None:
        """Unload model, cancel idle timer, and shut down the worker thread (idempotent)."""
        bundle = executor = None
        with self._lock:
            self._cancel_timer_locked()
            had_state = self._bundle is not None or self._executor is not None
            bundle, executor = self._bundle, self._executor
            self._bundle = None
            self._config = None
            self._executor = None
            if had_state:
                self._generation += 1
                self._inc_stat("closes")
            if self._on_unload is not None:
                self._on_unload()
        if had_state:
            _release_bundle(bundle, executor, wait_executor=True)

    def score(self, query: str, passages, batch_size: int = 16,
              *, timeout_s: float | None = None) -> list[float]:
        """Score `passages` against `query` using the resident worker."""
        if not passages:
            return []
        if batch_size <= 0:                  # range(0,n,0) raises; a negative step silently drops all
            raise ValueError("batch_size must be positive")
        timeout = self._effective_request_timeout(timeout_s)
        deadline = time.monotonic() + timeout
        if not self._lock.acquire(timeout=timeout):
            # Dedicated stats lock: never block on self._lock after acquiring it timed out.
            self._inc_stat("timeouts")
            raise TimeoutError(f"cross-encoder worker busy (timed out after {timeout:.3f}s)")

        stale_bundle = stale_executor = None
        tainted_executor = None
        try:
            self._cancel_timer_locked()
            cfg = self._effective_config()
            if self._bundle is not None and self._config != cfg:
                stale_bundle, stale_executor = self._bundle, self._executor
                self._bundle = None
                self._config = None
                self._executor = None
                self._generation += 1
                if self._on_unload is not None:
                    self._on_unload()

            if self._executor is None:
                self._executor = concurrent.futures.ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="nevertwice-ce"
                )
            executor = self._executor
            loader = self._loader or _load_standalone
            scorer = self._scorer or _score_with_bundle
            need_load = self._bundle is None
            existing_bundle = self._bundle
            passages_list = list(passages)

            def _task():
                loaded_now = False
                bundle = existing_bundle
                if bundle is None:
                    bundle = loader(cfg[0], cfg[2], cfg[1])
                    loaded_now = True
                scores = scorer(bundle, query, passages_list, batch_size, cfg[1])
                return bundle, loaded_now, scores

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._inc_stat("timeouts")
                raise TimeoutError(f"cross-encoder request timed out after {timeout:.3f}s")

            fut = executor.submit(_task)
            try:
                bundle, loaded_now, scores = fut.result(timeout=remaining)
            except concurrent.futures.TimeoutError as exc:
                self._inc_stat("timeouts")
                tainted_executor = self._executor
                self._bundle = None
                self._config = None
                self._executor = None
                self._generation += 1
                if self._on_unload is not None:
                    self._on_unload()
                raise TimeoutError(f"cross-encoder request timed out after {timeout:.3f}s") from exc
            except Exception:
                self._inc_stat("errors")
                if need_load:
                    self._bundle = None
                    self._config = None
                    if self._on_unload is not None:
                        self._on_unload()
                raise

            if loaded_now:
                self._bundle = bundle
                self._config = cfg
                self._generation += 1
                self._inc_stat("loads")
                if self._on_load is not None:
                    self._on_load(bundle)
            self._inc_stat("calls")
            self._last_used = time.monotonic()
            self._schedule_idle_timer_locked()
            return list(scores)
        finally:
            self._lock.release()
            if stale_bundle is not None or stale_executor is not None:
                _release_bundle(stale_bundle, stale_executor, wait_executor=True)
            if tainted_executor is not None:
                _release_bundle(None, tainted_executor, wait_executor=False)


def _default_loader(model_name: str, device: str, max_len: int):
    # Use standalone load in production so a timed-out detached load cannot resurrect global _state;
    # honor patched ce._load when tests replace it.
    if _load is _ORIGINAL_LOAD:
        return _load_standalone(model_name, device, max_len)
    return _load(model_name, device, max_len)


_default_worker = ResidentReranker(
    loader=_default_loader,
    scorer=_score_with_bundle,
    on_load=_commit_state_bundle,
    on_unload=_clear_state_bundle,
)


def _atexit_close() -> None:
    if _default_worker.is_loaded() or _default_worker._executor is not None:
        _default_worker.close()


atexit.register(_atexit_close)


def close() -> None:
    """Shut down the default resident cross-encoder worker and release its model."""
    _default_worker.close()


def worker_stats() -> dict:
    """Return a snapshot of the default resident cross-encoder worker statistics."""
    st = _default_worker.stats()
    st["fallback_count"] = fallback_count()
    st["last_error"] = last_error()
    return st


def rerank_scores(query: str, passages, batch_size: int = 16,
                  *, timeout_s: float | None = None):
    """Relevance logit per passage for `query` (higher = more relevant). Empty → []."""
    if not passages:
        return []
    if batch_size <= 0:                  # range(0,n,0) raises; a negative step silently drops all
        raise ValueError("batch_size must be positive")
    return _default_worker.score(query, passages, batch_size=batch_size, timeout_s=timeout_s)


def _note_text(r: dict) -> str:
    """Cross-encoder input for a recall result: its title + description + prevention.
    (No TYPE prefix - relevance scoring wants the content, not the label.)"""
    parts = [r.get("title") or "", r.get("description") or "", r.get("prevention") or ""]
    return " ".join(p for p in parts if p).strip()


def reorder(query: str, results: list[dict], k: int,
            *, timeout_s: float | None = None) -> list[dict]:
    """Re-rank recall result dicts by the cross-encoder and return the top-k, each
    annotated with `xrerank_score`. Degrades safely: if deps are missing, the model
    fails, times out, returns non-finite values, or scores don't line up, the input
    order is preserved (truncated to k), ``last_fallback()`` is True, ``last_error()``
    records the cause, ``fallback_count()`` increments, and a diagnostic is emitted."""
    _fallback_tls.last_fallback = False
    _fallback_tls.last_error = None
    if not results or len(results) <= 1:
        return results[:k]
    passages = [_note_text(r) for r in results]
    try:
        # Keep the 2-arg call shape when timeout_s is unset so existing 2-arg test mocks work.
        scores = (rerank_scores(query, passages) if timeout_s is None
                  else rerank_scores(query, passages, timeout_s=timeout_s))
    except Exception as exc:             # noqa: BLE001 - recall degrades visibly, never crashes
        _record_fallback(exc)
        return results[:k]
    if not scores or len(scores) != len(results):
        _record_fallback(
            f"ValueError: score count mismatch (expected {len(results)}, got {len(scores) if scores else 0})"
        )
        return results[:k]
    try:
        fscores = [float(s) for s in scores]
        if not all(math.isfinite(s) for s in fscores):
            raise ValueError("non-finite cross-encoder score")
    except Exception as exc:             # noqa: BLE001
        _record_fallback(exc)
        return results[:k]
    # return fresh dicts (don't mutate the caller's results in place - audit 2026-06-18)
    # Deterministic stem tie-break prevents CUDA fp16 / CPU jitter from flipping near-ties (V2 D1).
    order = sorted(
        range(len(results)),
        key=lambda i: (-round(fscores[i], 6), str(results[i].get("stem") or "")),
    )[:k]
    return [{**results[i], "xrerank_score": round(fscores[i], 3)} for i in order]
