"""Settings for Darwin Studio, loaded from the environment (+ optional repo-root .env).

Keys are optional: with none set, everything runs offline (MockLLM, placeholder renders,
memory gene bank). Key VALUES are never exposed through `Settings` — only presence flags.
Use `secret(name)` inside adapters that genuinely need the value.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent

_dotenv_loaded = False


def _load_dotenv() -> None:
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    _dotenv_loaded = True
    env_path = REPO_ROOT / ".env"
    if env_path.exists():
        try:
            from dotenv import load_dotenv

            load_dotenv(env_path, override=False)
        except Exception:  # pragma: no cover - dotenv missing/broken: env vars still work
            pass


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name, default)
    if v is None:
        return default
    # tolerate "value   # comment" if a loader left inline comments in place
    if " #" in v:
        v = v.split(" #", 1)[0]
    return v.strip()


def secret(name: str) -> Optional[str]:
    """Return a secret value (or None). Never log the result."""
    _load_dotenv()
    v = _env(name)
    return v or None


def llm_api_key() -> Optional[str]:
    return secret("LLM_API_KEY") or secret("ANTHROPIC_API_KEY")


@dataclass
class Settings:
    repo_root: Path
    runs_dir: Path
    turing_dir: Path
    llm_model_fast: str
    llm_model_smart: str
    llm_max_concurrency: int
    llm_key_present: bool
    llm_mode: str                 # auto | mock (LLM_MODE=mock forces the offline MockLLM even with a key)
    genebank_mode: str            # auto | turingdb | memory
    mirofish_url: Optional[str]
    mirofish_timeout_s: float
    fal_key_present: bool
    fal_budget_usd: float
    firecrawl_key_present: bool
    demo_pacing: float            # seconds slept after visual events (0 = as fast as possible)
    llm_model_judge: str = "claude-opus-5-5"  # Jev, the independent judge agent (never breeds)
    llm_budget_usd: float = 10.0  # per-run LLM spend cap (0 = no cap); the run stops when it is crossed
    eleven_key_present: bool = False  # ELEVEN_KEY (alias ELEVENLABS_API_KEY): ElevenLabs voice-over
    extra: dict = field(default_factory=dict)

    @property
    def mock_mode(self) -> bool:
        return self.llm_mode == "mock" or not self.llm_key_present

    def public_dict(self) -> dict:
        """Safe for /api/health and logs: presence flags only, never values."""
        return {
            "llm": "mock" if self.mock_mode else "anthropic",
            "llm_model_fast": self.llm_model_fast,
            "llm_model_smart": self.llm_model_smart,
            "llm_model_judge": self.llm_model_judge,
            "fal": self.fal_key_present,
            "mirofish": bool(self.mirofish_url),
            "firecrawl": self.firecrawl_key_present,
            "elevenlabs": self.eleven_key_present,
            "genebank_mode": self.genebank_mode,
            "demo_pacing": self.demo_pacing,
            "runs_dir": str(self.runs_dir),
        }


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)) or default)
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)) or default)
    except ValueError:
        return default


def load_settings() -> Settings:
    _load_dotenv()
    key_present = llm_api_key() is not None
    llm_mode = (_env("LLM_MODE") or "auto").lower()
    mock = llm_mode == "mock" or not key_present
    pacing_raw = _env("DEMO_PACING")
    if pacing_raw:
        try:
            pacing = float(pacing_raw)
        except ValueError:
            pacing = 0.0
    else:
        pacing = 0.08 if mock else 0.0
    runs_dir = Path(_env("RUNS_DIR") or (REPO_ROOT / "runs"))
    return Settings(
        repo_root=REPO_ROOT,
        runs_dir=runs_dir,
        turing_dir=Path(_env("TURINGDB_DIR") or (REPO_ROOT / ".turingdb")),
        llm_model_fast=_env("LLM_MODEL_FAST") or "claude-haiku-5-5",
        llm_model_smart=_env("LLM_MODEL_SMART") or "claude-sonnet-5-5",
        llm_model_judge=_env("LLM_MODEL_JUDGE") or "claude-opus-5-5",
        llm_max_concurrency=max(1, _int("LLM_MAX_CONCURRENCY", 16)),
        llm_key_present=key_present,
        llm_mode=llm_mode,
        genebank_mode=(_env("GENEBANK") or "auto").lower(),
        mirofish_url=_env("MIROFISH_URL") or None,
        mirofish_timeout_s=_float("MIROFISH_TIMEOUT_S", 240.0),
        fal_key_present=bool(secret("FAL_KEY") or (secret("FAL_KEY_ID") and secret("FAL_KEY_SECRET"))),
        fal_budget_usd=_float("FAL_BUDGET_USD", 50.0),
        firecrawl_key_present=bool(secret("FIRECRAWL_API_KEY")),
        eleven_key_present=bool(secret("ELEVEN_KEY") or secret("ELEVENLABS_API_KEY")),
        llm_budget_usd=max(0.0, _float("LLM_BUDGET_USD", 10.0)),
        demo_pacing=max(0.0, pacing),
    )


_settings: Optional[Settings] = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def reload_settings() -> Settings:
    """Re-read the environment (tests use this after monkeypatching env vars)."""
    global _settings
    _settings = load_settings()
    return _settings
