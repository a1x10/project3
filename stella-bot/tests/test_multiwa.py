import asyncio
import random

import pytest

from bot import multiwa
from bot.brain import Brain
from bot.db import DB
from bot.multiwa import MultiEvolution, use

from .conftest import BOT, VASYA, FakeEvolution, FakeLLM, nosleep, settle, upsert


def fake_multi(*extra):
    made = {}

    def factory(url, key, name):
        made[name] = FakeEvolution()
        made[name].name = name
        return made[name]

    return MultiEvolution("http://evo", "k", "stella", list(extra), factory=factory), made


async def test_routes_to_current_number():
    wa, made = fake_multi("stella2")

    async def as_number(name):
        use(name)
        return await wa.send_text("777@s.whatsapp.net", "привет")

    await asyncio.create_task(as_number("stella2"))
    await asyncio.create_task(as_number("stella"))
    assert [m["text"] for m in made["stella2"].sent] == ["привет"]
    assert [m["text"] for m in made["stella"].sent] == ["привет"]
    assert wa.next_name() == "stella3" and wa.extras() == ["stella2"]


async def test_own_jids_from_all_numbers():
    wa, made = fake_multi("stella2")
    made["stella"].me = ["1@s.whatsapp.net"]
    made["stella2"].me = ["2@s.whatsapp.net"]
    assert sorted(await wa.own_jids()) == ["1@s.whatsapp.net", "2@s.whatsapp.net"]


@pytest.fixture
async def multi_brain(settings):
    wa, made = fake_multi("stella2")
    b = Brain(settings, DB(settings.database_url), wa, FakeLLM(), rng=random.Random(1), sleep=nosleep)
    b.ambient_quiet = (0.0, 0.0)
    await b.start()
    await b.add_bot_jid(BOT)
    yield b, made
    await settle(b)
    await b.db.close()


async def test_reply_goes_from_the_number_it_came_to(multi_brain):
    brain, made = multi_brain
    brain.llm.queue = ["привет с второго номера"]
    payload = upsert("стелла привет", chat=VASYA, sender=VASYA)
    payload["instance"] = "stella2"
    await asyncio.create_task(brain.handle_payload(payload))
    await settle(brain)
    assert any("второго номера" in (m.get("text") or "") for m in made["stella2"].sent)
    assert not [m for m in made["stella"].sent if m["type"] == "text"]
    chat = await brain.db.get_chat_by_jid("stella2", VASYA)
    assert chat is not None and chat["instance"] == "stella2"


async def test_same_message_on_two_numbers_answered_once(multi_brain):
    brain, made = multi_brain
    brain.llm.queue = ["один ответ", "второй ответ"]
    for inst in ("stella", "stella2"):
        p = upsert("стелла привет", chat=VASYA, sender=VASYA, msg_id="SAME1")
        p["instance"] = inst
        await asyncio.create_task(brain.handle_payload(p))
    await settle(brain)
    texts = [m["text"] for e in made.values() for m in e.sent if m["type"] == "text"]
    assert texts == ["один ответ"]


async def test_numbers_saved_and_loaded(multi_brain, settings):
    brain, made = multi_brain
    brain.wa_numbers().add("stella3")
    await brain.save_wa_numbers()
    wa2, _ = fake_multi()
    b2 = Brain(settings, brain.db, wa2, FakeLLM(), rng=random.Random(1), sleep=nosleep)
    await b2.load_wa_numbers()
    assert wa2.names() == ["stella", "stella2", "stella3"]
    assert multiwa.multi(b2.evo) is wa2


async def test_panel_add_list_remove_numbers(multi_brain):
    import httpx

    from bot.admin import AdminAuth
    from bot.main import create_app

    from .test_admin import ORIGIN, P1, P2, auth, login

    brain, made = multi_brain
    brain.s.panel_password_1, brain.s.panel_password_2 = P1, P2
    brain.s.panel_origins = [ORIGIN]
    brain.admin = AdminAuth(brain.s)
    app = create_app(brain.s, brain=brain)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://bot") as panel:
            h = auth((await login(panel)).json()["token"])
            r = await panel.get("/admin/api/whatsapp", headers=h)
            assert [n["instance"] for n in r.json()["numbers"]] == ["stella", "stella2"]
            r = await panel.post("/admin/api/whatsapp/add", headers=h)
            assert r.status_code == 200 and r.json()["instance"] == "stella3"
            r = await panel.get("/admin/api/whatsapp", headers=h)
            assert [n["instance"] for n in r.json()["numbers"]] == ["stella", "stella2", "stella3"]
            r = await panel.delete("/admin/api/whatsapp/stella2", headers=h)
            assert r.status_code == 200
            r = await panel.delete("/admin/api/whatsapp/stella", headers=h)
            assert r.status_code == 404  # основной номер так не удалить
            r = await panel.get("/admin/api/whatsapp", headers=h)
            assert [n["instance"] for n in r.json()["numbers"]] == ["stella", "stella3"]


async def test_number_added_outside_panel_is_learned(multi_brain):
    """Номер подключили в консоли (bot.setup --instance stella3), в панели его нет — бот узнаёт его по вебхуку."""
    brain, made = multi_brain
    brain.llm.queue = ["ответ с третьего"]
    payload = upsert("стелла привет", chat=VASYA, sender=VASYA)
    payload["instance"] = "stella3"
    await asyncio.create_task(brain.handle_payload(payload))
    await settle(brain)
    assert "stella3" in brain.wa_numbers().extras()
    assert any("третьего" in (m.get("text") or "") for m in made["stella3"].sent)
    assert not [m for m in made["stella"].sent if m["type"] == "text"]
    row = await brain.db.kv_get(multiwa.KV)
    assert "stella3" in row[0]


def test_extra_name():
    assert multiwa.is_extra_name("stella", "stella2")
    assert not multiwa.is_extra_name("stella", "stella")
    assert not multiwa.is_extra_name("stella", "evil")
    assert not multiwa.is_extra_name("stella", "stella1")
