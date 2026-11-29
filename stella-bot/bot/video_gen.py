"""Видео нейросетью через OpenRouter (тот же ключ): по умолчанию TBC Mischief 1 (tbc/mischief-1):
самое дешёвое, оживляет первый кадр; со звуком и вертикальное — HeyGen Video (heygen/heygen-video-1).

Задание ставится в очередь (POST /videos), дальше — опрос статуса (GET /videos/{id}) и скачивание
(GET /videos/{id}/content). Цена — за секунду ролика: у Mischief 480p = $0.005/с, 720p = $0.01/с
(только 16:9, длина 3 или 5 с); у HeyGen сейчас скидка 50%: 480p ≈ $0.01/с, 768p ≈ $0.018/с, 1080p ≈ $0.05/с.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import math
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from .keys import base_url_of

log = logging.getLogger("stella.video_gen")

ASPECTS = {"square": "1:1", "wide": "16:9", "tall": "9:16"}
DEFAULT_MODEL = "tbc/mischief-1"
# что умеет модель: длины, качество, форма кадра, цена за секунду
MODELS: dict[str, dict[str, Any]] = {
    "tbc/mischief-1": {"durations": [3, 5], "resolutions": ["480p", "720p"], "aspects": ["16:9"],
                       "price": {"480p": 0.005, "720p": 0.01}, "frame": True},
    "heygen/heygen-video-1": {"durations": None, "resolutions": ["480p", "768p", "1080p"], "aspects": None,
                              "price": {"480p": 0.01, "768p": 0.018, "1080p": 0.05, "2K": 0.05}},
}
PRICE_PER_SECOND = MODELS["heygen/heygen-video-1"]["price"]
MAX_BYTES = 45 * 1024 * 1024
POLL_EVERY = 10.0


class VideoGenError(Exception):
    pass


def fit(model: str, seconds: int, resolution: str, aspect: str) -> tuple[int, str, str]:
    """Подогнать длину, качество и форму кадра под то, что модель умеет (иначе OpenRouter вернёт 400)."""
    caps = MODELS.get(model.strip())
    if not caps:
        return seconds, resolution, aspect
    if caps["durations"]:
        seconds = min(caps["durations"], key=lambda d: (abs(d - seconds), -d))
    if caps["resolutions"] and resolution not in caps["resolutions"]:
        resolution = caps["resolutions"][0]
    if caps["aspects"] and aspect not in caps["aspects"]:
        aspect = caps["aspects"][0]
    return seconds, resolution, aspect


def needs_frame(model: str) -> bool:
    """Модель оживляет картинку (image-to-video): сначала рисуем первый кадр, потом из него — видео."""
    return bool((MODELS.get(model.strip()) or {}).get("frame"))


def estimate_cost(seconds: int, resolution: str, model: str = "heygen/heygen-video-1") -> float:
    price = (MODELS.get(model.strip()) or MODELS["heygen/heygen-video-1"])["price"]
    return round(seconds * price.get(resolution, max(price.values())), 3)


async def generate(prompt: str, shape: str, seconds: int, resolution: str, store: Any, model: str, *,
                   timeout: float = 600, poll_every: float = POLL_EVERY, first_frame: bytes | None = None,
                   transport: httpx.AsyncBaseTransport | None = None) -> tuple[bytes, float | None]:
    """-> (байты mp4, цена в $ или None). Ключи OpenRouter — по очереди (лимит/перегрузка — следующий)."""
    keys = store.candidates("openrouter")
    if not keys:
        raise VideoGenError("нет ключа OpenRouter — добавь в панели («Ключи»)")
    model = model.strip() or DEFAULT_MODEL
    seconds, resolution, aspect = fit(model, int(seconds), resolution, ASPECTS.get(shape, "9:16"))
    body = {"model": model, "prompt": prompt[:2000], "duration": seconds, "resolution": resolution,
            "aspect_ratio": aspect}
    if first_frame:  # первый кадр (JPEG) — модель его оживляет
        url = "data:image/jpeg;base64," + base64.b64encode(first_frame).decode()
        body["frame_images"] = [{"type": "image_url", "image_url": {"url": url}, "frame_type": "first_frame"}]
    base = base_url_of("openrouter")
    errors: list[str] = []
    async with httpx.AsyncClient(timeout=60, transport=transport) as http:
        for item in keys:
            headers = {"Authorization": f"Bearer {item.key}"}
            try:
                resp = await http.post(f"{base}/videos", json=body, headers=headers)
            except httpx.HTTPError as exc:
                errors.append(type(exc).__name__)
                continue
            if resp.status_code in (401, 402, 403, 408, 429, 500, 502, 503, 504):
                errors.append(f"{resp.status_code}: {resp.text[:120]}")
                if resp.status_code in (429, 503):
                    await store.failed(item, f"видео: лимит/перегрузка ({resp.status_code})", 60)
                continue
            if resp.status_code not in (200, 201, 202):
                log.warning("видео: OpenRouter %s: %s", resp.status_code, resp.text[:500])
                raise VideoGenError(f"OpenRouter {resp.status_code}: {resp.text[:200]}")
            job = resp.json()
            job_id = str(job.get("id") or "")
            if not job_id:
                raise VideoGenError("OpenRouter не принял задание на видео")
            await store.used(item)
            log.info("видео: задание %s поставлено (%s, %d с, %s)", job_id, model, seconds, resolution)
            return await _wait_and_download(http, base, job_id, headers, timeout, poll_every)
    raise VideoGenError("видео не получилось: " + "; ".join(errors)[:300])


async def _wait_and_download(http: httpx.AsyncClient, base: str, job_id: str, headers: dict[str, str],
                             timeout: float, poll_every: float) -> tuple[bytes, float | None]:
    deadline = time.monotonic() + timeout
    while True:
        await asyncio.sleep(poll_every)
        try:
            resp = await http.get(f"{base}/videos/{job_id}", headers=headers)
        except httpx.HTTPError:
            if time.monotonic() > deadline:
                raise VideoGenError("видео делалось слишком долго") from None
            continue
        state = resp.json() if resp.status_code == 200 else {}
        status = str(state.get("status") or "")
        if status == "completed":
            break
        if status in ("failed", "cancelled", "expired"):
            err = state.get("error")
            msg = err.get("message") if isinstance(err, dict) else err
            raise VideoGenError(f"видео не получилось: {str(msg or status)[:200]}")
        if time.monotonic() > deadline:
            raise VideoGenError("видео делалось слишком долго")
    cost = (state.get("usage") or {}).get("cost")
    resp = await http.get(f"{base}/videos/{job_id}/content", params={"index": 0}, headers=headers, timeout=180)
    if resp.status_code != 200 or not resp.content:
        raise VideoGenError(f"не получилось скачать видео ({resp.status_code})")
    if len(resp.content) > MAX_BYTES:
        raise VideoGenError("видео получилось слишком большим")
    return resp.content, float(cost) if cost is not None else None


# ---------- минутное видео: куски подряд, каждый начинается с последнего кадра предыдущего ----------
LONG_SECONDS = 60
LONG_MAX_BYTES = 45 * 1024 * 1024


def long_plan(model: str, resolution: str, total: int = LONG_SECONDS) -> tuple[int, int, str]:
    """-> (сколько кусков, секунд в куске, качество): куски — самой большой длины, что умеет модель."""
    seconds, resolution, _ = fit(model, 30, resolution, "16:9")
    return max(1, math.ceil(total / seconds)), seconds, resolution


async def _ffmpeg(*args: str, timeout: float = 300) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise VideoGenError("на сервере нет ffmpeg — склеить видео не получится")
    proc = await asyncio.create_subprocess_exec(exe, "-hide_banner", "-loglevel", "error", "-y", *args,
                                                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
    try:
        _, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise VideoGenError("ffmpeg работал слишком долго") from None
    if proc.returncode != 0:
        raise VideoGenError(f"ffmpeg: {(err or b'').decode(errors='replace')[:200]}")


async def last_frame(clip: bytes) -> bytes:
    """Последний кадр ролика (JPEG) — с него начнётся следующий кусок, чтобы не было скачков."""
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp, "in.mp4"), Path(tmp, "last.jpg")
        src.write_bytes(clip)
        await _ffmpeg("-sseof", "-0.2", "-i", str(src), "-frames:v", "1", "-q:v", "3", str(out), timeout=60)
        return out.read_bytes()


async def concat(clips: list[bytes]) -> bytes:
    """Склеить куски в одно mp4 (перекодируем — у кусков может немного отличаться формат)."""
    if len(clips) == 1:
        return clips[0]
    with tempfile.TemporaryDirectory() as tmp:
        args: list[str] = []
        for i, clip in enumerate(clips):
            path = Path(tmp, f"{i}.mp4")
            path.write_bytes(clip)
            args += ["-i", str(path)]
        # все куски — к одной ширине и частоте кадров, иначе concat не склеит
        chains = "".join(f"[{i}:v]scale=854:-2,setsar=1,fps=24,format=yuv420p[v{i}];" for i in range(len(clips)))
        joined = "".join(f"[v{i}]" for i in range(len(clips)))
        out = Path(tmp, "out.mp4")
        await _ffmpeg(*args, "-filter_complex", f"{chains}{joined}concat=n={len(clips)}:v=1:a=0[v]",
                      "-map", "[v]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                      "-movflags", "+faststart", str(out), timeout=600)
        return out.read_bytes()


async def generate_long(scenes: list[str], shape: str, resolution: str, store: Any, model: str, *,
                        first_frame: bytes | None = None, on_clip: Any = None, poll_every: float = POLL_EVERY,
                        transport: httpx.AsyncBaseTransport | None = None) -> tuple[bytes, float, int]:
    """Минутное видео: сцены по очереди, каждая — с последнего кадра предыдущей; потом склейка.
    -> (mp4, цена в $, сколько кусков вышло). Кусок не получился дважды — отдаём то, что успели (если ≥ 2)."""
    count, seconds, resolution = long_plan(model, resolution)
    scenes = [s for s in scenes if s.strip()] or ["the same scene continues"]
    clips: list[bytes] = []
    cost = 0.0
    frame = first_frame
    for i in range(count):
        scene = scenes[min(i, len(scenes) - 1)] if len(scenes) > 1 else scenes[0]
        prompt = (f"Part {i + 1} of {count} of one continuous video, same characters, style and place. {scene}"
                  if count > 1 else scene)
        for attempt in (1, 2):
            try:
                data, c = await generate(prompt, shape, seconds, resolution, store, model, first_frame=frame,
                                         poll_every=poll_every, transport=transport)
                break
            except VideoGenError as exc:
                log.warning("минутное видео: кусок %d/%d, попытка %d: %s", i + 1, count, attempt, exc)
                if attempt == 2:
                    data = None
        if data is None:
            if len(clips) >= 2:
                break
            raise VideoGenError(f"не получился кусок {i + 1} из {count}")
        clips.append(data)
        cost += c if c is not None else estimate_cost(seconds, resolution, model)
        if on_clip is not None:
            await on_clip(len(clips), count)
        if needs_frame(model) and i + 1 < count:
            try:
                frame = await last_frame(data)
            except VideoGenError as exc:
                log.warning("минутное видео: последний кадр не достать: %s", exc)
    video = await concat(clips)
    if len(video) > LONG_MAX_BYTES:
        raise VideoGenError("видео получилось слишком большим")
    return video, round(cost, 4), len(clips)
