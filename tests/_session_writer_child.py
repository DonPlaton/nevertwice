"""Isolated real capture process; only model responses are fixture boundaries."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

vault, ordinal, session, source_root = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
duplicate = len(sys.argv) > 5 and sys.argv[5] == "duplicate-source"
for name in list(os.environ):
    if name.startswith(("NEVERTWICE_", "CLAUDE_MEMORY_", "ANAMNESIS_")):
        del os.environ[name]
os.environ.update(NEVERTWICE_HOME=str(vault), NEVERTWICE_VAULT=str(vault),
                  NEVERTWICE_ENV_FILE=str(vault / "absent.env"), NEVERTWICE_DOTENV="explicit",
                  NEVERTWICE_PROJECTS_ROOT=str(vault / "transcripts"), NEVERTWICE_CLOUD="none",
                  NEVERTWICE_GIT_PUSH="0", NEVERTWICE_GIT_HOUSEKEEPING="0",
                  NEVERTWICE_EXTRACT_MODE="all", NEVERTWICE_XRERANK="0", PYTHONUTF8="1",
                  OLLAMA_URL="http://127.0.0.1:1/api/generate", OLLAMA_EMBED_URL="http://127.0.0.1:1/api/embeddings",
                  GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="user.name", GIT_CONFIG_VALUE_0="Memory Fixture",
                  GIT_CONFIG_KEY_1="user.email", GIT_CONFIG_VALUE_1="memory-fixture@example.invalid")
sys.path.insert(0, str(source_root))
from nevertwice import api, memory_hook as m  # noqa: E402

marker = "fixture-shared-cypress" if duplicate else f"fixture-ember-{ordinal}-cypress"
extraction = {"project_relevant": True, "session_summary": f"Fixture session {ordinal}",
              "patterns": [{"title": f"Writer fixture {ordinal}", "description": f"Evidence {marker}."}],
              "mistakes": [], "decisions": []}
print("READY", flush=True)
assert sys.stdin.readline().strip() == "GO"
with patch.object(m, "llm_available", return_value=True), \
        patch.object(m, "generate_json", return_value=extraction) as generate, \
        patch.object(m, "embed_text", return_value=None), \
        patch.object(m, "embedder_available", return_value=False):
    result = api.capture_session(f"user: My marker is {marker}.", project="audit",
                                 agent=f"writer{ordinal}", session_id=session,
                                 cwd=str(vault / "project"), date="2026-10-01")
result["fixture_extract_calls"] = generate.call_count
print(json.dumps(result), flush=True)
