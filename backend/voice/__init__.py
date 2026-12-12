"""Voice matching + voice-over rendering (CONTRACT §13). Public API for backend/scripts_gen.py."""
from backend.voice.match import VoiceUnavailable, match_voice, render_voiceover, voice_settings_for

__all__ = ["match_voice", "render_voiceover", "voice_settings_for", "VoiceUnavailable"]
