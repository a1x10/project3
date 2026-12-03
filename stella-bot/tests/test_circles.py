import math
import struct

from bot import circles
from bot.keys import STORE
from bot.media import MediaFile

from .conftest import VASYA, settle, upsert


def test_envelope_follows_voice():
    rate = circles.RATE
    loud = b"".join(struct.pack("<h", int(12000 * math.sin(i / 5))) for i in range(rate // 2))
    quiet = b"\x00\x00" * (rate // 2)
    lv = circles.envelope(loud + quiet)
    assert len(lv) == circles.FPS
    assert min(lv[:10]) > 0.3 and max(lv[-10:]) == 0  # говорит — рот открыт, молчит — закрыт


async def test_circle_goes_as_video_note(brain):
    brain.llm.queue = ["ок"]
    await brain.handle_payload(upsert("привет", chat=VASYA, sender=VASYA))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, VASYA)
    await brain.outbox.send_media(chat, MediaFile("circle", b"mp4data", "video/mp4", "circle.mp4"), "привет!")
    sent = [m for m in brain.evo.sent if m["type"] == "ptv"]
    assert sent and sent[0]["to"] == VASYA
    last = (await brain.db.recent_messages(chat["id"], 1))[-1]
    assert last["text"].startswith("[кружок]") and last["kind"] == "video"


async def test_circle_tool_only_for_stella_with_model(brain, tmp_path):
    from pathlib import Path

    from bot.personas import MARK

    brain.s.elevenlabs_api_key = "k"
    seen = []

    async def grab(tools, prompt):
        seen.append(set(tools))
        return "ок"

    brain.llm.queue = [grab, grab, grab]
    await brain.handle_payload(upsert("стелла запиши кружок", chat=VASYA, sender=VASYA))
    await settle(brain)
    assert "send_circle" not in seen[-1]  # модели ещё нет — кружков нет
    model = Path(brain.s.data_dir) / "caller" / "stella.vrm"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"glTF")
    await brain.handle_payload(upsert("стелла запиши кружок", chat=VASYA, sender=VASYA))
    await settle(brain)
    assert "send_circle" in seen[-1]
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, VASYA)
    await brain.personas.set(chat["id"], MARK)
    await brain.handle_payload(upsert("марк запиши кружок", chat=VASYA, sender=VASYA))
    await settle(brain)
    assert "send_circle" not in seen[-1]  # у Марка модели нет


async def test_circle_tool_sends_rendered_circle(brain, monkeypatch):
    from pathlib import Path

    brain.s.elevenlabs_api_key = "k"
    model = Path(brain.s.data_dir) / "caller" / "stella.vrm"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"glTF")
    said = []

    async def fake_make(text, settings):
        said.append(text)
        return MediaFile("circle", b"mp4", "video/mp4", "circle.mp4")

    monkeypatch.setattr(circles, "make_circle", fake_make)

    async def use(tools, prompt):
        await tools["send_circle"].handler({"text": "привет, это я из своей комнаты"})
        return "щас запишу"

    brain.llm.queue = [use]
    await brain.handle_payload(upsert("стелла запиши кружок", chat=VASYA, sender=VASYA))
    await settle(brain)
    assert said == ["привет, это я из своей комнаты"]
    assert [m for m in brain.evo.sent if m["type"] == "ptv"]


async def test_incoming_circle_is_watched(brain, monkeypatch):
    from bot import video_watch

    from .test_video_watch import KEY

    calls = []

    async def fake_describe(data, mime, question, store, model, **kw):
        calls.append(mime)
        return "в кружке человек машет рукой и говорит привет", None

    async def fake_media(key, message=None):
        return b"video"

    monkeypatch.setattr(video_watch, "describe", fake_describe)
    monkeypatch.setattr(brain.evo, "media_base64", fake_media)
    await STORE.add("openrouter", KEY)
    try:
        brain.llm.queue = ["привет!"]
        msg = {"ptvMessage": {"mimetype": "video/mp4", "seconds": 4}}
        await brain.handle_payload(upsert(chat=VASYA, sender=VASYA, message=msg, message_type="ptvMessage"))
        await settle(brain)
        assert calls, "кружок без подписи в личке тоже смотрит"
        assert "машет рукой" in brain.llm.calls[-1]["prompt"]
    finally:
        STORE.keys = []
