"""Pure projection of Claude JSONL user events into bounded fragment records.

The adapter is stateless: it validates one envelope, redacts source text and
tool identifiers, applies per-block admission caps, then splits admitted text
contiguously. Persistence, ranking and identity binding belong to the caller.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import os
import re

__all__ = ["project_event_fragments"]

_FILE_TOOLS = {"Read", "Edit", "Write", "MultiEdit"}
_FILE_IN_PROMPT = re.compile(
    r'`([^`\r\n]+)`|"([^"\r\n]+)"|'
    r'(?<![\w./\\-])((?:[A-Za-z]:)?[\w./\\-]+\.[A-Za-z][A-Za-z0-9]{0,11})(?![\w/\\-])'
)


def workspace_file_ref(value: str, cwd, root) -> str | None:
    """Normalize a project-relative file reference without accessing that file."""
    if not value or len(value) > 512 or not value.isprintable() or "://" in value:
        return None
    if not isinstance(cwd, (str, os.PathLike)):
        return None
    value = value.strip()
    drive, _ = os.path.splitdrive(value)
    if not value or (drive and not os.path.isabs(value)):
        return None
    try:
        relative = os.path.relpath(os.path.join(cwd, value), root)
    except ValueError:
        return None
    if relative in (".", "..") or relative.startswith(".." + os.sep):
        return None
    return os.path.normcase(relative).replace(os.sep, "/")


def tool_file_targets(event: dict, *, cwd, root, redact) -> list:
    """Read named file targets only from structured assistant tool calls."""
    message = event.get("message")
    if (event.get("type") != "assistant" or not isinstance(message, dict)
            or ("role" in message and message["role"] != "assistant")):
        return []
    content = message.get("content")
    if not isinstance(content, list):
        return []
    targets = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        call_id = block.get("id")
        if not isinstance(call_id, str) or not call_id:
            continue
        data = block.get("input")
        value = data.get("file_path") if isinstance(data, dict) else None
        file_ref = None
        name = block.get("name")
        if (isinstance(name, str) and name in _FILE_TOOLS and isinstance(value, str)
                and redact(value) == value):
            file_ref = workspace_file_ref(value, cwd, root)
        targets.append((call_id, file_ref))
    return targets


def explicit_file_refs(prompt: str, cwd, root) -> set:
    """Recognize file-shaped prompt references without guessing a file from prose."""
    refs = set()
    for match in _FILE_IN_PROMPT.finditer(prompt):
        value = next(part for part in match.groups() if part is not None).strip()
        if os.path.splitext(value)[1]:
            refs.add(workspace_file_ref(value, cwd, root))
    return refs


def _is_valid_timestamp(value: object) -> bool:
    """Return True only for an ISO timestamp carrying an explicit UTC offset."""
    if not isinstance(value, str) or len(value) > 48 or not value.isprintable():
        return False
    raw = value.strip()
    if not raw:
        return False
    candidate = raw[:-1] + "+00:00" if raw[-1:] in ("Z", "z") else raw
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return False
    return parsed.tzinfo is not None and parsed.utcoffset() is not None


def _split_fragments(text: str, limit: int) -> list[str]:
    """Split text into contiguous, nonempty fragments of at most ``limit`` chars."""
    fragments: list[str] = []
    start = 0
    total = len(text)
    min_fill = max(1, limit // 2)
    while start < total:
        end = min(start + limit, total)
        if end < total:
            window = text[start:end]
            cut = window.rfind("\n")
            if cut <= 0:
                cut = max(window.rfind(" "), window.rfind("\t"), window.rfind("\r"))
            if cut > 0 and cut + 1 >= min_fill:
                end = start + cut + 1
        fragments.append(text[start:end])
        start = end
    return fragments


def project_event_fragments(
    event: object,
    *,
    redact: Callable[[str], str],
    max_source_chars: int,
    max_fragment_chars: int,
) -> list[dict]:
    """Project one Claude user event into ordered, bounded fragment records.

    Only a ``user`` envelope with a valid offset-bearing timestamp is accepted;
    a conflicting ``message.role`` abstains. String content is user text and
    ``text`` blocks are user text, while ``tool_result`` blocks are tool output
    restricted to string content. Other shapes, nested results and empty text
    are ignored. ``redact`` runs on the full source text and tool ID before any
    cap. Each block admits at most ``max_source_chars`` and is split into
    fragments of at most ``max_fragment_chars``. Records expose only role,
    timestamp, block/part indexes, exact text, tool ID and an exact bool status.
    """
    if not isinstance(event, Mapping):
        return []
    if max_source_chars <= 0 or max_fragment_chars <= 0:
        return []
    if event.get("type") != "user":
        return []
    if any(event.get(flag) for flag in ("isMeta", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return []
    timestamp = event.get("timestamp")
    if not _is_valid_timestamp(timestamp):
        return []
    message = event.get("message")
    if not isinstance(message, Mapping):
        return []
    if "role" in message and message["role"] != "user":
        return []
    content = message.get("content")

    sources: list[tuple[int, str, str, str | None, bool | None]] = []
    if isinstance(content, str):
        sources.append((0, "user", content, None, None))
    elif isinstance(content, list):
        for block_index, block in enumerate(content):
            if not isinstance(block, Mapping):
                continue
            kind = block.get("type")
            if kind == "text":
                text = block.get("text")
                if isinstance(text, str):
                    sources.append((block_index, "user", text, None, None))
            elif kind == "tool_result":
                text = block.get("content")
                if not isinstance(text, str):
                    continue
                raw_id = block.get("tool_use_id")
                tool_id = redact(raw_id)[:80] if isinstance(raw_id, str) and raw_id else None
                raw_error = block.get("is_error")
                is_error = raw_error if type(raw_error) is bool else None
                sources.append((block_index, "tool", text, tool_id, is_error))
    else:
        return []

    records: list[dict] = []
    for block_index, record_role, text, tool_id, is_error in sources:
        admitted = redact(text)[:max_source_chars]
        if not admitted.strip():
            continue
        for part_index, fragment in enumerate(
            _split_fragments(admitted, max_fragment_chars)
        ):
            records.append(
                {
                    "role": record_role,
                    "timestamp": timestamp,
                    "block_index": block_index,
                    "part_index": part_index,
                    "text": fragment,
                    "tool_use_id": tool_id,
                    "is_error": is_error,
                }
            )
    return records
