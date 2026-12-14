from .test_admin import auth, login, panel, fast_login  # noqa: F401 — фикстуры панели


async def test_panel_gives_qr_when_disconnected(panel, brain):  # noqa: F811
    h = auth((await login(panel)).json()["token"])
    evo = brain.evo
    calls = []

    async def state():
        return "close"

    async def connect(number=None):
        calls.append("connect")
        return {"base64": "data:image/png;base64,QUJD"}

    async def delete_instance():
        calls.append("delete")

    async def create_instance():
        calls.append("create")

    evo.connection_state, evo.connect, evo.delete_instance, evo.create_instance = state, connect, delete_instance, create_instance
    r = await panel.get("/admin/api/whatsapp", headers=h)
    assert r.json()["state"] == "close"
    r = await panel.post("/admin/api/whatsapp/qr", json={"fresh": True}, headers=h)
    assert r.status_code == 200 and r.json()["qr"].startswith("data:image/png;base64,")
    assert calls == ["delete", "create", "connect"]  # свежий вход: старое подключение — заново
    calls.clear()
    r = await panel.post("/admin/api/whatsapp/qr", json={"fresh": False}, headers=h)
    assert calls == ["connect"]  # просто обновить QR — без пересоздания


async def test_panel_no_qr_when_connected(panel, brain):  # noqa: F811
    h = auth((await login(panel)).json()["token"])
    r = await panel.post("/admin/api/whatsapp/qr", json={"fresh": True}, headers=h)
    assert r.json()["state"] == "open" and "qr" not in r.json()


async def test_whatsapp_qr_needs_login(panel):  # noqa: F811
    r = await panel.post("/admin/api/whatsapp/qr", json={"fresh": True})
    assert r.status_code == 401


async def test_panel_routes_prank_line(panel, brain, monkeypatch):  # noqa: F811
    import httpx

    h = auth((await login(panel)).json()["token"])
    seen = []
    real = httpx.AsyncClient.request

    async def fake_request(self, method, url, **kw):
        if ":8090" not in str(url):  # запросы самого теста к панели — как есть
            return await real(self, method, url, **kw)
        seen.append(str(url))
        return httpx.Response(200, json={"state": "need_qr", "qr": ""}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    try:
        await panel.get("/admin/api/calls?line=prankline", headers=h)
        await panel.get("/admin/api/calls", headers=h)
    finally:
        monkeypatch.setattr(httpx.AsyncClient, "request", real)
    assert seen[0].startswith(brain.s.prank_caller_url) and seen[1].startswith(brain.s.caller_url)
