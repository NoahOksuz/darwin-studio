# ElevenLabs — verified notes (2026-12-12)

Sources: elevenlabs.io/docs/llms.txt (append `.md` to any page), pages
`api-reference/voices/voice-library/get-shared.md`, `.../voice-library/share.md`, `api-reference/voices/search.md`,
`api-reference/text-to-speech/convert`, `api-reference/user/subscription/get.md`, `overview/models.md`,
elevenlabs.io/pricing/api; fal.ai/models/fal-ai/elevenlabs/tts/multilingual-v2/llms.txt.

## Auth
Header `xi-api-key: <key>`. Key in `.env` as `ELEVEN_KEY` (alias `ELEVENLABS_API_KEY`), read with `backend.config.secret()`.
Never logged. `/api/health` exposes only `elevenlabs: bool`.

## Endpoints used
- `GET /v1/shared-voices`: the voice library. Query: `page_size` (≤100, default 30), `category` (professional|famous|high_quality),
  `gender`, `age`, `accent`, `language`, `locale`, `search`, `use_cases[]`, `descriptives[]`, `featured`,
  `sort` (created_date|usage_character_count_1y|trending|cloned_by_count), `page`, `include_custom_rates`, ...
  Each voice has `public_owner_id, voice_id, name, accent, gender ("Female"…), age (young|middle_aged|old), descriptive,
  use_case, category, language, locale, description, preview_url, cloned_by_count, usage_character_count_1y, featured,
  rate, fiat_rate, verified_languages[], is_added_by_user`.
  Japanese voices are labelled `language=ja` with accents like `standard` or `kanto`.
- `GET /v2/voices`: the account's voices (premade + added). `labels` dict (gender, age, accent, descriptive, use_case, language),
  `page_size` ≤100, `voice_type`, `search`, plus gender/age/accent/language filters.
- `POST /v1/voices/add/{public_user_id}/{voice_id}` body `{new_name, bookmarked}` → `{voice_id}`. Uses a voice slot.
- `GET /v1/user/subscription` → `voice_slots_used`, `voice_limit`, `character_count`, `character_limit`, `tier`.
- `POST /v1/text-to-speech/{voice_id}?output_format=mp3_44100_128` body `{text, model_id, voice_settings{stability,
  similarity_boost, style, use_speaker_boost, speed}, language_code?}` → audio bytes. `model_id` defaults to
  `eleven_multilingual_v2`. `language_code` is **not supported for multilingual_v2** (we omit it for that model).
- Errors: 422 `{detail:[...]}`. We retry on 429 and 5xx, and on transport errors (3 attempts, backoff, honouring Retry-After ≤5 s).

## Library voices without adding (empirical, this account)
The docs don't say whether a library voice must be added first. In the real test, TTS with a library `voice_id` worked
**without** adding the voice, so no slot was used. The renderer therefore tries TTS directly first. Only if ElevenLabs
refuses the voice (a 4xx mentioning "voice") does it add the voice (one per render, and only when
`voice_slots_used < voice_limit`); otherwise it reuses the best already-added candidate.

## Models (overview/models.md)
`eleven_v4` is the newest (docs say it is available via Text to Dialogue), then `eleven_v3`, `eleven_multilingual_v2`,
and `eleven_flash_v2_5`. The model-selection guide says "Content creation / quality: eleven_v4 or eleven_multilingual_v2".
**We use `eleven_multilingual_v2`**: it is the TTS default, supports ja, and honours all voice_settings. Override with
`ELEVEN_TTS_MODEL`.

## Cost assumption
API list price (elevenlabs.io/pricing/api): **$0.08 per 1k characters** for v4 / v3 / multilingual v2, and $0.04 per 1k for
flash / turbo / v3-conversational. `cost_usd = chars/1000 × price × max(1, voice.rate)`. On a subscription plan the call
actually consumes plan credits, so this is a USD-equivalent estimate. Example: 97 chars → $0.0078.

## Voice settings mapping (match.voice_settings_for)
Each delivery has a base (stability, style), e.g. calm 0.72/0.05, posh 0.65/0.20, energetic 0.32/0.45. Each energy
point above 3 lowers stability by 0.05 and raises style by 0.05. Speed: slow 0.92, medium 1.0, fast 1.08
(clamped to 0.7–1.2). similarity_boost is 0.75 and use_speaker_boost is on.

## fal fallback
`fal-ai/elevenlabs/tts/multilingual-v2` costs $0.10 per 1k chars. Inputs: `text`, `voice` (a preset name such as Aria,
Roger, Sarah, Laura, Charlie, George, Callum, River, Liam, Charlotte, Alice, Matilda, Will, Jessica, Eric, Chris, Brian,
Daniel, Lily, Bill), `stability`, `similarity_boost`, `style`, and `speed` (0.7–1.2). The output is `{audio: {url}}`.
The spec is mapped onto the presets with the hand table `match.FAL_PRESETS`.
