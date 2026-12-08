"""ElevenLabs: голосовые сообщения живым голосом (у Стеллы и Марка — свои) и звук для видео нейросетью.

Ключ — ELEVENLABS_API_KEY в .env (не в репозитории). Без ключа всё работает как раньше: голос — Piper на сервере,
видео — без звука.
"""

from __future__ import annotations

import asyncio
import logging
import tempfile
from pathlib import Path
from typing import Any

import httpx

from .media import MediaFile

log = logging.getLogger("stella.elevenlabs")

API = "https://api.elevenlabs.io/v1"
VOICE_STELLA = "OowtKaZH9N7iuGbsd00l"  # голос Стеллы (выбран владельцем)
VOICE_MARK = "g1G73EpCIdK4HUyDiLYF"  # Egor — молодой, энергичный
# стандартные голоса — есть в любом аккаунте (если выбранный не добавлен в «Мои голоса»)
FALLBACK_STELLA = "EXAVITQu4vr4xnSDxMaL"  # Sarah
FALLBACK_MARK = "TX3LPaxmHKxFdv7VOQHJ"  # Liam
TTS_MODEL = "eleven_multilingual_v2"
MAX_SPEAK_CHARS = 1000
SFX_MAX_SECONDS = 22


class ElevenError(Exception):
    pass


def _key(s: Any) -> str:
    return str(getattr(s, "elevenlabs_api_key", "") or "").strip()


def available(s: Any) -> bool:
    return bool(_key(s))


async def _post(s: Any, path: str, body: dict[str, Any], *, params: dict[str, str] | None = None,
                timeout: float = 120, transport: httpx.AsyncBaseTransport | None = None) -> bytes:
    if not available(s):
        raise ElevenError("нет ключа ElevenLabs (ELEVENLABS_API_KEY в .env)")
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=transport) as http:
            resp = await http.post(f"{API}{path}", json=body, params=params, headers={"xi-api-key": _key(s)})
    except httpx.HTTPError as exc:
        raise ElevenError(f"нет связи с ElevenLabs ({type(exc).__name__})") from None
    if resp.status_code != 200 or not resp.content:
        log.warning("ElevenLabs %s %s: %s", path, resp.status_code, resp.text[:300])
        if "voice_not_found" in resp.text:
            raise ElevenError("voice_not_found")
        hint = {401: "ключ не принят", 402: "кончились кредиты", 429: "лимит, попробуй позже"}.get(resp.status_code, "")
        raise ElevenError(f"ElevenLabs {resp.status_code}{': ' + hint if hint else ''}")
    return resp.content


class ElevenSpeaker:
    """Тот же интерфейс, что у Speaker (Piper): .available, .voice, await .speak(text) -> MediaFile (голосовое OGG)."""

    def __init__(self, settings: Any, voice: str, transport: httpx.AsyncBaseTransport | None = None):
        self.s = settings
        self.voice = voice
        self.transport = transport

    @property
    def available(self) -> bool:
        return available(self.s)

    async def speak(self, text: str, *, wait: float = 0) -> MediaFile:
        from .voice import VoiceError, clean_for_speech, encode_voice_note

        text = clean_for_speech(text)
        if not text:
            raise VoiceError("нечего озвучивать: нужен обычный текст")
        if len(text) > MAX_SPEAK_CHARS:
            raise VoiceError(f"слишком длинно для голосового (до {MAX_SPEAK_CHARS} знаков) — скажи короче")
        model = str(getattr(self.s, "elevenlabs_tts_model", "") or TTS_MODEL)
        try:
            try:
                pcm = await _post(self.s, f"/text-to-speech/{self.voice}", {"text": text, "model_id": model},
                                  params={"output_format": "pcm_24000"}, transport=self.transport)
            except ElevenError as exc:
                if str(exc) != "voice_not_found" or self.voice in (FALLBACK_STELLA, FALLBACK_MARK):
                    raise
                log.warning("голоса %s нет в аккаунте ElevenLabs — беру стандартный", self.voice)
                self.voice = (FALLBACK_MARK if self.voice in (voice_for(self.s, "mark"), voice_for(self.s, "minion"))
                              else FALLBACK_STELLA)
                pcm = await _post(self.s, f"/text-to-speech/{self.voice}", {"text": text, "model_id": model},
                                  params={"output_format": "pcm_24000"}, transport=self.transport)
        except ElevenError as exc:
            raise VoiceError(str(exc)) from exc
        ogg = await asyncio.to_thread(encode_voice_note, pcm, 24000)
        return MediaFile("audio", ogg, "audio/ogg; codecs=opus", "voice.ogg")


VOICE_MINION = "AMBVcbDUrtlxvHXHb36e"  # Bobby — смешной, высокий, мультяшный


def voice_for(settings: Any, persona: str) -> str:
    if persona == "minion":
        return str(getattr(settings, "elevenlabs_voice_minion", "") or VOICE_MINION)
    if persona == "mark":
        return str(getattr(settings, "elevenlabs_voice_mark", "") or VOICE_MARK)
    return str(getattr(settings, "elevenlabs_voice_stella", "") or VOICE_STELLA)


async def sound_effect(settings: Any, prompt: str, seconds: float,
                       transport: httpx.AsyncBaseTransport | None = None) -> bytes:
    """Звук под сцену (фон, шаги, музыка, эффекты) — mp3."""
    body = {"text": prompt[:450], "duration_seconds": max(1.0, min(SFX_MAX_SECONDS, float(seconds))),
            "prompt_influence": 0.4}
    return await _post(settings, "/sound-generation", body, timeout=180, transport=transport)


async def add_sound(settings: Any, video: bytes, prompt: str, seconds: float) -> bytes:
    """Наложить на видео сгенерированный звук (длинное видео — звук по кругу). Не вышло — исключение."""
    from .video_gen import VideoGenError, _ffmpeg

    sfx = await sound_effect(settings, "Realistic sound for this scene, no speech: " + prompt,
                             min(seconds, SFX_MAX_SECONDS))
    with tempfile.TemporaryDirectory() as tmp:
        v, a, out = Path(tmp, "v.mp4"), Path(tmp, "a.mp3"), Path(tmp, "out.mp4")
        v.write_bytes(video)
        a.write_bytes(sfx)
        try:
            await _ffmpeg("-i", str(v), "-stream_loop", "-1", "-i", str(a), "-map", "0:v:0", "-map", "1:a:0",
                          "-c:v", "copy", "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart",
                          str(out), timeout=180)
        except VideoGenError as exc:
            raise ElevenError(str(exc)) from exc
        return out.read_bytes()
