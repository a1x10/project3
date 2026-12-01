import json

import httpx

from bot import video_watch
from bot.keys import STORE, KeyStore

KEY = "sk-or-v1-" + "w" * 40


async def test_describe_sends_video_part():
    store = KeyStore()
    await store.add("openrouter", KEY)
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "кот прыгает в коробку"}}],
                                         "usage": {"cost": 0.004}})

    text, cost = await video_watch.describe(b"\x00\x00\x00\x18ftypmp42", "video/mp4", "что там", store,
                                            "bytedance-seed/seed-2-1-turbo", transport=httpx.MockTransport(handler))
    assert text == "кот прыгает в коробку" and cost == 0.004
    assert seen["model"] == "bytedance-seed/seed-2-1-turbo"
    part = seen["messages"][1]["content"][1]
    assert part["type"] == "video_url" and part["video_url"]["url"].startswith("data:video/mp4;base64,")
    assert "что там" in seen["messages"][1]["content"][0]["text"]


async def test_sent_video_is_watched_and_retold(brain, monkeypatch):
    from .conftest import VASYA, settle, upsert

    calls = []

    async def fake_describe(data, mime, question, store, model, **kw):
        calls.append((model, question))
        return "в видео кот прыгает в коробку и падает", 0.003

    async def fake_media(key, message=None):
        return b"video-bytes"

    monkeypatch.setattr(video_watch, "describe", fake_describe)
    monkeypatch.setattr(brain.evo, "media_base64", fake_media)
    await STORE.add("openrouter", KEY)
    try:
        brain.llm.queue = ["ахаха кот топ"]
        msg = {"videoMessage": {"caption": "стелла глянь", "mimetype": "video/mp4", "seconds": 7}}
        await brain.handle_payload(upsert(chat=VASYA, sender=VASYA, message=msg, message_type="videoMessage"))
        await settle(brain)
        assert calls and calls[0][0] == "bytedance-seed/seed-2-1-turbo" and "глянь" in calls[0][1]
        assert "кот прыгает в коробку" in brain.llm.calls[-1]["prompt"]
    finally:
        STORE.keys = []


async def test_shrink_big_video(tmp_path):
    import shutil
    import subprocess

    import pytest

    if not shutil.which("ffmpeg"):
        pytest.skip("нет ffmpeg")
    src = tmp_path / "big.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=1280x720:d=2:r=30",
                    "-f", "lavfi", "-i", "sine=d=2", "-shortest", "-pix_fmt", "yuv420p", str(src)], check=True)
    small = await video_watch.shrink(src.read_bytes())
    probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height",
                            "-of", "csv=p=0", "-"], input=small, capture_output=True, check=True)
    assert int(probe.stdout) == 480
