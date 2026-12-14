import json
from pathlib import Path

import httpx
import pytest

from bot import guard as guard_mod
from bot.brain import Brain
from bot.main import create_app

from .conftest import OWNER, settle, upsert

CODE = "supersecret42"


@pytest.fixture
async def site(brain, monkeypatch):
    brain.s.prank_site_code = CODE
    brain.s.owner_phone = OWNER
    brain.connection_state = "open"  # WhatsApp на связи — сообщения владельцу уходят сразу

    async def wait_long(_s):  # 2 минуты на «это я» в этих тестах не истекают
        import asyncio

        await asyncio.sleep(3600)

    brain.guard.sleep = wait_long

    async def alive(url):
        return True

    monkeypatch.setattr(Brain, "_line_alive", staticmethod(alive))
    app = create_app(brain.s, brain=brain)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://bot") as client:
            yield client
    for task in brain.guard.waiters.values():
        task.cancel()


async def test_page_is_served(site):
    r = await site.get("/prank/")
    assert r.status_code == 200 and "Пранк-пульт" in r.text


async def test_login_call_and_guard(site, brain):
    assert (await site.get("/prank/api/lines")).status_code == 401  # без входа — нельзя
    r = await site.post("/prank/api/login", json={"code": "wrong"})
    assert r.status_code == 401
    r = await site.post("/prank/api/login", json={"code": CODE, "device": "dev1"})
    assert r.status_code == 200
    h = {"Authorization": "Bearer " + r.json()["token"]}
    await settle(brain)
    assert any("НОВОГО устройства" in (m.get("text") or "") for m in brain.evo.sent)  # «это ты?»
    assert brain.guard.pending
    r = await site.post("/prank/api/call", headers=h,
                        json={"line": "prankline2", "number": "+7 701 123 45 67", "audio": "data:audio/ogg;base64,T2dnUw=="})
    assert r.status_code == 200
    job = json.loads((Path(brain.s.data_dir) / "prankline2" / "prank" / "job.json").read_text())
    assert job["number"] == "77011234567" and job["chat_id"]
    r = await site.post("/prank/api/call", headers=h,
                        json={"line": "prankline2", "number": "77011234567", "audio": "data:audio/ogg;base64,T2dnUw=="})
    assert r.status_code == 409  # на линии уже звонок


async def test_owner_confirms_new_login(site, brain):
    await site.post("/prank/api/login", json={"code": CODE, "device": "dev1"})
    await settle(brain)
    owner = f"{OWNER}@s.whatsapp.net"
    await brain.handle_payload(upsert("это я", chat=owner, sender=owner))
    await settle(brain)
    assert not brain.guard.pending
    assert any("запомнила устройство" in (m.get("text") or "") for m in brain.evo.sent)
    assert len(await brain.guard.trusted()) == 1


async def test_unconfirmed_login_calls_owner_with_alarm(brain, monkeypatch):
    async def alive(url):
        return url.endswith("prankline:8090") or "prankline" in url

    monkeypatch.setattr(Brain, "_line_alive", staticmethod(alive))
    brain.s.owner_phone = OWNER
    await brain.guard.on_login("сайт пранков", "devX", "9.9.9.9", "Firefox")
    await brain.guard.waiters["devX"]  # sleep в тестах мгновенный — 2 минуты «прошли»
    folder = Path(brain.s.data_dir) / "prankline" / "prank"
    job = json.loads((folder / "job.json").read_text())
    assert job["alarm"] is True and job["number"] == OWNER
    assert (folder / job["audio"]).read_bytes()[:3] in (b"ID3", b"\xff\xfb", b"\xff\xf3") or (folder / job["audio"]).stat().st_size > 1000


async def test_bruteforce_locks_and_alarms(site, brain):
    for _ in range(5):
        await site.post("/prank/api/login", json={"code": "nope"})
    r = await site.post("/prank/api/login", json={"code": CODE})
    assert r.status_code == 429  # заблокировано даже с верным кодом
    await settle(brain)
    assert any("подбирает код" in (m.get("text") or "") for m in brain.evo.sent)


async def test_site_off_without_code(brain):
    brain.s.prank_site_code = ""
    app = create_app(brain.s, brain=brain)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://bot") as c:
            r = await c.post("/prank/api/login", json={"code": ""})
    assert r.status_code == 503
