"""Кружки (видеосообщения): Стелла говорит в камеру из своей 3D-комнаты.

Голос — ElevenLabs (голос Стеллы), картинка — та же комната, что в видеозвонках (bot/static/callroom.js),
модель — data/caller/stella.vrm (её присылает владелец). Кадры рисуются по одному в браузере без экрана,
губы двигаются по громкости голоса; ffmpeg собирает квадратное видео 480×480 со звуком.
"""

from __future__ import annotations

import array
import asyncio
import base64
import logging
import math
import tempfile
from pathlib import Path
from typing import Any

from .media import MediaFile

log = logging.getLogger("stella.circles")

SIZE = 480
FPS = 24
RATE = 24000
MAX_SECONDS = 50
ROOM_JS = Path(__file__).parent / "static" / "callroom.js"
PAGE = "<!doctype html><html><body style='margin:0;background:#000'></body></html>"


class CircleError(Exception):
    pass


def model_path(settings: Any) -> Path:
    return Path(getattr(settings, "data_dir", "data")) / "caller" / "stella.vrm"


def available(settings: Any) -> bool:
    from . import elevenlabs

    return elevenlabs.available(settings) and model_path(settings).exists() and ROOM_JS.exists()


def envelope(pcm: bytes, rate: int = RATE, fps: int = FPS) -> list[float]:
    """Громкость голоса на каждый кадр (0..1) — по ней открывается рот."""
    a = array.array("h")
    a.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    step = max(1, rate // fps)
    out = []
    for i in range(0, len(a), step):
        chunk = a[i:i + step]
        rms = math.sqrt(sum(x * x for x in chunk) / max(1, len(chunk))) / 32768
        out.append(min(1.0, rms * 6))
    return out


async def render_frames(levels: list[float], model: Path, size: int = SIZE, fps: int = FPS) -> list[bytes]:
    """Кадры JPEG: комната в режиме кружка, по кадру на каждое значение громкости."""
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        import os

        browser = await pw.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH") or None,
                                           args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader",
                                                 "--ignore-gpu-blocklist", "--no-sandbox"])
        try:
            ctx = await browser.new_context(bypass_csp=True)

            async def serve_model(route: Any) -> None:
                await route.fulfill(path=str(model), content_type="model/gltf-binary")

            async def serve_page(route: Any) -> None:
                await route.fulfill(body=PAGE, content_type="text/html")

            await ctx.route("**/__stella/stella.vrm", serve_model)
            await ctx.route("https://stella.local/", serve_page)
            await ctx.add_init_script(path=str(ROOM_JS))
            page = await ctx.new_page()
            await page.goto("https://stella.local/")
            await page.evaluate(f"window.__r = window.__stella.make({{width: {size}, height: {size}, manual: true, "
                                "circle: true}); window.__r.ready")
            if not await page.evaluate("!!window.__r.stella"):
                raise CircleError("модель Стеллы не загрузилась")
            frames = []
            for level in levels:
                url = await page.evaluate("([dt, l]) => window.__r.step(dt, l)", [1 / fps, level])
                frames.append(base64.b64decode(url.split(",", 1)[1]))
            return frames
        finally:
            await browser.close()


async def mux(frames: list[bytes], pcm: bytes, fps: int = FPS, rate: int = RATE) -> bytes:
    """Кадры + голос -> mp4 (H.264 + AAC), квадрат — как кружок в WhatsApp и Telegram."""
    from .video_gen import VideoGenError, _ffmpeg

    with tempfile.TemporaryDirectory() as tmp:
        for i, f in enumerate(frames):
            Path(tmp, f"{i:05d}.jpg").write_bytes(f)
        Path(tmp, "voice.raw").write_bytes(pcm)
        out = Path(tmp, "circle.mp4")
        try:
            await _ffmpeg("-framerate", str(fps), "-i", str(Path(tmp, "%05d.jpg")),
                          "-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", str(Path(tmp, "voice.raw")),
                          "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
                          "-c:a", "aac", "-b:a", "64k", "-shortest", "-movflags", "+faststart", str(out),
                          timeout=240)
        except VideoGenError as exc:
            raise CircleError(str(exc)) from exc
        return out.read_bytes()


async def make_circle(text: str, settings: Any) -> MediaFile:
    """Текст -> кружок со Стеллой (mp4). Долго: десятки секунд."""
    from . import elevenlabs
    from .voice import clean_for_speech

    text = clean_for_speech(text)
    if not text:
        raise CircleError("нечего сказать")
    if not available(settings):
        raise CircleError("кружки недоступны: нужен ключ ElevenLabs и модель Стеллы (.vrm от владельца)")
    voice = elevenlabs.voice_for(settings, "stella")
    model_id = str(getattr(settings, "elevenlabs_tts_model", "") or elevenlabs.TTS_MODEL)
    try:
        pcm = await elevenlabs._post(settings, f"/text-to-speech/{voice}", {"text": text[:900], "model_id": model_id},
                                     params={"output_format": f"pcm_{RATE}"})
    except elevenlabs.ElevenError as exc:
        if str(exc) != "voice_not_found":
            raise CircleError(str(exc)) from exc
        pcm = await elevenlabs._post(settings, f"/text-to-speech/{elevenlabs.FALLBACK_STELLA}",
                                     {"text": text[:900], "model_id": model_id}, params={"output_format": f"pcm_{RATE}"})
    pcm = pcm[: RATE * 2 * MAX_SECONDS]
    levels = envelope(pcm) + [0.0] * (FPS // 2)  # полсекунды после фразы — закрыть рот
    frames = await asyncio.wait_for(render_frames(levels, model_path(settings)), timeout=600)
    data = await mux(frames, pcm + b"\x00\x00" * (RATE // 2))
    log.info("кружок готов: %.1f с, %d КБ", len(levels) / FPS, len(data) // 1024)
    return MediaFile("circle", data, "video/mp4", "circle.mp4")


def build_circle_tools(brain: Any, chat: dict[str, Any], ctx: Any, persona: str) -> list:
    """Инструмент send_circle — только Стелле (у Марка нет модели) и если есть ключ ElevenLabs и модель."""
    from datetime import date

    from .llm.base import ToolSpec
    from .tools import ToolError

    s = brain.s
    if persona != "stella" or not getattr(s, "circles_enabled", True) or not available(s):
        return []

    async def send_circle(args: dict[str, Any]) -> str:
        text = " ".join(str(args.get("text") or "").split())
        if len(text) < 2:
            raise ToolError("text: что сказать в кружке")
        if getattr(ctx, "circle_queued", False):
            raise ToolError("за один ответ — один кружок")
        key = f"circles:{chat['id']}:{date.today().isoformat()}"
        used = await brain.db.kv_get(key)
        limit = int(getattr(s, "circles_per_day", 10) or 0)
        if limit and not ctx.is_admin and used and used[1] >= limit:
            raise ToolError("кружков на сегодня в этом чате хватит")
        await brain.db.kv_add(key, 1)
        ctx.circle_queued = True
        actions = ctx.actions

        async def deliver() -> None:
            try:
                file = await make_circle(text, s)
            except Exception as exc:
                await brain.db.kv_add(key, -1)
                log.warning("кружок не получился: %s", exc)
                await actions.say(f"кружок не записался 😕 {str(exc)[:120]}", reply=True)
                return
            await actions.send_file(file, text[:500], reply=False)

        actions.spawn(deliver())
        return "кружок записывается и придёт отдельным сообщением примерно через минуту; текстом его не повторяй"

    return [ToolSpec(
        "send_circle",
        "Записать и отправить КРУЖОК (видеосообщение): ты говоришь в камеру из своей комнаты. Только когда просят "
        "кружок/видеосообщение («запиши кружок», «скинь кружочек») или очень к месту. text — что сказать, как вслух, "
        "коротко (до 2–3 предложений), без эмодзи и ссылок. В ответе текстом — пара слов, вроде «щас запишу».",
        {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        send_circle,
    )]
