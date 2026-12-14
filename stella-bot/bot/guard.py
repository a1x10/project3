"""Охрана входа: панель Стеллы и сайт пранков.

Вход с нового устройства — Стелла пишет владельцу: «это ты? ответь «это я» за 2 минуты». Не ответил — звонок
владельцу с линии звонков и тревожная запись (bot/static/alarm.mp3 или своя data/alarm.mp3). Подбор кода
(5 неверных подряд) — звонок сразу. Доверенные устройства помнятся (kv «trusted_devices»).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .brain import Brain

log = logging.getLogger("stella.guard")

CONFIRM_SECONDS = 120
TRUSTED_KV = "trusted_devices"
ALARM_GAP = 30 * 60  # тревожный звонок — не чаще раза в 30 минут
ALARM_FILE = Path(__file__).parent / "static" / "alarm.mp3"
LINES = ("prankline", "prankline2", "prankline3", "caller")  # с какой линии звонить (первая живая)
CONFIRM_WORDS = ("это я", "это я)", "я", "да это я", "все ок", "всё ок", "свои")


def device_key(*parts: str) -> str:
    return hashlib.sha256("|".join(p or "" for p in parts).encode()).hexdigest()[:20]


class LoginGuard:
    def __init__(self, brain: "Brain"):
        self.brain = brain
        self.pending: dict[str, dict[str, Any]] = {}
        self._last_alarm = -1e9
        self.sleep = None  # тесты подменяют ожидание «это я»
        self.waiters: dict[str, asyncio.Task] = {}  # ожидание «это я» (отменяется подтверждением)

    async def trusted(self) -> set[str]:
        row = await self.brain.db.kv_get(TRUSTED_KV)
        try:
            return set(json.loads(row[0])) if row and row[0] else set()
        except ValueError:
            return set()

    async def _trust(self, keys: list[str]) -> None:
        known = await self.trusted()
        known.update(keys)
        await self.brain.db.kv_set(TRUSTED_KV, json.dumps(sorted(known)[-50:]))

    async def on_login(self, where: str, device: str, ip: str, agent: str = "") -> None:
        """Успешный вход. Своё (доверенное) устройство — просто сообщить; новое — спросить и ждать «это я»."""
        if device in await self.trusted():
            await self.brain.tell_owner(f"🔐 Вход в {where} (адрес {ip}) — твоё устройство")
            return
        self.pending[device] = {"where": where, "ip": ip, "at": time.monotonic()}
        browser = (agent or "")[:60]
        await self.brain.tell_owner(
            f"🔐 Вход в {where} с НОВОГО устройства (адрес {ip}{', ' + browser if browser else ''}).\n"
            f"Если это ты — ответь мне «это я» в течение {CONFIRM_SECONDS // 60} минут. "
            "Не ответишь — позвоню и подниму тревогу.")
        old = self.waiters.pop(device, None)
        if old is not None:
            old.cancel()
        self.waiters[device] = asyncio.ensure_future(self._wait(device))

    async def _wait(self, device: str) -> None:
        await (self.sleep or self.brain.sleep)(CONFIRM_SECONDS)
        self.waiters.pop(device, None)
        info = self.pending.pop(device, None)
        if info is not None:  # не подтвердил — тревога
            log.warning("вход в %s с адреса %s не подтверждён — тревога", info["where"], info["ip"])
            await self.alarm(f"неподтверждённый вход в {info['where']} (адрес {info['ip']})")

    async def confirm(self) -> int:
        """Владелец ответил «это я»: все ожидающие входы — его, устройства запоминаем."""
        keys = list(self.pending)
        self.pending.clear()
        for task in self.waiters.values():
            task.cancel()
        self.waiters.clear()
        if keys:
            await self._trust(keys)
        return len(keys)

    async def on_bruteforce(self, where: str, ip: str) -> None:
        log.warning("подбор кода: %s, адрес %s — тревога", where, ip)
        await self.brain.tell_owner(f"🚨 Кто-то подбирает код к {where} (адрес {ip}). Звоню тебе.")
        await self.alarm(f"подбор кода к {where} (адрес {ip})")

    async def alarm(self, reason: str) -> bool:
        """Позвонить владельцу и включить тревожную запись. True — звонок поставлен."""
        s = self.brain.s
        if not s.owner_phone:
            log.warning("тревога (%s), но OWNER_PHONE не задан — звонить некому", reason)
            return False
        if time.monotonic() - self._last_alarm < ALARM_GAP:
            log.warning("тревога (%s) — звонок уже был недавно", reason)
            return False
        line = await self._live_line()
        if line is None:
            log.warning("тревога (%s), но ни одна линия звонков не запущена", reason)
            return False
        own = Path(s.data_dir) / "alarm.mp3"
        source = own if own.exists() else ALARM_FILE
        folder = Path(s.data_dir) / line / "prank"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"alarm_{int(time.time())}.bin"
        await asyncio.to_thread(shutil.copyfile, source, folder / name)
        chat = await self.brain.owner_chat()
        job = {"number": s.owner_phone, "audio": name, "chat_id": chat["id"] if chat else None, "alarm": True}
        tmp = folder / "job.json.tmp"
        tmp.write_text(json.dumps(job))
        tmp.replace(folder / "job.json")
        self._last_alarm = time.monotonic()
        log.warning("тревога: звоню владельцу с линии %s (%s)", line, reason)
        return True

    async def _live_line(self) -> str | None:
        for line in LINES:
            url = self.brain.s.caller_url if line == "caller" else f"http://{line}:8090"
            if await self.brain._line_alive(url):
                return line
        return None
