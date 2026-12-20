import asyncio
import base64
import json
from pathlib import Path

import pytest

from bot import caller


class FakeProc:
    def __init__(self, chunks=0):
        self.returncode = None
        self.stdout = asyncio.StreamReader()
        for _ in range(chunks):
            self.stdout.feed_data(b"\x01\x00" * (caller.CHUNK // 2))
        self.written = bytearray()
        proc = self

        class W:
            def write(self, d):
                proc.written += d

            async def drain(self):
                pass
        self.stdin = W()

    def kill(self):
        self.returncode = -9


class FakeAudio:
    def __init__(self):
        self.recs, self.players, self.rates = [], [], []

    async def record(self, rate):
        self.rates.append(("in", rate))
        p = FakeProc(chunks=3)
        self.recs.append(p)
        return p

    async def play(self, rate):
        self.rates.append(("out", rate))
        p = FakeProc()
        self.players.append(p)
        return p


class FakeWS:
    def __init__(self, incoming):
        self.incoming = list(incoming)
        self.sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, data):
        self.sent.append(json.loads(data))

    async def recv(self):
        await asyncio.sleep(0.01)
        if not self.incoming:
            raise ConnectionError("closed")
        return json.dumps(self.incoming.pop(0))


async def test_bridge_streams_both_ways():
    audio_b64 = base64.b64encode(b"\x02\x00" * 100).decode()
    ws = FakeWS([
        {"type": "conversation_initiation_metadata", "conversation_initiation_metadata_event":
            {"agent_output_audio_format": "pcm_22050", "user_input_audio_format": "pcm_16000"}},
        {"type": "ping", "ping_event": {"event_id": 7}},
        {"type": "audio", "audio_event": {"audio_base_64": audio_b64}},
        {"type": "interruption"},
        {"type": "audio", "audio_event": {"audio_base_64": audio_b64}},
    ])
    audio = FakeAudio()
    reason = await caller.bridge("wss://x", audio, asyncio.Event(), max_seconds=10, connect=lambda *a, **k: ws)
    assert reason == "агент закончил разговор"
    assert ws.sent[0] == {"type": "conversation_initiation_client_data"}
    assert {"type": "pong", "event_id": 7} in ws.sent
    assert any("user_audio_chunk" in m for m in ws.sent)  # голос звонящего ушёл агенту
    assert ("in", 16000) in audio.rates and ("out", 22050) in audio.rates
    assert len(audio.players) == 2 and audio.players[0].returncode == -9  # перебили — старый звук сброшен
    assert len(audio.players[1].written) == 200


async def test_bridge_stops_when_caller_hangs_up():
    stop = asyncio.Event()
    stop.set()
    ws = FakeWS([{"type": "ping", "ping_event": {"event_id": 1}}] * 50)
    reason = await caller.bridge("wss://x", FakeAudio(), stop, max_seconds=10, connect=lambda *a, **k: ws)
    assert reason == "звонящий положил трубку"


FAKE_WA = """<html><body>
<div id="pane-side">чаты</div>
<div id="call"></div>
<script>
function ring() {
  document.getElementById('call').innerHTML =
    '<div role="button" aria-label="Decline">x</div><div role="button" aria-label="Accept" onclick="answer()">ok</div>';
}
function answer() {
  window.accepted = true;
  document.getElementById('call').innerHTML =
    '<button aria-label="End call" onclick="window.ended=true;this.remove()">end</button>';
}
</script>
<div role="button" aria-label="Reply">reply in a message menu</div>
</body></html>"""


@pytest.fixture
async def page(tmp_path):
    pw_mod = pytest.importorskip("playwright.async_api")
    async with pw_mod.async_playwright() as pw:
        try:
            browser = await pw.chromium.launch()
        except Exception:
            try:
                browser = await pw.chromium.launch(executable_path="/opt/pw-browsers/chromium")
            except Exception as exc:
                pytest.skip(f"нет браузера: {exc}")
        ctx = await browser.new_context()
        p = await ctx.new_page()
        await p.set_content(FAKE_WA)
        p.ctx = ctx
        yield p
        await browser.close()


async def test_phone_takes_call_and_hangs_up(page, tmp_path, monkeypatch):
    phone = caller.Phone(page)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = phone
    assert await phone.ready()
    await c.tick()
    assert c.state == "ready" and not await page.evaluate("!!window.accepted")  # нет звонка — ничего не жмёт

    async def fake_agent(http, key, data_dir, persona="stella"):
        return "agent1"

    async def fake_url(http, key, agent):
        return "wss://fake"

    async def fake_bridge(url, audio, stop, *, max_seconds, **kw):
        assert await page.evaluate("!!window.accepted")
        return "агент закончил разговор"

    monkeypatch.setattr(caller, "ensure_agent", fake_agent)
    monkeypatch.setattr(caller, "signed_url", fake_url)
    monkeypatch.setattr(caller, "bridge", fake_bridge)
    await page.evaluate("ring()")
    await c.tick()
    assert await page.evaluate("!!window.ended")  # после разговора сам положил трубку
    assert c.calls[-1]["result"] == "агент закончил разговор"


async def test_no_key_no_answer(page, tmp_path):
    c = caller.Caller(Path(tmp_path), key="")
    c.phone = caller.Phone(page)
    await page.evaluate("ring()")
    await c.tick()
    assert not await page.evaluate("!!window.accepted") and "ключа" in c.detail


def test_disabled_state_persists(tmp_path):
    c = caller.Caller(Path(tmp_path))
    c.set_enabled(False)
    assert caller.Caller(Path(tmp_path)).enabled is False


POPUP_WA = FAKE_WA.replace("function answer() {", """function answer() {
  window.accepted = true;
  document.getElementById('call').innerHTML = '';
  const w = window.open('', 'call');
  w.document.body.innerHTML = '<button aria-label="Mute">m</button>'
    + '<button aria-label="End call" onclick="window.opener.ended=true;window.close()">end</button>';
  return;""")


async def test_call_in_separate_window(page, tmp_path, monkeypatch):
    await page.set_content(POPUP_WA)
    phone = caller.Phone(page, page.ctx)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = phone

    async def fake_agent(http, key, data_dir, persona="stella"):
        return "agent1"

    async def fake_url(http, key, agent):
        return "wss://fake"

    async def fake_bridge(url, audio, stop, *, max_seconds, **kw):
        assert len(phone.pages()) == 2 and await phone.in_call()
        return "агент закончил разговор"

    monkeypatch.setattr(caller, "ensure_agent", fake_agent)
    monkeypatch.setattr(caller, "signed_url", fake_url)
    monkeypatch.setattr(caller, "bridge", fake_bridge)
    await page.evaluate("ring()")
    await c.tick()
    assert await page.evaluate("!!window.ended")  # трубку положил в окне звонка
    assert c.calls[-1]["result"] == "агент закончил разговор"


async def test_evolution_stops_rejecting_calls(brain):
    seen = []

    async def set_call_reject(reject):
        seen.append(reject)

    brain.evo.set_call_reject = set_call_reject
    await brain.apply_call_setting(True)
    await brain.apply_call_setting(False)
    assert seen == [False, True]  # звонки берёт служба — Evolution не сбрасывает; выключили — снова сбрасывает


def test_calls_enabled_from_compose_profiles(monkeypatch):
    from bot.config import Settings

    monkeypatch.delenv("CALLS_ENABLED", raising=False)
    monkeypatch.setenv("COMPOSE_PROFILES", "panel,calls")
    assert Settings().calls_enabled
    monkeypatch.setenv("COMPOSE_PROFILES", "panel")
    assert not Settings().calls_enabled


async def test_bridge_hangs_up_on_silence():
    ws = FakeWS([{"type": "conversation_initiation_metadata", "conversation_initiation_metadata_event":
                  {"agent_output_audio_format": "pcm_16000", "user_input_audio_format": "pcm_16000"}}]
                + [{"type": "ping", "ping_event": {"event_id": i}} for i in range(200)])

    class Quiet(FakeAudio):
        async def record(self, rate):
            p = FakeProc()
            for _ in range(5):
                p.stdout.feed_data(b"\x00\x00" * (caller.CHUNK // 2))
            return p

    reason = await caller.bridge("wss://x", Quiet(), asyncio.Event(), max_seconds=30,
                                 connect=lambda *a, **k: ws, silence_seconds=0.3)
    assert reason.startswith("тишина")


async def test_agent_created_with_fallback_voice(tmp_path):
    import httpx

    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        if body["conversation_config"]["tts"]["voice_id"] != caller.FALLBACK_VOICE:
            return httpx.Response(400, json={"detail": {"code": "voice_not_found"}})
        return httpx.Response(200, json={"agent_id": "ag1"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await caller.ensure_agent(http, "k", Path(tmp_path)) == "ag1"
        assert await caller.ensure_agent(http, "k", Path(tmp_path)) == "ag1"  # второй раз — из файла
    saved = json.loads((Path(tmp_path) / "agent.json").read_text())
    assert len(bodies) == 2 and saved["stella"]["id"] == "ag1"


async def test_mark_agent_for_calls(tmp_path):
    import httpx

    bodies = []

    def handler(req):
        body = json.loads(req.content)
        bodies.append(body)
        return httpx.Response(200, json={"agent_id": "ag-" + str(len(bodies))})

    assert caller.call_persona(Path(tmp_path)) == "stella"
    (Path(tmp_path) / "persona.json").write_text(json.dumps({"persona": "mark"}))
    assert caller.call_persona(Path(tmp_path)) == "mark"
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        mark = await caller.ensure_agent(http, "k", Path(tmp_path), "mark")
        stella = await caller.ensure_agent(http, "k", Path(tmp_path), "stella")
    assert mark != stella
    assert bodies[0]["conversation_config"]["agent"]["first_message"] == "алло, марк слушает"
    assert bodies[1]["conversation_config"]["tts"]["voice_id"] == "OowtKaZH9N7iuGbsd00l"


def test_group_call_buttons_match():
    import re

    assert re.match(caller.ACCEPT, "Join", re.I) and re.match(caller.ACCEPT, "Присоединиться", re.I)
    assert re.match(caller.DECLINE, "Ignore", re.I) and not re.match(caller.ACCEPT, "Reply", re.I)


def test_failed_attempts_do_not_eat_daily_limit(tmp_path):
    import time as _t

    c = caller.Caller(Path(tmp_path), max_per_day=2)
    day = _t.strftime("%Y-%m-%d")
    c.calls = [{"day": day, "result": "не получилось взять трубку"}] * 50 + [{"day": day, "connected": True}]
    assert c.today_calls() == 1  # 50 неудачных попыток — не в счёт


def test_room_actions_from_words():
    assert caller.room_action("покажи свою комнату") == "tour"
    assert caller.room_action("а где твой пингвин?") == "penguin"
    assert caller.room_action("упади со стула") == "fall"
    assert caller.room_action("ну как дела") is None


async def test_owner_sends_vrm_model(brain):
    from pathlib import Path

    from .conftest import OWNER, settle, upsert

    owner = f"{OWNER}@s.whatsapp.net"
    brain.evo.media = b"glTF" + b"\x00" * 100
    msg = {"documentMessage": {"fileName": "stella.vrm", "mimetype": "application/octet-stream"}}
    await brain.handle_payload(upsert(chat=owner, sender=owner, message=msg, message_type="documentMessage"))
    await settle(brain)
    saved = Path(brain.s.data_dir) / "caller" / "stella.vrm"
    assert saved.read_bytes().startswith(b"glTF")
    assert any("модель сохранила" in (m.get("text") or "") for m in brain.evo.sent)
    assert not brain.llm.calls  # модель не зовём


async def test_stranger_vrm_is_not_saved(brain):
    from pathlib import Path

    from .conftest import VASYA, settle, upsert

    brain.evo.media = b"glTF" + b"\x00" * 100
    brain.llm.queue = ["ок"]
    msg = {"documentMessage": {"fileName": "x.vrm"}}
    await brain.handle_payload(upsert(chat=VASYA, sender=VASYA, message=msg, message_type="documentMessage"))
    await settle(brain)
    assert not (Path(brain.s.data_dir) / "caller" / "stella.vrm").exists()


async def test_video_call_is_always_stella_and_room_reacts(page, tmp_path, monkeypatch):
    await page.set_content(FAKE_WA.replace("window.accepted = true;", """window.accepted = true;
  window.__stellaVideo = true;
  window.acts = [];
  window.__stella = {act: (n) => { window.acts.push(n); return true; }};"""))
    (Path(tmp_path) / "persona.json").write_text(json.dumps({"persona": "mark"}))  # в голосовых — Марк
    phone = caller.Phone(page, page.ctx)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = phone
    asked = []

    async def fake_agent(http, key, data_dir, persona="stella"):
        asked.append(persona)
        return "a"

    async def fake_url(http, key, agent):
        return "wss://fake"

    async def fake_bridge(url, audio, stop, *, max_seconds, on_text=None, **kw):
        await on_text("user", "покажи комнату")
        await on_text("agent", "смотри, вот мой пингвин")
        return "агент закончил разговор"

    monkeypatch.setattr(caller, "ensure_agent", fake_agent)
    monkeypatch.setattr(caller, "signed_url", fake_url)
    monkeypatch.setattr(caller, "bridge", fake_bridge)
    await page.evaluate("ring()")
    await c.tick()
    assert asked == ["stella"]  # на видео — всегда Стелла, даже если в голосовых выбран Марк
    assert await page.evaluate("window.acts") == ["greet", "tour", "penguin"]


async def test_new_key_means_new_agent(tmp_path):
    import httpx

    n = {"created": 0}

    def handler(req):
        n["created"] += 1
        return httpx.Response(200, json={"agent_id": f"ag{n['created']}"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        assert await caller.ensure_agent(http, "old-key", Path(tmp_path)) == "ag1"
        assert await caller.ensure_agent(http, "old-key", Path(tmp_path)) == "ag1"
        assert await caller.ensure_agent(http, "new-key", Path(tmp_path)) == "ag2"  # другой аккаунт ElevenLabs
        caller.forget_agent(Path(tmp_path), "stella")
        assert await caller.ensure_agent(http, "new-key", Path(tmp_path)) == "ag3"


FAKE_TG = """<html><body>
<div id="LeftColumn"><div class="chat-list">чаты</div></div>
<div id="call"></div>
<script>
function ring() {
  document.getElementById('call').innerHTML =
    '<div class="PhoneCallButton"><button class="decline"><i></i></button><div class="button-text">Decline</div></div>' +
    '<div class="PhoneCallButton"><button class="accept" onclick="answer()"><i></i></button><div class="button-text">Accept</div></div>';
}
function answer() {
  window.accepted = true;
  document.getElementById('call').innerHTML =
    '<div class="PhoneCallButton"><button onclick="window.ended=true;this.parentElement.remove()"><i></i></button>' +
    '<div class="button-text">End Call</div></div>';
}
</script>
</body></html>"""


async def test_telegram_buttons_with_labels_beside(page, tmp_path):
    await page.set_content(FAKE_TG)
    phone = caller.Phone(page, app="telegram")
    assert await phone.ready() and not await phone.ringing()
    await page.evaluate("ring()")
    assert await phone.ringing()
    await phone.click(caller.ACCEPT)
    assert await page.evaluate("window.accepted") and await phone.in_call()
    await phone.click(caller.END)
    assert await page.evaluate("window.ended")


async def test_telegram_password_screen(page, tmp_path):
    await page.set_content('<form><input id="sign-in-password" type="password"></form>'
                           '<script>document.querySelector("form").onsubmit=e=>{e.preventDefault();'
                           'window.pw=document.querySelector("input").value}</script>')
    phone = caller.Phone(page, app="telegram")
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = phone
    await c.tick()
    assert c.state == "need_password"
    await phone.type_password("secret")
    assert await page.evaluate("window.pw") == "secret"


def tg_search_page(chat_html: str) -> str:
    """Telegram Web в миниатюре: поле поиска, результат «@ник, last seen», по клику открывается чат."""
    return ('<div id="LeftColumn"><input id="telegram-search-input" type="text" oninput="show()">'
            '<div class="chat-list" id="res"></div></div><div id="hdr"></div><script>'
            'function show(){document.getElementById("res").innerHTML='
            '\'<div class="ListItem" onclick="openChat()"><div>Вася</div><div>@vasya_pupkin, last seen</div></div>\'}'
            'function openChat(){document.getElementById("hdr").innerHTML=' + repr(chat_html) + '}</script>')


async def test_telegram_prank_dials_by_nick(page, tmp_path):
    await page.set_content(tg_search_page('<button aria-label="Call" onclick="window.called=true">c</button>'))
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, app="telegram")
    assert await c._dial_telegram("@vasya_pupkin") is None and await page.evaluate("window.called")
    assert await c._dial_telegram("@x;alert(1)") == "странный ник Telegram"


async def test_telegram_call_hidden_in_more_menu(page, tmp_path):
    await page.set_content(tg_search_page(
        '<div id="m"></div><button aria-label="More actions" onclick="document.getElementById(&quot;m&quot;)'
        '.innerHTML=&quot;<div role=button onclick=window.called=true>Call</div>&quot;">⋮</button>'))
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, app="telegram")
    assert await c._dial_telegram("vasya_pupkin") is None and await page.evaluate("window.called")


async def test_telegram_prank_finds_nick_through_search(page, tmp_path, monkeypatch):
    # ссылка чат не открыла — ищем через поиск и жмём только результат с «@ник» (подсветка дробит текст)
    await page.set_content(
        '<div id="LeftColumn"><input id="telegram-search-input" type="text" oninput="show(this.value)">'
        '<div class="chat-list" id="res"></div></div><div id="hdr"></div><script>'
        'function show(v){document.getElementById("res").innerHTML='
        '\'<div class="ListItem" onclick="window.wrong=true"><div>Вася Другой</div><div>@vasya_pupkin2, last seen</div></div>\'+'
        '\'<div class="ListItem" onclick="openChat()"><div>Вася</div><div><span>@<span>vasya</span>_pupkin</span>, last seen Dec 17</div></div>\'}'
        'function openChat(){document.getElementById("hdr").innerHTML='
        '\'<button aria-label="Call" onclick="window.called=true">c</button>\'}</script>')

    async def no_goto(*a, **kw):
        pass

    monkeypatch.setattr(page, "goto", no_goto)
    monkeypatch.setattr(page, "reload", no_goto)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(caller.asyncio, "sleep", lambda s: real_sleep(0))
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, app="telegram")
    assert await c._dial_telegram("@Vasya_Pupkin") is None
    assert await page.evaluate("window.called") and not await page.evaluate("window.wrong")


async def test_telegram_search_skips_hidden_copy(page, tmp_path):
    # Telegram держит невидимую копию списка за краем экрана — жать надо видимый результат
    await page.set_content(
        '<div id="LeftColumn"><input id="telegram-search-input" type="text">'
        '<div class="ListItem" style="position:absolute;left:-3000px" onclick="window.wrong=true">'
        '<div>@vasya_pupkin, last seen</div></div>'
        '<div class="ListItem" onclick="window.ok=true"><div>@vasya_pupkin, last seen</div></div></div>')
    phone = caller.Phone(page, app="telegram")
    assert await phone.search_open("vasya_pupkin")
    assert await page.evaluate("window.ok") and not await page.evaluate("window.wrong")


TG_CONTACTS = """<div id="LeftColumn"><input id="telegram-search-input" type="text" oninput="show()">
<div id="res"></div></div><div id="MiddleColumn"></div><div id="right"></div><script>
const people = {'Наталия': 'other_girl', 'Наташа': 'tusichka_live'};
function show() {
  document.getElementById('res').innerHTML = Object.keys(people).map(n =>
    '<div class="ListItem"><div class="ListItem-button" onclick="openChat(\\'' + n + '\\')">' + n +
    ' last seen recently</div></div>').join('');
}
function openChat(n) {
  document.getElementById('right').innerHTML = '';
  document.getElementById('MiddleColumn').innerHTML =
    '<div class="MiddleHeader"><div class="ChatInfo" onclick="profile(\\'' + n + '\\')">' + n + '</div>' +
    '<button aria-label="Call" onclick="window.called=\\'' + n + '\\'">c</button></div>';
}
function profile(n) { document.getElementById('right').innerText = 'Username\\n' + people[n]; }
</script>"""


async def test_telegram_prank_contact_without_nick_in_results(page, tmp_path):
    # человек уже в чатах: в поиске только имя, без @ника — открываем по очереди и сверяем ник в профиле
    await page.set_content(TG_CONTACTS)
    c = caller.Caller(Path(tmp_path), key="k")
    c.phone = caller.Phone(page, app="telegram")
    assert await c._dial_telegram("@Tusichka_live") is None
    assert await page.evaluate("window.called") == "Наташа"
