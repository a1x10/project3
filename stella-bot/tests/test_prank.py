import json
from pathlib import Path

import pytest

from bot import caller

from .conftest import OWNER, VASYA, settle, upsert

OWNER_JID = f"{OWNER}@s.whatsapp.net"


def voice_reply(text: str, sender: str = OWNER_JID):
    quoted = {"stanzaId": "VOICE1", "participant": sender,
              "quotedMessage": {"audioMessage": {"seconds": 5, "ptt": True}}}
    msg = {"extendedTextMessage": {"text": text, "contextInfo": quoted}}
    return upsert(chat=sender, sender=sender, message=msg, message_type="extendedTextMessage")


async def test_owner_queues_prank(brain):
    brain.s.calls_enabled = True
    brain.s.prank_line = "caller"
    brain.s.prank_gap_minutes = 5
    brain.evo.media = b"OggS-voice"
    await brain.handle_payload(voice_reply("пранк +7 701 123 45 67"))
    await settle(brain)
    job = json.loads((Path(brain.s.data_dir) / "caller" / "prank" / "job.json").read_text())
    assert job["number"] == "77011234567"
    assert (Path(brain.s.data_dir) / "caller" / "prank" / job["audio"]).read_bytes() == b"OggS-voice"
    assert any("звоню" in (m.get("text") or "") for m in brain.evo.sent)
    assert not brain.llm.calls
    # второй — слишком рано
    await brain.handle_payload(voice_reply("пранк 77011234567"))
    await settle(brain)
    assert any("не так часто" in (m.get("text") or "") for m in brain.evo.sent)


async def test_prank_needs_quoted_recording(brain):
    brain.s.calls_enabled = True
    await brain.handle_payload(upsert("пранк 77011234567", chat=OWNER_JID, sender=OWNER_JID))
    await settle(brain)
    assert any("ответь этой командой" in (m.get("text") or "") for m in brain.evo.sent)
    assert not (Path(brain.s.data_dir) / "caller" / "prank" / "job.json").exists()


async def test_stranger_cannot_prank(brain):
    brain.s.calls_enabled = True
    brain.llm.queue = ["чего"]
    await brain.handle_payload(voice_reply("пранк 77011234567", sender=VASYA))
    await settle(brain)
    assert not (Path(brain.s.data_dir) / "caller" / "prank" / "job.json").exists()


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="нет ffmpeg")
def test_decode_audio(tmp_path):
    import subprocess

    src = tmp_path / "v.ogg"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=d=1.5", "-c:a", "libopus",
                    str(src)], check=True)
    pcm = caller.decode_audio(src)
    assert abs(len(pcm) / (caller.PRANK_RATE * 2) - 1.5) < 0.1


async def test_prank_tick_runs_job(tmp_path, monkeypatch):
    c = caller.Caller(Path(tmp_path), key="k")
    folder = Path(tmp_path) / "prank"
    folder.mkdir()
    (folder / "p.bin").write_bytes(b"x")
    (folder / "job.json").write_text(json.dumps({"number": "77011234567", "audio": "p.bin"}))

    class P:
        page = None

    c.phone = P()
    seen = []

    async def fake_run(number, audio, **kw):
        seen.append((number, audio.name))
        return "запись проиграна целиком"

    monkeypatch.setattr(c, "run_prank", fake_run)
    assert await c.prank_tick()
    assert seen == [("77011234567", "p.bin")]
    assert c.calls[-1]["result"] == "пранк: запись проиграна целиком"
    assert not (folder / "job.json").exists() and not (folder / "p.bin").exists()
    assert not await c.prank_tick()  # задание одно — второй раз не звонит


from .test_caller import FakeAudio, page  # noqa: E402,F401 — браузер из тестов звонков

FAKE_CHAT = """<html><body><div id="pane-side">чаты 12:30</div>
<div id="chat"><div role="button" aria-label="Voice call" onclick="call()">📞</div></div>
<div id="call"></div>
<script>
function call() {
  document.getElementById('call').innerHTML = '<span>Ringing…</span><button aria-label="End call" onclick="hang()">x</button>';
  setTimeout(() => {  // друг взял трубку — пошёл таймер
    let t = 0; const el = document.createElement('span'); el.id = 'timer';
    document.getElementById('call').appendChild(el);
    window.tick = setInterval(() => { t++; el.innerText = '0:' + String(t).padStart(2, '0'); }, 500);
  }, 1500);
}
function hang() { window.hung = true; clearInterval(window.tick); document.getElementById('call').innerHTML = ''; }
</script></body></html>"""


async def test_run_prank_dials_plays_and_hangs_up(page, tmp_path, monkeypatch):  # noqa: F811
    async def serve(route):
        await route.fulfill(body=FAKE_CHAT, content_type="text/html")

    await page.ctx.route("https://web.whatsapp.com/**", serve)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, page.ctx)
    c.audio = FakeAudio()
    monkeypatch.setattr(caller, "decode_audio", lambda p: b"\x01\x00" * caller.PRANK_RATE)  # 1 секунда
    audio = Path(tmp_path) / "p.bin"
    audio.write_bytes(b"x")
    result = await c.run_prank("77011234567", audio)
    assert result == "запись проиграна целиком"
    assert await page.evaluate("!!window.hung")  # положила трубку после записи
    assert len(c.audio.players[0].written) == caller.PRANK_RATE * 2  # вся запись ушла в «микрофон»


async def test_no_gap_by_default(brain):
    brain.s.calls_enabled = True
    brain.s.prank_line = "caller"
    brain.evo.media = b"OggS-voice"
    for _ in range(2):
        await brain.handle_payload(voice_reply("пранк 77011234567"))
        await settle(brain)
    assert not any("не так часто" in (m.get("text") or "") for m in brain.evo.sent)
    assert sum("звоню" in (m.get("text") or "") for m in brain.evo.sent) == 2


FAKE_CHAT_POPOVER = FAKE_CHAT.replace(
    '<div role="button" aria-label="Voice call" onclick="call()">📞</div>',
    '<div role="button" aria-label="Аудиозвонок" onclick="toggle()">📞</div><div id="pop"></div>').replace(
    "function call() {", """function toggle() {  // как новый WhatsApp: окошко с «Позвонить»; повторный клик его закрывает
  const p = document.getElementById('pop');
  p.innerHTML = p.innerHTML ? '' : '<button aria-label="Позвонить" onclick="call()">Позвонить</button>';
}
function call() { document.getElementById('pop').innerHTML = '';""")


async def test_run_prank_with_call_popover(page, tmp_path, monkeypatch):  # noqa: F811
    async def serve(route):
        await route.fulfill(body=FAKE_CHAT_POPOVER, content_type="text/html; charset=utf-8")

    await page.ctx.route("https://web.whatsapp.com/**", serve)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, page.ctx)
    c.audio = FakeAudio()
    monkeypatch.setattr(caller, "decode_audio", lambda p: b"\x01\x00" * caller.PRANK_RATE)
    audio = Path(tmp_path) / "p.bin"
    audio.write_bytes(b"x")
    assert await c.run_prank("77011234567", audio) == "запись проиграна целиком"
    assert await page.evaluate("!!window.hung")


async def test_prank_goes_to_second_line(brain, monkeypatch):
    from bot.brain import Brain

    brain.s.calls_enabled = True
    brain.s.prank_line = "prankline"
    brain.evo.media = b"OggS-voice"

    async def alive(url):
        return False

    monkeypatch.setattr(Brain, "_line_alive", staticmethod(alive))
    await brain.handle_payload(voice_reply("пранк 77011234567"))
    await settle(brain)
    assert any("пранк-линия не запущена" in (m.get("text") or "") for m in brain.evo.sent)

    async def up(url):
        return True

    monkeypatch.setattr(Brain, "_line_alive", staticmethod(up))
    await brain.handle_payload(voice_reply("пранк 77011234567"))
    await settle(brain)
    job = Path(brain.s.data_dir) / "prankline" / "prank" / "job.json"
    assert json.loads(job.read_text())["number"] == "77011234567"
    assert not (Path(brain.s.data_dir) / "caller" / "prank" / "job.json").exists()


async def test_prank_line_ignores_incoming_and_runs_jobs(page, tmp_path, monkeypatch):  # noqa: F811
    from .test_caller import FAKE_WA

    await page.set_content(FAKE_WA)
    c = caller.Caller(Path(tmp_path), key="k", prank_only=True)
    c.phone = caller.Phone(page, page.ctx)
    await page.evaluate("ring()")
    await c.tick()
    assert not await page.evaluate("!!window.accepted")  # входящий на пранк-линию — не берёт
    assert "не беру" in c.detail
    await page.set_content(FAKE_WA)
    folder = Path(tmp_path) / "prank"
    folder.mkdir()
    (folder / "p.bin").write_bytes(b"x")
    (folder / "job.json").write_text(json.dumps({"number": "77011234567", "audio": "p.bin"}))
    done = []

    async def fake_run(number, audio, **kw):
        done.append(number)
        return "запись проиграна целиком"

    monkeypatch.setattr(c, "run_prank", fake_run)
    await c.tick()
    assert done == ["77011234567"]


@pytest.mark.skipif(not __import__("shutil").which("ffmpeg"), reason="нет ффмпег")
def test_mix_to_voice():
    prank = b"\x10\x00" * caller.PRANK_RATE  # 1 с
    heard = b"\x20\x00" * (caller.PRANK_RATE * 2)  # 2 с — друг говорил и после записи
    ogg = caller.mix_to_voice(prank, heard)
    assert ogg.startswith(b"OggS")


async def test_run_prank_records_friend(page, tmp_path, monkeypatch):  # noqa: F811
    async def serve(route):
        await route.fulfill(body=FAKE_CHAT, content_type="text/html")

    await page.ctx.route("https://web.whatsapp.com/**", serve)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, page.ctx)
    c.audio = FakeAudio()
    monkeypatch.setattr(caller, "decode_audio", lambda p: b"\x01\x00" * (caller.PRANK_RATE // 2))
    monkeypatch.setattr(caller, "PRANK_REACTION", 1)
    monkeypatch.setattr(caller, "mix_to_voice", lambda a, b: b"OggS" + b"x" * len(b))
    audio = Path(tmp_path) / "p.bin"
    audio.write_bytes(b"x")
    out = Path(tmp_path) / "rec.ogg"
    assert await c.run_prank("77011234567", audio, record_to=out) == "запись проиграна целиком"
    assert out.read_bytes().startswith(b"OggS") and len(out.read_bytes()) > 4  # голос друга записан


async def test_bot_sends_prank_result_and_recording(brain):
    import json as _json

    await brain.handle_payload(upsert("привет", chat=OWNER_JID, sender=OWNER_JID))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, OWNER_JID)
    results = Path(brain.s.data_dir) / "prankline" / "prank" / "results"
    results.mkdir(parents=True)
    (results / "1.ogg").write_bytes(b"OggS-recording")
    (results / "1.json").write_text(_json.dumps({"chat_id": chat["id"], "result": "пранк: запись проиграна целиком",
                                                 "voice": "1.ogg"}))
    assert await brain.deliver_prank_results() == 1
    assert any("запись проиграна целиком" in (m.get("text") or "") for m in brain.evo.sent)
    assert [m for m in brain.evo.sent if m["type"] == "voice"]
    assert not list(results.iterdir())  # отправленное — удалено


@pytest.mark.parametrize("text", ["пранк @vasya_pupkin", "пранк t.me/vasya_pupkin", "стелла пранк https://t.me/vasya_pupkin"])
async def test_prank_by_telegram_nick_goes_to_tg_line(brain, monkeypatch, text):
    brain.s.calls_enabled = True
    brain.evo.media = b"OggS-voice"
    seen = []

    async def alive(url):
        seen.append(url)
        return True

    monkeypatch.setattr(type(brain), "_line_alive", staticmethod(alive))
    await brain.handle_payload(voice_reply(text))
    await settle(brain)
    job = json.loads((Path(brain.s.data_dir) / "tgcalls" / "prank" / "job.json").read_text())
    assert job["number"] == "@vasya_pupkin" and seen == ["http://tgcalls:8090"]


async def test_prank_by_nick_when_tg_line_is_down(brain, monkeypatch):
    brain.s.calls_enabled = True
    brain.evo.media = b"OggS-voice"

    async def dead(url):
        return False

    monkeypatch.setattr(type(brain), "_line_alive", staticmethod(dead))
    await brain.handle_payload(voice_reply("пранк @vasya_pupkin"))
    await settle(brain)
    assert any("Telegram не запущены" in (m.get("text") or "") for m in brain.evo.sent)
    assert not (Path(brain.s.data_dir) / "tgcalls" / "prank" / "job.json").exists()
