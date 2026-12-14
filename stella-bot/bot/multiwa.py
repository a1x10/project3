"""Несколько номеров WhatsApp у одной Стеллы.

Каждый номер — свой инстанс Evolution (stella, stella2, stella3…). Вебхук у всех один, в событии есть имя
инстанса. Стелла одна (одна память, одни настройки), но отвечает в чате С ТОГО ЖЕ номера, через который этот чат
пришёл: какой номер сейчас «в работе», хранится в contextvar — его ставят при входящем событии и при отправке в чат
(у чата в базе записан инстанс). Новые задачи asyncio наследуют контекст, так что фоновая работа (мультик, видео)
уходит с правильного номера.
"""

from __future__ import annotations

import contextvars
import logging
from typing import Any, Callable

log = logging.getLogger("stella.multiwa")

CURRENT: contextvars.ContextVar[str] = contextvars.ContextVar("stella_wa_instance", default="")
KV = "wa_extra_instances"


def use(instance: str | None) -> None:
    """Дальше в этой задаче (и в задачах, запущенных из неё) — этот номер."""
    if instance:
        CURRENT.set(instance)


def is_extra_name(main: str, name: str) -> bool:
    """Имя дополнительного номера: основной + число (stella2, stella3…) — так их называет панель."""
    rest = name[len(main):] if main and name.startswith(main) else ""
    return rest.isdigit() and int(rest) >= 2


def current() -> str:
    return CURRENT.get()


class MultiEvolution:
    """Те же методы, что у Evolution; запрос уходит в инстанс текущего номера (по умолчанию — основной)."""

    def __init__(self, url: str, api_key: str, main: str, extra: list[str] | tuple[str, ...] = (),
                 factory: Callable[[str, str, str], Any] | None = None):
        if factory is None:
            from .evolution import Evolution

            factory = Evolution
        self._factory = factory
        self._url, self._key = url, api_key
        self.main = main
        self.clients: dict[str, Any] = {main: factory(url, api_key, main)}
        for name in extra:
            self.add(name)

    def add(self, name: str) -> Any:
        if name not in self.clients:
            self.clients[name] = self._factory(self._url, self._key, name)
        return self.clients[name]

    def remove(self, name: str) -> None:
        if name != self.main:
            self.clients.pop(name, None)

    def names(self) -> list[str]:
        return list(self.clients)

    def extras(self) -> list[str]:
        return [n for n in self.clients if n != self.main]

    def get(self, name: str | None) -> Any:
        return self.clients.get(name or "") or self.clients[self.main]

    def pick(self) -> Any:
        return self.get(CURRENT.get())

    def next_name(self) -> str:
        n = 2
        while f"{self.main}{n}" in self.clients:
            n += 1
        return f"{self.main}{n}"

    def __getattr__(self, name: str) -> Any:  # всё остальное — у текущего номера
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(self.pick(), name)

    async def own_jids(self) -> list[str]:
        out: list[str] = []
        for name, client in self.clients.items():
            try:
                out += list(await client.own_jids())
            except Exception:
                log.info("номер %s: свои JID пока не узнать", name, exc_info=True)
        return out

    async def close(self) -> None:
        for client in self.clients.values():
            try:
                await client.close()
            except Exception:
                pass


def multi(evo: Any) -> MultiEvolution | None:
    """MultiEvolution внутри (Telegram-обёртка Messenger держит его в .evo)."""
    for obj in (evo, getattr(evo, "evo", None)):
        if isinstance(obj, MultiEvolution):
            return obj
    return None
