"""Сайт пранков (/prank/): 3 линии-номера, выбрать линию, номер, аудио — «Позвонить».

Вход — по коду PRANK_SITE_CODE из .env (знает только владелец). Новое устройство — охрана (bot/guard.py):
Стелла спрашивает владельца «это ты?», не ответил за 2 минуты — звонок ему с тревогой. 5 неверных кодов подряд —
блокировка адреса на 15 минут и тревожный звонок. Итоги пранков и записи разговоров приходят владельцу в личку.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import secrets
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Header, HTTPException, Request

log = logging.getLogger("stella.prank_site")

LINES = ("prankline", "prankline2", "prankline3")
SESSION_SECONDS = 12 * 3600
MAX_FAILS = 5
LOCK_SECONDS = 15 * 60
MAX_AUDIO = 12 * 1024 * 1024


class PrankSite:
    def __init__(self) -> None:
        self.sessions: dict[str, float] = {}
        self.fails: dict[str, list[float]] = {}
        self.locked: dict[str, float] = {}

    def check(self, authorization: str | None) -> None:
        token = (authorization or "").removeprefix("Bearer ").strip()
        exp = self.sessions.get(token)
        if not token or exp is None or exp < time.time():
            self.sessions.pop(token, None)
            raise HTTPException(401, detail="войди заново")


def _ip(request: Request) -> str:
    return request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")


def build_router(get_brain: Any) -> APIRouter:
    site = PrankSite()
    router = APIRouter(prefix="/prank/api")

    def line_url(brain: Any, line: str) -> str:
        return f"http://{line}:8090" if line != "prankline" else brain.s.prank_caller_url

    @router.post("/login")
    async def login(request: Request, body: dict[str, Any]) -> dict[str, Any]:
        from .guard import device_key

        brain = get_brain(request)
        code = str(getattr(brain.s, "prank_site_code", "") or "")
        if len(code) < 6:
            raise HTTPException(503, detail="сайт выключен: задай PRANK_SITE_CODE (6+ символов) в .env")
        ip = _ip(request)
        if site.locked.get(ip, 0) > time.time():
            raise HTTPException(429, detail="слишком много неверных кодов — подожди 15 минут")
        if not hmac.compare_digest(str(body.get("code") or "").strip(), code):
            fails = [t for t in site.fails.get(ip, []) if time.time() - t < LOCK_SECONDS] + [time.time()]
            site.fails[ip] = fails
            log.warning("сайт пранков: неверный код (%s), попыток %d", ip, len(fails))
            if len(fails) >= MAX_FAILS:
                site.locked[ip] = time.time() + LOCK_SECONDS
                site.fails.pop(ip, None)
                brain.spawn(brain.guard.on_bruteforce("сайту пранков", ip))
            raise HTTPException(401, detail="неверный код")
        site.fails.pop(ip, None)
        token = secrets.token_urlsafe(32)
        site.sessions[token] = time.time() + SESSION_SECONDS
        agent = request.headers.get("user-agent", "")
        device = device_key("prank", str(body.get("device") or ""), agent)
        log.warning("сайт пранков: вход (%s)", ip)
        brain.spawn(brain.guard.on_login("сайт пранков", device, ip, agent))
        return {"token": token}

    @router.post("/logout")
    async def logout(authorization: str | None = Header(None)) -> dict[str, Any]:
        site.sessions.pop((authorization or "").removeprefix("Bearer ").strip(), None)
        return {"ok": True}

    @router.get("/lines")
    async def lines(request: Request, authorization: str | None = Header(None)) -> dict[str, Any]:
        site.check(authorization)
        brain = get_brain(request)
        headers = {"X-Caller-Token": brain.s.webhook_secret} if brain.s.webhook_secret else {}
        out = []
        async with httpx.AsyncClient(timeout=8) as http:
            for i, line in enumerate(LINES, 1):
                item: dict[str, Any] = {"line": line, "title": f"Линия {i}", "state": "not_running"}
                try:
                    resp = await http.get(line_url(brain, line) + "/status", headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        item.update({k: data.get(k) for k in ("state", "detail", "qr", "recent")})
                except httpx.HTTPError:
                    pass
                out.append(item)
        return {"lines": out}

    @router.post("/call")
    async def call(request: Request, body: dict[str, Any], authorization: str | None = Header(None)) -> dict[str, Any]:
        site.check(authorization)
        brain = get_brain(request)
        line = str(body.get("line") or "")
        if line not in LINES:
            raise HTTPException(400, detail="выбери линию")
        number = "".join(ch for ch in str(body.get("number") or "") if ch.isdigit())
        if not 10 <= len(number) <= 15:
            raise HTTPException(400, detail="номер полностью, с кодом страны: 77011234567")
        try:
            audio = base64.b64decode(str(body.get("audio") or "").split(",", 1)[-1], validate=False)
        except ValueError:
            audio = b""
        if not audio or len(audio) > MAX_AUDIO:
            raise HTTPException(400, detail="загрузи аудио до 12 МБ")
        if not await brain._line_alive(line_url(brain, line)):
            raise HTTPException(409, detail="эта линия не запущена")
        folder = Path(brain.s.data_dir) / line / "prank"
        folder.mkdir(parents=True, exist_ok=True)
        if (folder / "job.json").exists():
            raise HTTPException(409, detail="на этой линии уже идёт звонок — подожди минуту")
        name = f"site_{int(time.time())}.bin"
        (folder / name).write_bytes(audio)
        chat = await brain.owner_chat()
        tmp = folder / "job.json.tmp"
        tmp.write_text(json.dumps({"number": number, "audio": name, "chat_id": chat["id"] if chat else None}))
        tmp.replace(folder / "job.json")
        log.warning("сайт пранков: звонок с %s на …%s", line, number[-4:])
        return {"ok": True}

    return router
