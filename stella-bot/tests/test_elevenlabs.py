import shutil
import subprocess

import httpx
import pytest

from bot import elevenlabs

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="нет ffmpeg")


class S:
    elevenlabs_api_key = "test-key"
    elevenlabs_tts_model = ""


@needs_ffmpeg
async def test_speaker_makes_voice_note():
    seen = {}

    def handler(req):
        seen["path"], seen["key"] = req.url.path, req.headers.get("xi-api-key")
        seen["format"] = req.url.params.get("output_format")
        return httpx.Response(200, content=b"\x00\x01" * 24000)  # 1 с тишины PCM 16 бит

    sp = elevenlabs.ElevenSpeaker(S(), "VOICE1", transport=httpx.MockTransport(handler))
    assert sp.available
    f = await sp.speak("привет, это стелла")
    assert f.data.startswith(b"OggS") and f.kind == "audio"
    assert seen == {"path": "/v1/text-to-speech/VOICE1", "key": "test-key", "format": "pcm_24000"}


def test_no_key_no_eleven():
    class N:
        elevenlabs_api_key = ""

    assert not elevenlabs.available(N())
    assert elevenlabs.voice_for(N(), "mark") == elevenlabs.VOICE_MARK
    assert elevenlabs.voice_for(N(), "stella") == elevenlabs.VOICE_STELLA


@needs_ffmpeg
async def test_add_sound_muxes_audio(tmp_path, monkeypatch):
    v = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=red:s=320x240:d=3:r=24",
                    "-pix_fmt", "yuv420p", str(v)], check=True)
    a = tmp_path / "a.mp3"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1", str(a)], check=True)

    async def fake_sfx(settings, prompt, seconds, transport=None):
        return a.read_bytes()

    monkeypatch.setattr(elevenlabs, "sound_effect", fake_sfx)
    out = await elevenlabs.add_sound(S(), v.read_bytes(), "cat on a roof", 3)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", "-"],
                           input=out, capture_output=True, check=True)
    kinds = probe.stdout.decode().split()
    assert "video" in kinds and "audio" in kinds


async def test_brain_uses_eleven_voice_per_persona(brain):
    from bot.personas import MARK

    from .conftest import VASYA, settle, upsert

    brain.s.elevenlabs_api_key = "k"
    seen = {}

    async def grab(tools, prompt):
        seen["tool"] = tools.get("say_voice")
        return "ок"

    brain.llm.queue = [grab]
    await brain.handle_payload(upsert("стелла скажи голосом привет", chat=VASYA, sender=VASYA))
    await settle(brain)
    assert seen["tool"] is not None
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, VASYA)
    await brain.personas.set(chat["id"], MARK)
    ctx_voice = elevenlabs.voice_for(brain.s, brain.personas.cache[chat["id"]])
    assert ctx_voice == brain.s.elevenlabs_voice_mark


@needs_ffmpeg
async def test_missing_voice_falls_back():
    paths = []

    def handler(req):
        paths.append(req.url.path)
        if "VOICE_X" in req.url.path:
            return httpx.Response(400, json={"detail": {"status": "voice_not_found"}})
        return httpx.Response(200, content=b"\x00\x00" * 2400)

    sp = elevenlabs.ElevenSpeaker(S(), "VOICE_X", transport=httpx.MockTransport(handler))
    f = await sp.speak("привет")
    assert f.data.startswith(b"OggS") and paths[-1].endswith(elevenlabs.FALLBACK_STELLA)
