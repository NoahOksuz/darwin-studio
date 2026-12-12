"""Session-wide test isolation: never touch the repo's runs/ or .turingdb, never spend money.

Individual test modules still set their own RUNS_DIR etc.; this only provides safe defaults so that
any code path that lazily opens the gene bank (e.g. MiroFish seed material) uses a throwaway
TuringDB dir instead of the repo's demo data.
"""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_TMP = tempfile.mkdtemp(prefix="darwin_test_session_")
atexit.register(shutil.rmtree, _TMP, True)

os.environ["TURINGDB_DIR"] = os.path.join(_TMP, "turingdb")
os.environ.setdefault("RUNS_DIR", os.path.join(_TMP, "runs"))
os.environ["LLM_MODE"] = "mock"
for _k in ("FAL_KEY", "FAL_KEY_ID", "FAL_KEY_SECRET", "FIRECRAWL_API_KEY", "MIROFISH_URL", "ELEVEN_KEY",
           "ELEVENLABS_API_KEY"):
    os.environ[_k] = ""

try:
    from backend.config import reload_settings

    reload_settings()
except Exception:  # pragma: no cover
    pass
