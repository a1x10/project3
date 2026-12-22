"""Ключи OpenRouter — добавляются в панели (или OPENROUTER_API_KEY в .env), их может быть несколько.

- Ключи хранятся в БД (kv «api_keys»), наружу — только в замаскированном виде (gsk_…9f3A).
- Несколько ключей одного провайдера работают по очереди: упёрся в лимит (429) — пауза этому ключу, берём
  следующий; ключ не принят (401/403) — помечаем ошибкой и тоже берём следующий.
- Какой провайдер Стелла использует сейчас — kv «llm_active» (выбирается в панели) — см. Settings.backend_for.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .db import DB

log = logging.getLogger("stella.keys")

KEYS_KV = "api_keys"


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    base_url: str
    default_model: str
    models: tuple[str, ...]
    signup_url: str
    hint: str


DEFAULT_MODEL = "google/gemini-3.5-flash-lite"  # быстрая и дешёвая, понимает картинки и видео
DEPLOY_MODEL = "deepseek-ai/deepseek-v4.1-flash-1214"

PROVIDERS: dict[str, Provider] = {p.id: p for p in (
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", DEFAULT_MODEL,
             (DEFAULT_MODEL, "~deepseek/deepseek-flash-latest", "~deepseek/deepseek-pro-latest", "deepseek/deepseek-v4-flash", "openrouter/auto"),
             "https://openrouter.ai/keys", "Сотни моделей по одному ключу; по умолчанию — Gemini 3.5 Flash Lite (дёшево и быстро)"),
    Provider("deploy", "DeepSeek V4.1 (deploy.com)", "https://api-sf1-cdn.deploy.com/api/v1", DEPLOY_MODEL,
             (DEPLOY_MODEL,), "",
             "DeepSeek V4.1 Flash по своему ключу, видит фото; видео смотрит и картинки рисует по-прежнему OpenRouter. "
             "Не ответит — вопрос уйдёт в OpenRouter, если его ключ есть"),
)}

# ключ из .env (OPENROUTER_API_KEY, DEPLOY_API_KEY) — в базе не хранится, в панели только в маске; brain обновляет при старте
ENV_KEYS: dict[str, str] = {"openrouter": "", "deploy": ""}


def base_url_of(provider: str) -> str:
    return PROVIDERS[provider].base_url


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z") if ts else None


def mask(key: str) -> str:
    key = key.strip()
    return f"{key[:4]}…{key[-4:]}" if len(key) > 12 else "…" + key[-2:]


@dataclass
class ApiKey:
    id: str
    provider: str
    key: str
    label: str = ""
    added_at: float = field(default_factory=time.time)
    disabled: bool = False
    last_used: float | None = None
    last_error: str | None = None
    uses: int = 0
    models: list[str] = field(default_factory=list)  # что провайдер сам отдал при проверке

    def public(self, cooldown_until: float | None) -> dict[str, Any]:
        return {"id": self.id, "provider": self.provider, "label": self.label, "masked": mask(self.key),
                "disabled": self.disabled, "added_at": _iso(self.added_at), "last_used": _iso(self.last_used),
                "last_error": self.last_error, "uses": self.uses,
                "cooldown_until": _iso(cooldown_until) if cooldown_until and cooldown_until > time.time() else None}


class KeyStore:
    def __init__(self, db: "DB | None" = None):
        self.db = db
        self.keys: list[ApiKey] = []
        self.cooldown: dict[str, float] = {}  # id ключа -> до какого времени не трогать (лимит)
        self._turn: dict[str, int] = {}  # провайдер -> чей ход (по кругу)

    async def load(self) -> None:
        if self.db is None:
            return
        row = await self.db.kv_get(KEYS_KV)
        try:
            raw = json.loads(row[0]) if row and row[0] else []
        except ValueError:
            raw = []
        known = set(ApiKey.__dataclass_fields__)
        self.keys = [ApiKey(**{k: v for k, v in item.items() if k in known}) for item in raw
                     if isinstance(item, dict) and item.get("provider") in PROVIDERS and item.get("key")]


    def get(self, key_id: str) -> ApiKey | None:
        return next((k for k in self.keys if k.id == key_id), None)

    def public(self) -> list[dict[str, Any]]:
        items = list(self.keys)
        for provider, env in ENV_KEYS.items():
            if env and not any(k.key == env for k in items):
                items.append(self._env_key(provider))
        return [k.public(self.cooldown.get(k.id)) for k in items]

    def has(self, provider: str) -> bool:
        if ENV_KEYS.get(provider):
            return True
        return any(k.provider == provider and not k.disabled for k in self.keys)

    def _env_key(self, provider: str) -> ApiKey:
        """Ключ из .env (OPENROUTER_API_KEY): в базе не хранится, в панели не показывается целиком."""
        cache = self.__dict__.setdefault("_env_items", {})
        item = cache.get(provider)
        if item is None or item.key != ENV_KEYS[provider]:
            item = ApiKey(id=f"k_env_{provider}", provider=provider, key=ENV_KEYS[provider], label="из .env")
            cache[provider] = item
        return item

    async def save(self) -> None:
        if self.db is not None:
            await self.db.kv_set(KEYS_KV, json.dumps([asdict(k) for k in self.keys], ensure_ascii=False), time.time())

    async def add(self, provider: str, key: str, label: str = "") -> ApiKey:
        key = key.strip()
        if provider not in PROVIDERS:
            raise ValueError("нет такого провайдера")
        if not (16 <= len(key) <= 300) or any(c.isspace() for c in key):
            raise ValueError("это не похоже на ключ")
        if any(k.key == key for k in self.keys):
            raise ValueError("этот ключ уже добавлен")
        item = ApiKey(id="k_" + secrets.token_hex(4), provider=provider, key=key, label=label.strip()[:40])
        self.keys.append(item)
        await self.save()
        return item

    async def remove(self, key_id: str) -> bool:
        before = len(self.keys)
        self.keys = [k for k in self.keys if k.id != key_id]
        self.cooldown.pop(key_id, None)
        await self.save()
        return len(self.keys) < before

    def candidates(self, provider: str) -> list[ApiKey]:
        """Ключи провайдера в порядке очереди: сначала свободные (по кругу), на паузе — в конце."""
        pool = [k for k in self.keys if k.provider == provider and not k.disabled]
        env = ENV_KEYS.get(provider, "")
        if env and not any(k.key == env for k in pool):
            pool.append(self._env_key(provider))
        if not pool:
            return []
        start = self._turn.get(provider, 0) % len(pool)
        self._turn[provider] = start + 1
        ordered = pool[start:] + pool[:start]
        now = time.time()
        return sorted(ordered, key=lambda k: self.cooldown.get(k.id, 0) > now)

    async def used(self, item: ApiKey) -> None:
        item.uses += 1
        item.last_used = time.time()
        if item.last_error:
            item.last_error = None
        await self.save()

    async def failed(self, item: ApiKey, error: str, retry_after: float | None = None) -> None:
        item.last_error = error[:200]
        if retry_after:
            self.cooldown[item.id] = time.time() + min(max(retry_after, 5), 3600)
        await self.save()


STORE = KeyStore()  # общий на весь бот; brain подключает к БД при старте
