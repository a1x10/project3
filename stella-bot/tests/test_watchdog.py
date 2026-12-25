"""Сторож: замечает мёртвый WhatsApp, просит перезапуск с паузами, не мешает входу по QR."""

import httpx
import pytest

from bot.caller import Caller
from bot.evolution import Evolution, EvolutionError
from bot.watchdog import STALE, Watchdog


class Client:
    def __init__(self, state="open"):
        self.state, self.live, self.owner, self.reason, self.codes = state, True, "77@s.whatsapp.net", None, []

    async def find_own_instance(self):
        return {"ownerJid": self.owner, "disconnectionReasonCode": self.reason}

    async def connection_state(self):
        if self.state == "error":
            raise EvolutionError("нет связи")
        return self.state

    async def alive(self):
        return self.live

    async def connect(self):
        return {"code": self.codes.pop(0) if self.codes else None}


class Wa:
    main = "stella"

    def __init__(self, **clients):
        self.clients = clients

    def names(self):
        return list(self.clients)

    def get(self, name):
        return self.clients[name]


@pytest.fixture
async def dog(brain, tmp_path, monkeypatch):
    now = [1000.0]
    d = Watchdog(brain, tmp_path / "watchdog", clock=lambda: now[0])
    d.dir.mkdir()
    d.now, d.told, d.flag = now, [], d.dir / "restart-evolution"
    d.wa = Wa(stella=Client())
    monkeypatch.setattr(brain, "wa_numbers", lambda: d.wa)

    async def tell(text):
        d.told.append(text)

    async def no_guard():
        pass

    monkeypatch.setattr(brain, "tell_owner", tell)
    monkeypatch.setattr(d, "check_guard", no_guard)

    async def run(seconds, step=45):
        asks = 0
        for _ in range(int(seconds // step)):
            now[0] += step
            await d.tick()
            if d.flag.exists():
                asks += 1
                d.flag.unlink()
        return asks

    d.run = run
    return d


async def test_open_but_dead_is_restarted_then_recovers(dog, brain):
    c = dog.wa.clients["stella"]
    assert await dog.run(300) == 0 and not dog.told and brain.connection_state == "open"
    c.live = False  # «open», но Connection Closed
    assert await dog.run(180) == 1
    assert len(dog.told) == 1 and "отвалился" in dog.told[0] and brain.connection_state == "close"
    c.live = True
    assert await dog.run(90) == 0
    assert "снова на связи" in dog.told[1] and brain.connection_state == "open"


async def test_restarts_get_rarer_and_owner_is_not_spammed(dog):
    dog.wa.clients["stella"].state = "error"
    assert await dog.run(3600) <= 4
    assert len(dog.told) == 1


async def test_short_reconnect_is_left_alone(dog):
    c = dog.wa.clients["stella"]
    c.state = "connecting"
    assert await dog.run(135) == 0
    c.state = "open"
    assert await dog.run(90) == 0 and not dog.told


async def test_logged_out_asks_for_qr_and_never_restarts(dog):
    c = dog.wa.clients["stella"]
    c.state, c.reason = "close", 401
    assert await dog.run(3600) == 0
    assert len(dog.told) == 1 and "QR" in dog.told[0]


async def test_live_qr_on_screen_is_not_interrupted(dog):
    c = dog.wa.clients["stella"]
    c.state, c.codes = "connecting", [f"qr{i}" for i in range(100)]
    assert await dog.run(1800) == 0 and "QR" in dog.told[0]


async def test_number_being_paired_is_ignored(dog):
    c = dog.wa.clients["stella"]
    c.owner, c.state = None, "connecting"
    assert await dog.run(3600) == 0 and not dog.told


async def test_second_number_cannot_restart_forever(dog):
    dog.wa.clients["stella2"] = Client("connecting")
    assert await dog.run(6 * 3600) == 3


async def test_request_is_withdrawn_when_it_recovers(dog):
    c = dog.wa.clients["stella"]
    c.live = False
    for _ in range(4):
        dog.now[0] += 45
        await dog.tick()
    assert dog.flag.exists()
    c.live = True
    await dog.tick()
    assert not dog.flag.exists()


async def test_server_events_are_told_once(dog):
    log = dog.dir / "events.log"
    log.write_text("100|bot: программа зависла — перезапущено\n101|evolution: WhatsApp отвалился — перезапущено\n")
    await dog.run(90)
    assert len(dog.told) == 1 and "bot: программа зависла" in dog.told[0] and "evolution" not in dog.told[0]


async def test_stuck(dog):
    await dog.tick()
    assert not dog.stuck()
    dog.now[0] += STALE + 1
    assert dog.stuck()


async def test_alive_probe():
    def evo(status, text):
        http = httpx.AsyncClient(base_url="http://e", transport=httpx.MockTransport(
            lambda r: httpx.Response(status, text=text)))
        return Evolution("http://e", "k", "stella", client=http)

    assert await evo(201, '{"presence":"unavailable"}').alive()
    assert not await evo(400, '{"message":["Error: Connection Closed"]}').alive()
    assert await evo(400, '{"message":["requires property"]}').alive()


def test_caller_stuck_but_not_during_a_call(tmp_path):
    c = Caller(tmp_path, key="k")
    assert not c.stuck()
    c.last_tick -= 400
    assert c.stuck()
    c.state = "in_call"
    assert not c.stuck()
