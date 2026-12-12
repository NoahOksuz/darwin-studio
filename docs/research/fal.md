# fal.ai: research note (Darwin Studio)

Researched 2026-12-12. Sources were the official fal docs and model `llms.txt` pages, the OpenAPI schemas, the public model-catalog API, and the `fal-client` 1.1.0 wheel from PyPI. I only read the wheel's source; I never ran it. No account was created and no paid call was made, so **no live request was executed**. Everything below comes from the docs or the source code. Anything that is not stated there is marked UNVERIFIED.

## URLs read

- https://docs.fal.ai/llms.txt (redirects to https://fal.ai/docs/llms.txt), the docs index
- https://fal.ai/llms.txt, the platform overview with representative endpoint IDs
- https://fal.ai/pricing.md
- https://fal.ai/docs/api-reference/client-libraries/python/index.md
- https://fal.ai/docs/api-reference/client-libraries/python/fal_client.md, the full Python API reference
- https://fal.ai/docs/documentation/model-apis/fal-cdn.md
- https://fal.ai/docs/documentation/model-apis/media-expiration.md
- https://fal.ai/docs/api-reference/platform-apis/for-storage.md
- https://fal.ai/docs/api-reference/inference-api/queue/submit.md
- Search results from https://fal.ai/docs/.well-known/search?q=... These contain FAQ "How long are generated files stored?" / "Is there a rate limit?", concurrency-limits#default-limits, and request-errors#concurrency-limit-errors.
- Model pages at `https://fal.ai/models/<id>/llms.txt` for: fal-ai/gemini-25-flash-image, fal-ai/gemini-25-flash-image/edit, fal-ai/nano-banana, fal-ai/flux/schnell, fal-ai/flux-1/schnell, fal-ai/z-image/turbo, fal-ai/flux-2/flash, fal-ai/qwen-image, minimax/h3-max-turbo/image-to-video, fal-ai/minimax/hailuo-02-fast/image-to-video, fal-ai/pixverse/v6/image-to-video, xai/grok-imagine-video/v1.5/image-to-video, fal-ai/wan/v2.2-5b/image-to-video
- OpenAPI schemas at `https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=<id>` for gemini-25-flash-image, its /edit endpoint, nano-banana, flux/schnell and h3-max-turbo
- Catalog status: `https://api.fal.ai/v1/models?endpoint_id=...` and `?q=...` (public, no auth). The `/v1/models/pricing` endpoint **requires an API key**, so I did not call it.

## Install and auth

```bash
pip install fal-client          # latest on PyPI: 1.1.0, requires Python >=3.10 (OK for 3.12)
```
Dependencies: httpx, httpx-sse, msgpack, websockets, aiofiles, asyncstdlib, certifi.

- Env var: **`FAL_KEY`**. As an alternative you can set **`FAL_KEY_ID` + `FAL_KEY_SECRET`**. This comes from `fal_client/auth.py`.
- HTTP header: `Authorization: Key $FAL_KEY`
- You can also pass a key explicitly: `fal_client.SyncClient(key=..., default_timeout=120.0)` / `fal_client.AsyncClient(key=...)`.
- Keep the key on the backend only. The React app should call our FastAPI, never fal directly.

## Python client API (fal_client 1.1.0)

The module-level helpers are bound methods of a default `SyncClient()` / `AsyncClient()`. This is verified in `__init__.py`:

| sync | async |
|---|---|
| `subscribe(application, arguments, *, path='', hint=None, with_logs=False, interval=0.1, on_enqueue=None, on_queue_update=None, priority=None, headers={}, start_timeout=None, client_timeout=None) -> dict` | `subscribe_async(...)` (same signature; callbacks may be async) |
| `submit(application, arguments, *, path='', hint=None, webhook_url=None, priority=None, headers={}, start_timeout=None) -> SyncRequestHandle` | `submit_async(...) -> AsyncRequestHandle` |
| `status(application, request_id, *, with_logs=False) -> Status` | `status_async` |
| `result(application, request_id) -> dict` | `result_async` |
| `cancel(application, request_id)` | `cancel_async` |
| `run(application, arguments, *, path='', timeout=None, start_timeout=None, hint=None, headers={})`. This is the synchronous `fal.run` endpoint with no queue, and fal does **not** retry these requests. | `run_async` |
| `upload(data: str\|bytes, content_type, file_name=None, *, repository=None, fallback_repository=None, lifecycle=None) -> str (URL)` | `upload_async` |
| `upload_file(path, *, repository=None, fallback_repository=None, lifecycle=None) -> str` | `upload_file_async` |
| `upload_image(image: PIL.Image, format='jpeg', ...) -> str` | `upload_image_async` |
| `encode(data, content_type) -> str`, `encode_file(path)`, `encode_image(img)` make data URIs (no upload) | - |

Gotcha: the docs page's import list omits `upload_file`/`upload`/`upload_image` and their `_async` variants, but they **do exist** as module attributes. They are not in `__all__`, so `from fal_client import *` will not import them. Use `fal_client.upload_file(...)`.

- Request handle methods: `handle.request_id`, `handle.status(with_logs=False)`, `handle.iter_events(with_logs=False, interval=0.1)`, `handle.get()` (blocks until done and returns the result), `handle.cancel()`. Re-attach with `SyncRequestHandle.from_request_id(client, application, request_id)`.
- Status classes: `fal_client.Queued(position)`, `fal_client.InProgress(logs)`, `fal_client.Completed(logs, metrics, error, error_type)`.
- Errors: `FalClientError`, `FalClientHTTPError(message, status_code, response_headers, response, error_type)`, `FalClientTimeoutError(timeout, request_id)`.
- `client_timeout` on subscribe: "If not set, waits indefinitely". **Always set it**, for example 120 for images and 600 for video.
- `start_timeout` is a server-side limit on queue wait time before processing starts.
- `StorageSettings(expires_in=Literal['never','immediate','1h','1d','7d','30d','1y'] | int | None, initial_acl=StorageACL|None)` is passed as `lifecycle=` to upload calls.

### Raw HTTP (if you skip the SDK)

- Queue submit: `POST https://queue.fal.run/<endpoint_id>` with a JSON body equal to `arguments`. The response is `{request_id, response_url, status_url, cancel_url, queue_position}`.
- Status: `GET https://queue.fal.run/<id>/requests/{request_id}/status` returns `{status: "IN_QUEUE"|"IN_PROGRESS"|"COMPLETED", request_id, response_url, status_url, cancel_url, logs, metrics, queue_position}`.
- Result: `GET .../requests/{request_id}`. Cancel: `PUT .../requests/{request_id}/cancel` (UNVERIFIED: I read the HTTP method only from the doc title, not the spec).
- Sync: `POST https://fal.run/<endpoint_id>`.
- The optional webhook is the `fal_webhook` query parameter on submit, or `webhook_url=` in the SDK.

## Media URLs, expiry and caching (important)

- Outputs are fal CDN URLs (e.g. `https://v3b.fal.media/files/...`). The FAQ says: "available for **at least 7 days by default**... Download and store any files you need to keep long-term". The Data Retention page says: "Expired files are permanently deleted and cannot be recovered."
- **We must download every generated image/video to our own storage immediately** and serve it from our backend. Never persist fal URLs as the canonical asset.
- Per-request expiry header: `X-Fal-Object-Lifecycle-Preference: {"expiration_duration_seconds": 3600}` (`null` means no expiration). Pass it via `headers={...}` in subscribe. Setting a short expiry, such as 1 day, is reasonable once we cache locally.
- `X-Fal-Store-IO: 0` stops fal from storing request inputs and outputs in dashboard history. History is kept for 90 days by default.
- `sync_mode: true` (available on all the image models below) returns the media as a **data URI** in the response and keeps the output out of request history. This saves a download round-trip but makes JSON responses large.
- Input images (for /edit and image-to-video) can be any publicly reachable URL, a presigned URL, a `fal_client.upload_file(...)` CDN URL, or a `data:image/png;base64,...` URI. The CDN page says some models accept data URIs and URLs work universally. URLs that need auth headers do **not** work.

## Rate limits and errors

- Concurrency limit, not RPM: **new accounts get 2 concurrent requests**. The limit rises automatically with paid credit purchases (based on the last 4 weeks of invoices), up to **40** self-serve. Requests above the limit **are queued** on the queue API.
- Sync API (`fal.run`) returns **429** with `{"detail": "...", "type": "concurrent_requests_limit", "data": {"limit": N, "notify": bool}}` and the headers `X-Fal-Needs-Retry: 1` and `X-Fal-Needs-Retry-Type: concurrent_requests_limit`. **Use the queue (`subscribe`/`submit`), not `run`, for GA batches.**
- Billing comes from prepaid credits. "You are not charged for server errors or for time spent waiting in the queue."
- Implication for a GA population of N: with 2 concurrent slots, a generation of 8 images at ~5-10 s each will take roughly 20-40 s. Fire them all with `asyncio.gather(subscribe_async...)`, because fal queues the rest. Latency numbers are UNVERIFIED and are not stated on the pages.

## Image models

All prices below are as stated on each model's `llms.txt` page on 2026-12-12. All endpoints listed are `active` in the catalog API.

Common output for the "Gemini/Nano Banana" family is `{"images": [ImageFile], "description": str}`, where `ImageFile = {url (required), content_type?, file_name?, file_size?, width?, height?}`.
Common output for the FLUX/Z-Image family is `{"images": [{url, width, height, content_type}], "timings": {...}, "seed": int, "has_nsfw_concepts": [bool], "prompt": str}`.

### 1. `fal-ai/gemini-25-flash-image` (text-to-image, "Nano Banana") at **$0.0398 per image**

| field | type | default | values |
|---|---|---|---|
| `prompt` | string | required | |
| `num_images` | int | 1 | 1-4 |
| `seed` | int | - | |
| `aspect_ratio` | enum | `"1:1"` | `"21:9" "16:9" "3:2" "4:3" "5:4" "1:1" "4:5" "3:4" "2:3" "9:16"` |
| `output_format` | enum | `"png"` | `"jpeg" "png" "webp"` |
| `safety_tolerance` | enum **string** | `"4"` | `"1"`..`"6"` (1 is strictest) |
| `sync_mode` | bool | false | data URI output |
| `limit_generations` | bool | true | forces 1 generation per prompt round |

Output: `{"images":[{"url","content_type","file_name",...}], "description": ""}`.

### 2. `fal-ai/gemini-25-flash-image/edit` (image editing / multi-image composition) at **$0.0398 per image**

The fields are the same as #1 plus **`image_urls: list[str]` (required)**. In this endpoint `aspect_ratio` defaults to **`"auto"`**, and the enum is `"auto"` plus the same 10 ratios. Output is the same as #1.
Use this for mutation and crossover, for example "keep the product from image 1 and apply the style of image 2".

### 3. `fal-ai/nano-banana` and `fal-ai/nano-banana/edit` at $0.0398 per image

Same schema and price as #1/#2; this is the same Google model under the "Nano Banana" alias. It is listed in pricing.md, while the gemini-25 id is not. Both IDs are active. I could not verify whether they are the same backend (UNVERIFIED), so treat them as interchangeable.

### 4. `fal-ai/flux/schnell` (identical schema at `fal-ai/flux-1/schnell`) at **$0.003 per megapixel**

| field | type | default | values |
|---|---|---|---|
| `prompt` | string | required | |
| `image_size` | enum or `{width,height}` | `"landscape_4_3"` | `"square_hd" "square" "portrait_4_3" "portrait_16_9" "landscape_4_3" "landscape_16_9"` or `{"width":int,"height":int}` |
| `num_inference_steps` | int | 4 | 1-12 |
| `guidance_scale` | float | 3.5 | 1-20 |
| `num_images` | int | 1 | 1-4 |
| `seed` | int | - | |
| `enable_safety_checker` | bool | true | unsafe output comes back as a black image |
| `output_format` | enum | `"jpeg"` | `"jpeg" "png"` (no webp) |
| `acceleration` | enum | `"none"` | `"none" "regular" "high"` |
| `sync_mode` | bool | false | |

A ~1 MP image costs about $0.003. This is the cheapest option, but it handles text in images weakly (UNVERIFIED quality claim).

### 5. `fal-ai/z-image/turbo` at **$0.005 per megapixel**

Fields: `prompt`, `image_size` (same enum/object as FLUX), `num_inference_steps` (default 8, range 1-8), `seed`, `num_images` (1-4), `enable_safety_checker` (default true), `output_format` (`jpeg|png|webp`, default `png`), `acceleration` (`none|regular|high`, default `regular`), `enable_prompt_expansion` (default false; the page says it adds "0.0025 credits per request"), and `sync_mode`. Output uses the FLUX-family shape, with width and height on each image.

### 6. `fal-ai/flux-2/flash` at **$0.005 per megapixel**

Fields: `prompt`, `guidance_scale` (default 2.5, range 0-20), `seed`, `image_size` (same enum/object; width and height must be 512-2048), `num_images` (1-4), `enable_prompt_expansion` (default false), `sync_mode`, `enable_safety_checker`, `output_format` (`jpeg|png|webp`, default `png`). Output uses the FLUX-family shape. An edit variant also exists: `fal-ai/flux-2/flash/edit` at $0.005 per processed MP (listed on pricing.md; I did not read its schema).

Other options, which I did not read in depth:
- `fal-ai/qwen-image` at $0.02/MP.
- `fal-ai/bytedance/seedream/v4.5/text-to-image` at $0.04/image (pricing.md).
- `fal-ai/nano-banana-2` at $0.08/image, which is over budget.
- **Imagen 4 Fast (`fal-ai/imagen4/preview/fast`) is `deprecated`** in the catalog and its llms.txt returns 404. Do not use it.

## Image-to-video (cheap, short)

### Recommended: `fal-ai/minimax/hailuo-02-fast/image-to-video`

Pricing: "Estimated pricing is **$0.017 per second** of video generated at 512p", so 6 s is about **$0.10**.

| field | type | default | values |
|---|---|---|---|
| `prompt` | string | required | |
| `image_url` | string | required | |
| `duration` | enum **string** | `"6"` | `"6" "10"` |
| `prompt_optimizer` | bool | true | |
| `enable_safety_checker` | bool | true | |

Output: `{"video": {"url": "https://v3.fal.media/files/.../output.mp4"}}`. The File object may also carry `content_type`, `file_name` and `file_size`.

### Alternative: `minimax/h3-max-turbo/image-to-video`

Pricing: $0.025/s at 480p, $0.04/s at 768p, $0.08/s at 1080p, so 5 s at 480p is $0.125.

Fields:
- `prompt` (required)
- `image_url` (optional first frame; without it the request is text-to-video)
- `end_image_url`
- `duration` (float, default 5, range 0.92-15)
- `resolution` (`"480P"|"768P"|"1080P"`, default `"768P"`)
- `seed`
- `enable_safety_checker`
- `sync_mode`
- `prompt_expansion_mode` (string `disabled|balanced|quality`, default `balanced`). The schema lists it as **required** even though it has a default, so always send it explicitly.
- `target_audio_url`

Output: `{"video": File, "expanded_prompt": str|null, "timings": obj|null}`.

### Discrepancy on other video models

pricing.md lists `fal-ai/pixverse/v6/image-to-video` at "$0.005 per seconds", but its model page says **$0.025-$0.115/s** depending on resolution and audio. pricing.md also lists `xai/grok-imagine-video/v1.5/image-to-video` at "$0.01 per seconds", but its model page says **$0.08/s at 480p**. **Trust the model `llms.txt` page, not the pricing.md table.**

`fal-ai/bytedance/seedance/v1/lite/image-to-video` is deprecated and rerouted to Pro Fast. `fal-ai/wan/v2.2-5b/image-to-video` costs a flat $0.15 per video.

## Recommendation

- **Default endpoint for key ad images: `fal-ai/gemini-25-flash-image` ($0.0398/image)**, with `fal-ai/gemini-25-flash-image/edit` for mutation and crossover from parent images.
  - It meets the ≤$0.04 target.
  - It supports native `aspect_ratio` values that suit ad placements: 1:1 feed, 4:5, 9:16 story, 16:9.
  - The same model family covers both generation and editing.
  - It is fal's "famous original" Nano Banana, which is good at prompt adherence and text (UNVERIFIED quality claim).
- **Cheap/fast fallback for mass population exploration:** `fal-ai/z-image/turbo` or `fal-ai/flux-2/flash` at about $0.005 per ~1 MP image, or `fal-ai/flux/schnell` at about $0.003. Use these for early GA generations and thumbnails, then render finalists with Gemini.
- **Video:** `fal-ai/minimax/hailuo-02-fast/image-to-video` (6 s, about $0.10). Generate video only for the top-K finalists.
- Price env knobs: keep the endpoint IDs in config, e.g. `FAL_IMAGE_MODEL`, `FAL_EDIT_MODEL`, `FAL_VIDEO_MODEL`, because the catalog churns (Imagen4 is already deprecated).

## Minimal Python (FastAPI-friendly, async)

```python
import asyncio, json, os, pathlib, httpx, fal_client   # FAL_KEY must be in env

IMG_MODEL  = os.getenv("FAL_IMAGE_MODEL", "fal-ai/gemini-25-flash-image")
EDIT_MODEL = os.getenv("FAL_EDIT_MODEL",  "fal-ai/gemini-25-flash-image/edit")
VID_MODEL  = os.getenv("FAL_VIDEO_MODEL", "fal-ai/minimax/hailuo-02-fast/image-to-video")
HEADERS = {  # short CDN retention because we cache locally; don't keep payloads in history
    "X-Fal-Object-Lifecycle-Preference": json.dumps({"expiration_duration_seconds": 86400}),
    "X-Fal-Store-IO": "0",
}
CACHE = pathlib.Path("media_cache"); CACHE.mkdir(exist_ok=True)

async def _download(url: str, name: str) -> pathlib.Path:
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.get(url); r.raise_for_status()
    p = CACHE / name; p.write_bytes(r.content); return p

async def gen_image(prompt: str, aspect_ratio: str = "4:5", seed: int | None = None) -> dict:
    args = {"prompt": prompt, "aspect_ratio": aspect_ratio, "num_images": 1, "output_format": "png"}
    if seed is not None: args["seed"] = seed
    res = await fal_client.subscribe_async(IMG_MODEL, arguments=args, headers=HEADERS, client_timeout=120)
    img = res["images"][0]
    local = await _download(img["url"], img.get("file_name") or f"{abs(hash(img['url']))}.png")
    return {"path": str(local), "remote_url": img["url"], "description": res.get("description")}

async def edit_image(prompt: str, parent_urls: list[str], aspect_ratio: str = "auto") -> dict:
    # parent_urls: public URLs, or fal CDN URLs from: await fal_client.upload_file_async(local_path)
    res = await fal_client.subscribe_async(
        EDIT_MODEL, arguments={"prompt": prompt, "image_urls": parent_urls, "aspect_ratio": aspect_ratio},
        headers=HEADERS, client_timeout=120)
    img = res["images"][0]
    return {"path": str(await _download(img["url"], img.get("file_name") or "edit.png")), "remote_url": img["url"]}

async def gen_video(prompt: str, image_url: str) -> str:
    res = await fal_client.subscribe_async(
        VID_MODEL, arguments={"prompt": prompt, "image_url": image_url, "duration": "6"},
        headers=HEADERS, client_timeout=600)
    return str(await _download(res["video"]["url"], "clip.mp4"))

async def gen_population(prompts: list[str]) -> list:
    # fal queues anything above the account concurrency limit (2 for new accounts)
    return await asyncio.gather(*(gen_image(p) for p in prompts), return_exceptions=True)
```

Error handling: catch `fal_client.FalClientHTTPError` (check `.status_code` and `.error_type`) and `fal_client.FalClientTimeoutError` (`.request_id`, which you can use to `result_async` later).

## Gotchas

1. URLs expire after ≥7 days by default (or sooner if we set the header). Always download.
2. `safety_tolerance` (Gemini) and `duration` (Hailuo) are **string enums**, not ints.
3. The Gemini /edit `aspect_ratio` default is `"auto"`, which follows the input image. The text-to-image default is `"1:1"`.
4. FLUX/Z-Image use `image_size` (named presets or `{width,height}`), not `aspect_ratio`. For 4:5 or 9:16 ads use `{"width":1024,"height":1280}` or `"portrait_16_9"`. Their price scales with megapixels.
5. FLUX schnell `output_format` has no `webp`.
6. If you disable the safety checker without authorization, it stays on. Flagged FLUX/Z-Image outputs come back as **black images**, so check `has_nsfw_concepts`.
7. `subscribe` without `client_timeout` can hang forever.
8. Use the queue API rather than `run`, because `run` gives a 429 on concurrency and fal does not retry it.
9. The `"cdn"` upload repository is deprecated, and the client falls back to `"fal_v3"` (client source). The default is fine.
10. The pricing.md table can disagree with the model pages. Treat the model `llms.txt` as authoritative. `/v1/models/pricing` needs a key.
11. UNVERIFIED: real latency per image, whether `fal-ai/gemini-25-flash-image` and `fal-ai/nano-banana` route to the same backend, whether there is any free-credit grant for new accounts, and exact behaviour with `limit_generations=false`.
