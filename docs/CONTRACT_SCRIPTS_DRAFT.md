## Contract: winner video scripts + voice (CONTRACT §13, draft v1)

Flow: a finished (or finals) run's winning ad → **10 VideoScripts** for a 20 s ad → each is scored by the winner's island crowd (digital twins) + Jev → the best one is auto-selected (a human can override) → the voice matcher picks an ElevenLabs voice for its voice_spec → voice-over rendered → (later) the 20 s video uses that script's scenes + voice-over.

### Pydantic models (backend/models.py; mirrored in frontend/src/types.ts)
- VoiceSpec: gender ("female"|"male"|"neutral"), age ("young"|"middle_aged"|"old"), accent (free text, e.g. "british RP", "american", "japanese", "australian"), language (ISO code, e.g. "en", "ja"), delivery ("posh"|"energetic"|"happy"|"warm"|"calm"|"narrator"|"conversational"|"authoritative"|"playful"), pace ("slow"|"medium"|"fast"), energy (1-5), notes (str)
- Scene: idx, start_s, end_s, shot (what we see), camera (move/framing), on_screen_text (≤ 8 words, may be ""), visual_prompt (text-free image prompt), motion_prompt
- VideoScript: id ("scr_xxxxxxxx"), ad_id, run_id, n (1-10), title, concept (1 line), target (which audience segment / lens), duration_s=20, scenes [3-6, covering 0..20 s, no gaps], voiceover {text (≈40-55 words for 20 s; island language), language}, voice_spec VoiceSpec, music_mood (str), rationale (why this fits the demographic), created_by (LLM model label)
- ScriptScore: script_id, island, crowd (0..1), jev (0..1), fitness (0..1, same ensemble weight as the run), stops/likes counts optional, top_quotes [≤3 str], judge labels (SOURCE_LABELS)
- VoiceChoice: script_id, provider ("elevenlabs"|"fal-elevenlabs"|"none"), voice_id, name, gender, age, accent, language, descriptive, use_case, preview_url, match_score (0..1), why (str), candidates [{voice_id,name,match_score,labels}] (≤5)
- Asset.kind gains "audio".

### Events (append-only, both reducers)
- `scripts_generated` {ad_id, scripts: [VideoScript]}
- `script_scored` {ad_id, score: ScriptScore}  (one per script)
- `script_selected` {ad_id, script_id, by: "crowd+jev"|"human", reason}
- `voice_matched` {ad_id, script_id, choice: VoiceChoice}
- `voiceover_rendered` {ad_id, script_id, asset: Asset(kind="audio", url=/runs/<run>/assets/<script_id>_vo.mp3, model="elevenlabs:<model_id>", cost_usd)}
- also the existing `log` / `cost_update` events for progress + spend

### State (Run, both reducers): run.scripts: {ad_id: {scripts: [VideoScript], scores: {script_id: ScriptScore}, selected: script_id|null, selected_by, voice: {script_id: VoiceChoice}, voiceovers: {script_id: Asset}}}

### HTTP
- POST /api/runs/{id}/winner/scripts  {ad_id?: str, n?: 10, force?: bool} → starts the generation+scoring+voice pipeline in the background, returns {ok, ad_id}. Default ad_id = the winner (run_finished.winner_id), else the finals leader.
- POST /api/runs/{id}/winner/scripts/select {ad_id, script_id, reason} → human override → `script_selected` by "human" → re-match voice + render voice-over for it
- POST /api/voice/preview {script_id or voice_spec + text} is optional

### Module ownership
- backend/scripts_gen.py (Agent A): generate + score + select + orchestration (calls voice functions), endpoints, models, events, reducers (state.py), CONTRACT §13
- backend/voice/ (Agent B): elevenlabs.py adapter + match.py voice matcher; public API:
    `async def match_voice(spec: VoiceSpec, script: VideoScript|None=None, llm=None) -> VoiceChoice`
    `async def render_voiceover(script: VideoScript, choice: VoiceChoice, out_path: Path) -> Asset`  (kind audio, mp3)
  Agent A imports these. Until B lands, A uses a stub behind the same signature.
- frontend Scripts UI (Agent C): new src/screens/ScriptsScreen.tsx + route `/run/:id/scripts` + nav tab "Scripts", reducer cases, types.
- The 20 s video pipeline (backend/render/video_ad.py, WinnerScreen video player) belongs to ANOTHER agent that is still working. Do NOT edit video_ad.py or the video parts of WinnerScreen/AdModal. Hooking the selected script into the video comes later.
