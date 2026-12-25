"""Следим, что WhatsApp на самом деле на связи, и чиним сами.

Evolution умеет «врать»: состояние open, а соединение мёртвое, и любая отправка — «Connection Closed». Поэтому раз в
минуту каждый номер проверяем делом (статус «не в сети» — собеседники его не видят). Плохо несколько минут подряд —
просим контейнер-сторож (deploy/watchdog.sh) перезапустить Evolution. Его собственный /instance/restart не годится:
он открывает второе соединение поверх старого.

Чего починить нельзя: WhatsApp сам отвязал или заблокировал номер — тогда нужен QR, пишем владельцу и не дёргаем зря.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("stella.watchdog")

PERIOD = 45.0
# сколько секунд плохо подряд, прежде чем перезапускать (Evolution и сам переподключается — даём ему время)
PATIENCE = {"dead": 60, "down": 150, "connecting": 180, "closed": 180}
BACKOFF = (300, 600, 1200, 2400, 3600)  # паузы между перезапусками: частые входы WhatsApp считает подозрительными
LOGGED_OUT = {401, 402, 403, 406}  # с этими причинами Evolution сам не переподключается: сессии больше нет
REMIND = 6 * 3600
STALE = 600  # сторож внутри бота молчит столько секунд — бот завис (/health → 503, контейнер перезапустят)
WHY = {"dead": "соединение мёртвое", "down": "Evolution не отвечает", "connecting": "не может подключиться",
       "closed": "соединение закрыто"}


@dataclass
class Line:
    """Один номер WhatsApp."""
    state: str = "unknown"
    since: float = 0.0
    asks: int = 0
    asked_at: float = -1e9
    told_at: float = -1e9
    told: bool = False
    last_qr: str = ""


async def probe(client: Any, line: Line) -> str:
    """ok | dead | down | connecting | closed | need_qr | unpaired"""
    try:
        info = await client.find_own_instance()
        if info is None or not info.get("ownerJid"):
            return "unpaired"  # номер ещё не подключали (или сейчас подключают) — не мешаем
        state = await client.connection_state()
        if state == "open":
            line.last_qr = ""
            return "ok" if await client.alive() else "dead"
        if state == "connecting":
            data = await client.connect()  # при connecting ничего не меняет, только отдаёт QR, если он есть
            code = str((data or {}).get("code") or "")
            fresh = bool(code and line.last_qr and code != line.last_qr)  # старый QR мог остаться в памяти
            line.last_qr = code or line.last_qr
            return "need_qr" if fresh else "connecting"
        if state == "close":
            return "need_qr" if info.get("disconnectionReasonCode") in LOGGED_OUT else "closed"
        return "down"
    except Exception as exc:
        log.info("проверка WhatsApp: %s", str(exc)[:200] or type(exc).__name__)
        return "down"


class Watchdog:
    def __init__(self, brain: Any, folder: Path, clock: Any = time.monotonic):
        self.brain, self.dir, self.clock = brain, folder, clock
        self.lines: dict[str, Line] = {}
        self.started = self.last_tick = clock()
        self._warned = False

    def stuck(self) -> bool:
        return self.clock() - self.last_tick > STALE

    async def loop(self) -> None:
        while True:
            await asyncio.sleep(PERIOD)
            try:
                await self.tick()
            except Exception:
                log.exception("сторож: ошибка проверки")

    async def tick(self) -> None:
        wa = self.brain.wa_numbers()
        if wa is not None:
            for name in wa.names():
                line = self.lines.setdefault(name, Line(since=self.clock()))
                try:
                    state = await asyncio.wait_for(probe(wa.get(name), line), 60)
                except asyncio.TimeoutError:
                    state = "down"
                await self.judge(name, line, state, main=name == wa.main)
        if not any(line.state in PATIENCE for line in self.lines.values()):  # само наладилось — просьба не нужна
            (self.dir / "restart-evolution").unlink(missing_ok=True)
        await self.read_events()
        await self.check_guard()
        self.last_tick = self.clock()

    async def judge(self, name: str, line: Line, state: str, main: bool) -> None:
        now = self.clock()
        if state != line.state:
            if not (state in PATIENCE and line.state in PATIENCE):  # dead → connecting — всё та же поломка
                line.since = now
            log.log(logging.INFO if state == "ok" else logging.WARNING, "WhatsApp %s: %s", name, state)
            line.state = state
        if state == "unpaired":
            return
        if state == "ok":
            if main and self.brain.connection_state != "open":
                await self.brain.on_connection({"state": "open"})  # отправит то, что накопилось владельцу
            elif not main:
                self.brain.wa_states[name] = "open"
            if line.told:
                await self.tell(f"✅ Стелла: WhatsApp ({name}) снова на связи")
            line.asks, line.told, line.told_at = 0, False, -1e9
            return
        bad_for = now - line.since
        if main and (state == "need_qr" or bad_for >= PATIENCE.get(state, 0)):
            self.brain.connection_state = "close"  # не верим «open»: важное владельцу пойдёт в Telegram
        elif not main:
            self.brain.wa_states[name] = "close"
        if state == "need_qr":
            if now - line.told_at >= REMIND:
                line.told_at, line.told = now, True
                extra = "" if main else f" --instance {name}"
                await self.tell(f"⚠️ Стелла: WhatsApp отвязал номер ({name}). Сама я это не починю — нужно заново "
                                f"отсканировать QR: в панели или командой\ndocker compose exec -it bot "
                                f"python -m bot.setup --qr{extra}")
            return
        if bad_for < PATIENCE[state] or now - line.asked_at < BACKOFF[min(max(line.asks - 1, 0), len(BACKOFF) - 1)]:
            return
        if not main and line.asks >= 3:  # из-за второго номера не дёргаем основной бесконечно
            return
        line.asks, line.asked_at = line.asks + 1, now
        log.warning("WhatsApp %s: %s — прошу перезапустить Evolution (раз %d)", name, WHY[state], line.asks)
        self.request_restart()
        if not line.told:
            line.told = True
            await self.tell(f"⚠️ Стелла: WhatsApp ({name}) отвалился — {WHY[state]}. Переподключаю сама")

    async def tell(self, text: str) -> None:
        try:
            await asyncio.wait_for(self.brain.tell_owner(text), 60)
        except Exception:
            log.warning("сторож: не смогла написать владельцу", exc_info=True)

    def request_restart(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            (self.dir / "restart-evolution").touch()
        except OSError as exc:
            log.error("сторож: не могу попросить о перезапуске: %s", exc)

    async def read_events(self) -> None:
        """Что починил контейнер-сторож — владельцу. Место чтения — в базе: бота самого могли перезапустить."""
        try:
            lines = (self.dir / "events.log").read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return
        row = await self.brain.db.kv_get("watchdog_seen")
        seen = int(row[0]) if row and str(row[0]).isdigit() else 0
        fresh = [(int(ts), text) for ts, _, text in (ln.partition("|") for ln in lines) if ts.isdigit() and int(ts) > seen]
        if not fresh:
            return
        await self.brain.db.kv_set("watchdog_seen", str(max(ts for ts, _ in fresh)))
        news = [text for _, text in fresh if not text.startswith("evolution: WhatsApp отвалился — перезапущено")]
        if news:  # про WhatsApp бот уже написал сам
            await self.tell("🛠 Сторож сервера:\n" + "\n".join(news[-10:]))

    async def check_guard(self) -> None:
        """Жив ли сам контейнер-сторож: он раз в полминуты пишет время в heartbeat."""
        if self.clock() - self.started < 180:
            return
        try:
            alive = time.time() - os.path.getmtime(self.dir / "heartbeat") < 300
        except OSError:
            alive = False
        if not alive and not self._warned:
            await self.tell("⚠️ Стелла: сторож сервера не запущен — перезапускать зависшее некому.\n"
                            "Включить: docker compose up -d watchdog")
        self._warned = not alive
