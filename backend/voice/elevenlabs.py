"""ElevenLabs REST adapter (httpx async). Verified against the official docs 2026-12-12 — see
docs/research/elevenlabs.md.

  GET  /v1/shared-voices                         voice library search (gender/age/accent/language/... filters)
  GET  /v2/voices                                the account's own + added voices (labels dict)
  POST /v1/voices/add/{public_user_id}/{voice_id} add a library voice to the account (uses a voice slot)
  GET  /v1/user/subscription                     voice_slots_used / voice_limit
  POST /v1/text-to-speech/{voice_id}?output_format=mp3_44100_128   -> audio bytes

Auth header `xi-api-key`. The key comes from ELEVEN_KEY (alias ELEVENLABS_API_KEY) and is NEVER logged,
printed or put in a repr / exception message.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Optional

import httpx

from backend.config import secret

log = logging.getLogger("darwin.voice.elevenlabs")

BASE_URL = "https://api.elevenlabs.io"
DEFAULT_MODEL = "eleven_multilingual_v2"   # docs: "Quality / content creation: eleven_v4 or eleven_multilingual_v2"; ja ok
OUTPUT_FORMAT = "mp3_44100_128"
# USD per 1k characters, ElevenLabs API list price (elevenlabs.io/pricing/api, 2026-12-12)
PRICE_PER_1K_CHARS = {
    "eleven_v4": 0.08, "eleven_v3": 0.08, "eleven_multilingual_v2": 0.08,
    "eleven_v3_conversational": 0.04, "eleven_v4_turbo": 0.04,
    "eleven_flash_v2_5": 0.04, "eleven_flash_v2": 0.04, "eleven_turbo_v2_5": 0.04, "eleven_turbo_v2": 0.04,
}
# models that reject `language_code` (docs: "Not supported for multilingual_v2 models")
NO_LANGUAGE_CODE = {"eleven_multilingual_v2", "eleven_multilingual_v1"}


def eleven_key() -> Optional[str]:
    """The API key (or None). Never log the result."""
    return secret("ELEVEN_KEY") or secret("ELEVENLABS_API_KEY")


def eleven_available() -> bool:
    return eleven_key() is not None


def tts_model() -> str:
    return secret("ELEVEN_TTS_MODEL") or DEFAULT_MODEL


def estimate_cost_usd(chars: int, model_id: str, rate: float = 1.0) -> float:
    per_1k = PRICE_PER_1K_CHARS.get(model_id, 0.08)
    return round(max(0, chars) / 1000.0 * per_1k * max(1.0, rate or 1.0), 5)


class ElevenLabsError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"ElevenLabs HTTP {status}: {message[:300]}")
        self.status = status


class ElevenLabsClient:
    """Thin async client. `transport` is injectable for tests (httpx.MockTransport)."""

    def __init__(self, api_key: Optional[str] = None, *, timeout_s: float = 30.0, attempts: int = 3,
                 transport: Optional[httpx.AsyncBaseTransport] = None, base_url: str = BASE_URL,
                 sleep: Callable[[float], Any] = asyncio.sleep) -> None:
        key = api_key or eleven_key()
        if not key:
            raise ElevenLabsError(0, "no ElevenLabs key (ELEVEN_KEY / ELEVENLABS_API_KEY)")
        self.__key = key
        self._timeout = httpx.Timeout(timeout_s, connect=10.0)
        self._attempts = max(1, attempts)
        self._transport = transport
        self._base = base_url
        self._sleep = sleep

    def __repr__(self) -> str:  # never show the key
        return f"ElevenLabsClient(base_url={self._base!r}, key=***)"

    __str__ = __repr__

    async def _request(self, method: str, path: str, *, params: Optional[dict] = None,
                       json: Optional[dict] = None, timeout: Optional[httpx.Timeout] = None) -> httpx.Response:
        headers = {"xi-api-key": self.__key, "accept": "*/*"}
        last: Optional[BaseException] = None
        async with httpx.AsyncClient(base_url=self._base, timeout=timeout or self._timeout,
                                     transport=self._transport) as c:
            for i in range(self._attempts):
                try:
                    r = await c.request(method, path, params=params, json=json, headers=headers)
                except (httpx.TransportError, httpx.TimeoutException) as e:
                    last = ElevenLabsError(0, f"{type(e).__name__} on {method} {path}")
                    log.warning("elevenlabs %s %s: %s (attempt %d/%d)", method, path, type(e).__name__,
                                i + 1, self._attempts)
                else:
                    if r.status_code < 400:
                        return r
                    msg = _err_text(r)
                    last = ElevenLabsError(r.status_code, msg)
                    if r.status_code != 429 and r.status_code < 500:
                        raise last
                    log.warning("elevenlabs %s %s -> %d (attempt %d/%d)", method, path, r.status_code,
                                i + 1, self._attempts)
                    ra = r.headers.get("retry-after")
                    if ra:
                        try:
                            await self._sleep(min(5.0, float(ra)))
                            continue
                        except ValueError:
                            pass
                if i + 1 < self._attempts:
                    await self._sleep(0.5 * (3 ** i))
        assert last is not None
        raise last

    # ------------------------------------------------------------------ endpoints
    async def shared_voices(self, **filters: Any) -> list[dict]:
        params = {k: v for k, v in filters.items() if v not in (None, "", [])}
        params.setdefault("page_size", 50)
        r = await self._request("GET", "/v1/shared-voices", params=params)
        return list((r.json() or {}).get("voices") or [])

    async def my_voices(self, page_size: int = 100) -> list[dict]:
        r = await self._request("GET", "/v2/voices", params={"page_size": page_size, "include_total_count": "false"})
        return list((r.json() or {}).get("voices") or [])

    async def subscription(self) -> dict:
        r = await self._request("GET", "/v1/user/subscription")
        return r.json() or {}

    async def add_shared_voice(self, public_owner_id: str, voice_id: str, new_name: str) -> str:
        r = await self._request("POST", f"/v1/voices/add/{public_owner_id}/{voice_id}",
                                json={"new_name": new_name[:80] or voice_id, "bookmarked": True})
        return str((r.json() or {}).get("voice_id") or voice_id)

    async def tts(self, voice_id: str, text: str, *, model_id: str, voice_settings: dict,
                  language_code: Optional[str] = None) -> bytes:
        body: dict[str, Any] = {"text": text, "model_id": model_id, "voice_settings": voice_settings}
        if language_code and model_id not in NO_LANGUAGE_CODE:
            body["language_code"] = language_code
        r = await self._request("POST", f"/v1/text-to-speech/{voice_id}", params={"output_format": OUTPUT_FORMAT},
                                json=body, timeout=httpx.Timeout(90.0, connect=10.0))
        if not r.content or "json" in (r.headers.get("content-type") or ""):
            raise ElevenLabsError(r.status_code, "TTS returned no audio")
        return r.content


def _err_text(r: httpx.Response) -> str:
    try:
        d = r.json()
        det = d.get("detail") if isinstance(d, dict) else d
        if isinstance(det, dict):
            return str(det.get("message") or det.get("status") or det)
        return str(det)
    except Exception:
        return (r.text or "")[:300]
