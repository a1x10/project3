import json
import random

import httpx
import pytest

from bot.brain import Brain
from bot.db import DB
from bot.evolution import Evolution

from .conftest import FakeLLM, make_settings, nosleep


def mock_evolution(fetch_mode: str):
    """Evolution, где инстанса ещё нет: fetchInstances отдаёт 404 или пустой список."""
    state = {"created": False, "webhook": None, "calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        state["calls"].append(f"{request.method} {request.url.path}")
        assert request.headers["apikey"] == "k"
        if request.url.path == "/instance/fetchInstances":
            if state["created"]:
                return httpx.Response(200, json=[{"name": "stella", "connectionStatus": "close", "ownerJid": None},
                                                 {"name": "other", "ownerJid": "70000000000@s.whatsapp.net"}])
            if fetch_mode == "404":
                return httpx.Response(404, json={"status": 404, "error": "Not Found",
                                                 "response": {"message": ['Instance "stella" not found']}})
            return httpx.Response(200, json=[])
        if request.url.path == "/instance/create":
            body = json.loads(request.content)
            assert body["instanceName"] == "stella" and body["integration"] == "WHATSAPP-BAILEYS"
            state["created"] = True
            return httpx.Response(201, json={"instance": {"instanceName": "stella"}})
        if request.url.path == "/webhook/set/stella":
            state["webhook"] = json.loads(request.content)["webhook"]
            return httpx.Response(201, json={})
        return httpx.Response(404, json={})

    client = httpx.AsyncClient(base_url="http://evo", transport=httpx.MockTransport(handler),
                               headers={"apikey": "k"})
    return Evolution("http://evo", "k", "stella", client=client), state


@pytest.mark.parametrize("fetch_mode", ["404", "empty"])
async def test_ensure_instance_creates_missing_instance(tmp_path, fetch_mode):
    evo, state = mock_evolution(fetch_mode)
    s = make_settings(tmp_path)
    brain = Brain(s, DB(s.database_url), evo, FakeLLM(), rng=random.Random(1), sleep=nosleep)
    await brain.db.init()
    await brain.ensure_instance()
    assert state["created"] is True
    assert state["webhook"]["url"] == s.webhook_url
    assert state["webhook"]["headers"] == {"x-webhook-secret": "s3cret"}
    assert brain.connection_state == "close"
    assert "70000000000@s.whatsapp.net" not in brain.bot.jids  # чужой инстанс не считается ботом
    await brain.db.close()
    await evo.close()


def _pair_server(st, codes, open_after_polls):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "DELETE":
            st["deleted"].append(path)
            return httpx.Response(200, json={})
        if path == "/instance/create":
            st["created_with"] = json.loads(request.content).get("number")
            return httpx.Response(201, json={})
        if path == "/webhook/set/stella":
            st["webhook"] = True
            return httpx.Response(201, json={})
        if path == "/instance/connectionState/stella":
            st["polls"] += 1
            state = "open" if st["polls"] > open_after_polls else "connecting"
            return httpx.Response(200, json={"instance": {"instanceName": "stella", "state": state}})
        if path == "/instance/connect/stella":
            code = codes[min(st["connects"], len(codes) - 1)]
            st["connects"] += 1
            return httpx.Response(200, json={"pairingCode": code, "code": "qr", "count": st["connects"]})
        return httpx.Response(404, json={})
    return handler


async def test_pair_by_number_asks_code_once_and_waits():
    from bot.setup import pair_by_number

    st = {"created_with": None, "deleted": [], "connects": 0, "webhook": False, "polls": 0}
    client = httpx.AsyncClient(base_url="http://evo",
                               transport=httpx.MockTransport(_pair_server(st, [None, "ABCD1234", "ZZZZ0000"], 10)))
    evo = Evolution("http://evo", "k", "stella", client=client)
    printed = []
    ok = await pair_by_number(evo, "77077568480", "http://bot:8000/webhook", "s", out=printed.append, sleep=nosleep)
    await evo.close()
    text = "\n".join(printed)
    assert ok
    assert st["created_with"] == "77077568480" and st["webhook"]
    assert st["deleted"] == ["/instance/logout/stella", "/instance/delete/stella"]
    # пока человек вводит код, сервер не дёргает /instance/connect (это обрывало привязку)
    assert st["connects"] == 2 and "ABCD-1234" in text and "ZZZZ" not in text
    assert "подключён" in text and "Ctrl+C" in text


async def test_pair_by_number_new_code_after_it_expires():
    from bot.setup import CODE_TTL, pair_by_number

    st = {"created_with": None, "deleted": [], "connects": 0, "webhook": False, "polls": 0}
    polls_for_two_codes = int(CODE_TTL / 3) + 3
    client = httpx.AsyncClient(base_url="http://evo", transport=httpx.MockTransport(
        _pair_server(st, ["ABCD1234", "WXYZ9876"], polls_for_two_codes)))
    evo = Evolution("http://evo", "k", "stella", client=client)
    printed = []
    ok = await pair_by_number(evo, "77077568480", "u", "s", out=printed.append, sleep=nosleep)
    await evo.close()
    text = "\n".join(printed)
    assert ok and st["connects"] == 2 and "ABCD-1234" in text and "WXYZ-9876" in text


def test_console_qr_matches_original():
    import io

    from PIL import Image, ImageDraw

    from bot.setup import qr_to_text

    # «QR» из модулей: 21x21, рамка как у шлюза; проверяем, что текст повторяет модули один в один
    n, box, border = 21, 6, 4
    cells = [[(x * 7 + y * 3) % 5 < 2 for x in range(n)] for y in range(n)]
    for oy, ox in ((0, 0), (0, n - 7), (n - 7, 0)):  # три «глазка» 7x7
        for y in range(7):
            for x in range(7):
                cells[oy + y][ox + x] = y in (0, 6) or x in (0, 6) or (2 <= y <= 4 and 2 <= x <= 4)
    side = (n + border * 2) * box
    img = Image.new("L", (side, side), 255)
    d = ImageDraw.Draw(img)
    for y in range(n):
        for x in range(n):
            if cells[y][x]:
                x0, y0 = (x + border) * box, (y + border) * box
                d.rectangle([x0, y0, x0 + box - 1, y0 + box - 1], fill=0)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    rows = qr_to_text(buf.getvalue()).split("\n")
    back = []
    for r in rows:
        back.append([ch not in "█▀" for ch in r])
        back.append([ch not in "█▄" for ch in r])
    got = [row[4:4 + n] for row in back[4:4 + n]]
    assert got == cells
    assert all(not v for v in back[0]) and all(not v for v in back[3])  # светлая рамка 4 модуля
