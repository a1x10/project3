"""Видео нейросетью (HeyGen через OpenRouter): задание → опрос → скачивание; просьба «сделай видео» — наверняка."""

import json

import httpx
import pytest

from bot import video_gen
from bot.keys import STORE, KeyStore
from bot.media_tools import wants_video

KEY = "sk-or-v1-" + "v" * 40
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"0" * 100


async def test_job_poll_download():
    store = KeyStore()
    await store.add("openrouter", KEY)
    calls = []
    polls = iter(["pending", "in_progress", "completed"])

    def handler(req):
        calls.append((req.method, req.url.path))
        if req.method == "POST":
            body = json.loads(req.content)
            assert body == {"model": "heygen/heygen-video-1", "prompt": "a cat dancing", "duration": 5,
                            "resolution": "480p", "aspect_ratio": "9:16"}
            return httpx.Response(202, json={"id": "job1", "status": "pending"})
        if req.url.path.endswith("/content"):
            return httpx.Response(200, content=MP4)
        status = next(polls)
        return httpx.Response(200, json={"status": status, "usage": {"cost": 0.1}})

    data, cost = await video_gen.generate("a cat dancing", "tall", 5, "480p", store, "heygen/heygen-video-1",
                                          poll_every=0, transport=httpx.MockTransport(handler))
    assert data == MP4 and cost == 0.1
    assert calls[0] == ("POST", "/api/v1/videos") and calls[-1] == ("GET", "/api/v1/videos/job1/content")


async def test_failed_job_reports_error():
    store = KeyStore()
    await store.add("openrouter", KEY)

    def handler(req):
        if req.method == "POST":
            return httpx.Response(202, json={"id": "j"})
        return httpx.Response(200, json={"status": "failed", "error": {"message": "content policy"}})

    with pytest.raises(video_gen.VideoGenError, match="content policy"):
        await video_gen.generate("x", "wide", 5, "480p", store, "m", poll_every=0,
                                 transport=httpx.MockTransport(handler))
    assert video_gen.estimate_cost(5, "480p") == 0.05


def test_wants_video():
    assert wants_video("стелла сделай видео как кот танцует") and wants_video("сгенерируй короткий ролик про море")
    assert not wants_video("сделай мультик") and not wants_video("скинь видео https://youtu.be/x")
    assert not wants_video("как дела")


async def test_video_request_is_queued_even_if_model_forgets(brain, monkeypatch):
    from .conftest import VASYA, settle, upsert

    async def fake_generate(prompt, shape, seconds, resolution, store, model, **kw):
        fake_generate.calls.append((prompt, shape, seconds, resolution))
        return MP4, 0.1
    fake_generate.calls = []
    monkeypatch.setattr(video_gen, "generate", fake_generate)
    await STORE.add("openrouter", KEY)
    try:
        brain.llm.queue = ["щас"]
        await brain.handle_payload(upsert("стелла сделай видео как кот танцует", chat=VASYA, sender=VASYA))
        await settle(brain)
        assert "обязательно вызови make_ai_video" in brain.llm.calls[-1]["prompt"]
        assert fake_generate.calls and fake_generate.calls[0][1:] == ("tall", 5, "480p")
        assert [m for m in brain.evo.sent if m["type"] == "media" and m.get("mediatype") == "video"]
    finally:
        STORE.keys = []


def test_mischief_limits_are_respected():
    # Mischief умеет только 16:9, 3 или 5 секунд, 480p/720p — остальное подгоняется, а не падает с 400
    assert video_gen.fit("tbc/mischief-1", 10, "1080p", "9:16") == (5, "480p", "16:9")
    assert video_gen.fit("tbc/mischief-1", 3, "720p", "16:9") == (3, "720p", "16:9")
    assert video_gen.fit("tbc/mischief-1", 4, "480p", "1:1") == (5, "480p", "16:9")
    assert video_gen.fit("heygen/heygen-video-1", 10, "1080p", "9:16") == (10, "1080p", "9:16")
    assert video_gen.estimate_cost(5, "480p", "tbc/mischief-1") == 0.025
    assert video_gen.DEFAULT_MODEL == "tbc/mischief-1"


async def test_first_frame_is_sent():
    store = KeyStore()
    await store.add("openrouter", KEY)
    seen = {}

    def handler(req):
        if req.method == "POST":
            seen.update(json.loads(req.content))
            return httpx.Response(202, json={"id": "j", "status": "pending"})
        if req.url.path.endswith("/content"):
            return httpx.Response(200, content=MP4)
        return httpx.Response(200, json={"status": "completed"})

    await video_gen.generate("a cat", "tall", 5, "480p", store, "tbc/mischief-1", poll_every=0,
                             first_frame=b"\xff\xd8jpeg", transport=httpx.MockTransport(handler))
    assert seen["aspect_ratio"] == "16:9" and seen["duration"] == 5
    frame = seen["frame_images"][0]
    assert frame["frame_type"] == "first_frame" and frame["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert video_gen.needs_frame("tbc/mischief-1") and not video_gen.needs_frame("heygen/heygen-video-1")


def test_long_plan_and_tag():
    from bot.media_tools import wants_long_video

    assert video_gen.long_plan("tbc/mischief-1", "480p") == (12, 5, "480p")
    assert video_gen.long_plan("heygen/heygen-video-1", "480p") == (2, 30, "480p")
    assert wants_long_video("сделай видео как кот летит в космос /009") and wants_long_video("про море /009  ")
    assert not wants_long_video("сделай видео как кот летит") and not wants_long_video("/009 потом текст")


async def test_long_video_chains_frames(monkeypatch):
    sent = []

    async def fake_generate(prompt, shape, seconds, resolution, store, model, *, first_frame=None, **kw):
        sent.append((prompt, seconds, first_frame))
        return b"clip%d" % len(sent), 0.025

    async def fake_last(clip):
        return b"frame-of-" + clip

    async def fake_concat(clips):
        return b"+".join(clips)

    monkeypatch.setattr(video_gen, "generate", fake_generate)
    monkeypatch.setattr(video_gen, "last_frame", fake_last)
    monkeypatch.setattr(video_gen, "concat", fake_concat)
    data, cost, made = await video_gen.generate_long([f"scene {i}" for i in range(12)], "wide", "480p", None,
                                                     "tbc/mischief-1", first_frame=b"first")
    assert made == 12 and cost == 0.3 and data.count(b"+") == 11
    assert sent[0][2] == b"first" and sent[1][2] == b"frame-of-clip1" and sent[11][2] == b"frame-of-clip11"
    assert "Part 1 of 12" in sent[0][0] and "scene 11" in sent[11][0] and all(s[1] == 5 for s in sent)


async def test_long_video_keeps_what_was_made(monkeypatch):
    n = {"i": 0}

    async def flaky(prompt, *a, **kw):
        n["i"] += 1
        if n["i"] > 3:
            raise video_gen.VideoGenError("502")
        return b"c", None

    async def ident(x):
        return x if isinstance(x, bytes) else b"".join(x)

    monkeypatch.setattr(video_gen, "generate", flaky)
    monkeypatch.setattr(video_gen, "last_frame", ident)
    monkeypatch.setattr(video_gen, "concat", ident)
    data, cost, made = await video_gen.generate_long(["s"], "wide", "480p", None, "tbc/mischief-1")
    assert made == 3 and data == b"ccc"


async def test_long_video_request_via_tag(brain, monkeypatch):
    from .conftest import VASYA, settle, upsert

    calls = []

    async def fake_long(scenes, shape, resolution, store, model, **kw):
        calls.append((scenes, shape))
        return MP4, 0.3, 12
    monkeypatch.setattr(video_gen, "generate_long", fake_long)
    await STORE.add("openrouter", KEY)
    try:
        brain.llm.queue = ["ок"]
        await brain.handle_payload(upsert("стелла кот путешествует по миру /009", chat=VASYA, sender=VASYA))
        await settle(brain)
        assert "МИНУТНОЕ видео" in brain.llm.calls[-1]["prompt"]
        assert calls and calls[0][1] == "wide" and "/009" not in calls[0][0][0]
        assert [m for m in brain.evo.sent if m["type"] == "media" and m.get("mediatype") == "video"]
    finally:
        STORE.keys = []


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="нет ffmpeg")
async def test_ffmpeg_last_frame_and_concat(tmp_path):
    import subprocess

    clips = []
    for i, (color, size) in enumerate([("red", "854x480"), ("blue", "1280x720")]):
        out = tmp_path / f"{i}.mp4"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"color={color}:s={size}:d=1:r=24",
                        "-pix_fmt", "yuv420p", str(out)], check=True)
        clips.append(out.read_bytes())
    frame = await video_gen.last_frame(clips[0])
    assert frame[:2] == b"\xff\xd8"
    joined = await video_gen.concat(clips)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", "-"],
                           input=joined, capture_output=True, check=True)
    assert 1.8 < float(probe.stdout) < 2.3
