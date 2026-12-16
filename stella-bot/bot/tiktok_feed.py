"""TikTok прямо в чате: «тикток», «тикток про котов», «ещё» — ролик приходит видео в WhatsApp, без ссылок.

Ленту берём у публичного зеркала TikTok (tikwm.com): тренды региона и ролики по хэштегу. Сам ролик качаем
только с CDN TikTok/tikwm (не «по любой ссылке» — внутренние адреса сервера недоступны), приводим к H.264/AAC
MP4, как и видео по ссылкам. Каждый чат листает свою ленту: уже показанные ролики не повторяются.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx

log = logging.getLogger("stella.tiktok")

API = "https://www.tikwm.com/api"
CDN_HOSTS = (".tiktokcdn.com", ".tiktokcdn-us.com", ".tiktokv.com", ".byteoversea.com", ".ibytedtos.com",
             "tikwm.com", ".tikwm.com")
API_GAP = 1.1  # зеркало пускает не чаще раза в секунду
FEED_TTL = 15 * 60  # лента чата «помнит» тему и позицию столько
SEEN_MAX = 400

# «тикток», «покажи тикток про котов», «скинь тиктоки с собаками», «tiktok cats»
_TT = r"(?:тик[\s-]?ток(?:и|ов|а|ом|ам|ами|у)?\b|tik[\s-]?toks?\b|тт\b|тиктос\w*)"
REQUEST_RE = re.compile(
    rf"^\s*(?:(?:покажи|скинь|кинь|давай|включи|го|хочу|глянем|посмотрим|посмотреть|смотреть|врубай|вруби|"
    rf"дай|найди|ну)\s+){{0,2}}(?:мне\s+|нам\s+)?(?:\w+\s+)?{_TT}"
    rf"(?:\s+(?:про|о|об|с|со|где|на\s+тему|по\s+теме|by)?\s*(?P<q>.{{1,60}}?))?\s*[.!?)]*\s*$",
    re.IGNORECASE)
MORE_RE = re.compile(r"^\s*(?:ну\s+|а\s+)?(?:ещ[её]|дальше|следующ\w*|next|го\s+ещ[её]|ещ[её]\s+(?:тик[\s-]?ток\w*|один|одн\w*|"
                     r"давай|видос\w*|ролик\w*)|давай\s+ещ[её]|некст|скип|skip|листай)\s*[.!?)]*\s*$", re.IGNORECASE)
_STOP_WORDS = {"мне", "нам", "пожалуйста", "плиз", "pls", "please", "какой", "какой-нибудь", "нибудь", "любой",
               "смешной", "смешные", "смешное", "интересный", "интересное", "новый", "новые", "свежий", "свежие",
               "топ", "популярный", "популярные", "трендовый", "тренды", "в", "тренде", "рандом", "рандомный"}


class TikTokError(Exception):
    """Не получилось: kind — empty (ничего не нашлось), blocked (зеркало не пускает), too_big, failed."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class Clip:
    id: str
    author: str
    title: str
    play_url: str
    duration: int = 0
    likes: int = 0
    plays: int = 0
    size: int = 0

    @property
    def url(self) -> str:
        return f"https://www.tiktok.com/@{self.author}/video/{self.id}"


@dataclass
class _ChatFeed:
    query: str = ""
    queue: list[Clip] = field(default_factory=list)
    cursor: str = "0"
    challenge: str = ""
    has_more: bool = True
    at: float = 0.0
    seen: deque = field(default_factory=lambda: deque(maxlen=SEEN_MAX))


def parse_request(text: str) -> tuple[bool, str]:
    """Это просьба показать тикток? И про что (пусто — просто тренды)."""
    m = REQUEST_RE.match((text or "")[:120])
    if not m:
        return False, ""
    words = [w for w in re.split(r"\s+", (m.group("q") or "").strip(" .,!?«»\"'")) if w]
    words = [w for w in words if w.lower() not in _STOP_WORDS]
    return True, " ".join(words)[:50]


def is_more(text: str) -> bool:
    return bool(MORE_RE.match((text or "")[:40]))


def short_num(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(n)


def caption(clip: Clip) -> str:
    title = re.sub(r"\s+", " ", clip.title).strip()[:300]
    stats = " · ".join(x for x in (f"❤️ {short_num(clip.likes)}" if clip.likes else "",
                                   f"▶️ {short_num(clip.plays)}" if clip.plays else "") if x)
    lines = [f"🎵 @{clip.author}" + (f" — {title}" if title else "")]
    if stats:
        lines.append(stats)
    lines.append("ещё — напиши «ещё»")
    return "\n".join(lines)


def _clip_of(item: dict[str, Any], max_seconds: int) -> Clip | None:
    if not isinstance(item, dict) or item.get("is_ad"):
        return None
    play = str(item.get("play") or "")
    vid = str(item.get("video_id") or "")
    try:
        duration = int(item.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if not play or not vid.isdigit() or duration <= 0 or duration > max_seconds:
        return None  # 0 секунд — это фото-карусель, а не видео
    author = (item.get("author") or {}).get("unique_id") or "tiktok"

    def num(key: str) -> int:
        try:
            return int(item.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    if play.startswith("/"):
        play = "https://www.tikwm.com" + play
    return Clip(id=vid, author=re.sub(r"[^\w.]", "", str(author))[:40] or "tiktok", title=str(item.get("title") or ""),
                play_url=play, duration=duration, likes=num("digg_count"), plays=num("play_count"), size=num("size"))


def allowed_cdn(url: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h.lstrip(".") or host.endswith(h) for h in CDN_HOSTS)


class TikTokFeed:
    """Ленты всех чатов. transport — для тестов."""

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.transport = transport
        self.feeds: dict[int, _ChatFeed] = {}
        self._api_lock: asyncio.Lock | None = None
        self._loop = None
        self._last_call = 0.0
        self.recent: dict[int, float] = {}  # чат -> когда прислали тикток (для «ещё»)

    def _lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._api_lock is None or self._loop is not loop:
            self._api_lock, self._loop = asyncio.Lock(), loop
        return self._api_lock

    def active(self, chat_id: int, window: float = 10 * 60) -> bool:
        """В этом чате недавно смотрели тикток — «ещё» относится к нему."""
        return time.monotonic() - self.recent.get(chat_id, -1e9) < window

    def topic(self, chat_id: int) -> str:
        feed = self.feeds.get(chat_id)
        return feed.query if feed and time.monotonic() - feed.at < FEED_TTL else ""

    async def _api(self, path: str, params: dict[str, Any]) -> Any:
        async with self._lock():
            wait = API_GAP - (time.monotonic() - self._last_call)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                async with httpx.AsyncClient(timeout=20, transport=self.transport,
                                             headers={"User-Agent": "Mozilla/5.0"}) as http:
                    r = await http.get(f"{API}/{path}", params=params)
            except httpx.HTTPError as exc:
                raise TikTokError("failed", f"TikTok не отвечает ({type(exc).__name__})") from exc
            finally:
                self._last_call = time.monotonic()
        try:
            body = r.json()
        except ValueError:
            raise TikTokError("blocked", "TikTok сейчас не пускает — попробуй чуть позже") from None
        if not isinstance(body, dict) or body.get("code") != 0:
            raise TikTokError("failed", str((body or {}).get("msg") or "TikTok не ответил")[:120])
        return body.get("data")

    async def _refill(self, feed: _ChatFeed, region: str, max_seconds: int) -> None:
        items: list[Any] = []
        if feed.query:
            if not feed.challenge:
                data = await self._api("challenge/search", {"keywords": feed.query, "count": 5, "cursor": 0})
                tags = (data or {}).get("challenge_list") or []
                want = feed.query.replace(" ", "").lower()
                tags.sort(key=lambda t: (str(t.get("cha_name", "")).lower() != want, -int(t.get("view_count") or 0)))
                if not tags:
                    raise TikTokError("empty", f"про «{feed.query}» ничего не нашла")
                feed.challenge, feed.cursor = str(tags[0].get("id") or ""), "0"
            if feed.has_more:
                data = await self._api("challenge/posts", {"challenge_id": feed.challenge, "count": 20,
                                                           "cursor": feed.cursor})
                items = (data or {}).get("videos") or []
                feed.cursor = str((data or {}).get("cursor") or feed.cursor)
                feed.has_more = bool((data or {}).get("hasMore")) and bool(items)
        else:
            data = await self._api("feed/list", {"region": region or "RU", "count": 10})
            items = data if isinstance(data, list) else []
        seen = set(feed.seen)
        for item in items:
            clip = _clip_of(item, max_seconds)
            if clip and clip.id not in seen and all(c.id != clip.id for c in feed.queue):
                feed.queue.append(clip)

    async def next(self, chat_id: int, query: str | None, *, region: str = "RU", max_seconds: int = 180) -> Clip:
        """Следующий ролик для чата. query=None — продолжить текущую ленту (тему), "" — тренды."""
        now = time.monotonic()
        feed = self.feeds.get(chat_id)
        if feed is None or now - feed.at > FEED_TTL:
            feed = self.feeds[chat_id] = _ChatFeed(seen=feed.seen if feed else deque(maxlen=SEEN_MAX))
        if query is not None and query.lower() != feed.query.lower():
            feed.query, feed.queue, feed.challenge, feed.cursor, feed.has_more = query, [], "", "0", True
        feed.at = now
        for _ in range(3):  # тренды иногда отдают одни и те же ролики — пробуем ещё
            if feed.queue:
                break
            await self._refill(feed, region, max_seconds)
            if feed.query and not feed.has_more and not feed.queue:
                break
        if not feed.queue:
            if feed.query:
                raise TikTokError("empty", f"про «{feed.query}» больше роликов нет — попробуй другую тему")
            raise TikTokError("empty", "лента TikTok сейчас пустая — попробуй чуть позже")
        clip = feed.queue.pop(0)
        feed.seen.append(clip.id)
        return clip

    async def fetch(self, clip: Clip, *, max_mb: int = 30) -> bytes:
        """Скачать ролик и привести к тому, что WhatsApp точно покажет."""
        if not allowed_cdn(clip.play_url):
            raise TikTokError("failed", "странная ссылка на ролик — не качаю")
        limit = max_mb * 2 * 1024 * 1024
        buf = bytearray()
        try:
            async with httpx.AsyncClient(timeout=60, transport=self.transport, follow_redirects=False,
                                         headers={"User-Agent": "Mozilla/5.0"}) as http:
                url = clip.play_url
                for _ in range(4):  # редиректы — только на тот же CDN
                    async with http.stream("GET", url) as r:
                        if r.status_code in (301, 302, 303, 307, 308):
                            url = str(r.headers.get("location") or "")
                            if url.startswith("/"):
                                url = f"https://{r.url.host}{url}"
                            if not allowed_cdn(url):
                                raise TikTokError("failed", "ролик ведёт на чужой адрес — не качаю")
                            continue
                        if r.status_code != 200:
                            raise TikTokError("failed", f"ролик не скачался ({r.status_code})")
                        async for chunk in r.aiter_bytes():
                            buf += chunk
                            if len(buf) > limit:
                                raise TikTokError("too_big", "ролик слишком большой")
                        break
        except httpx.HTTPError as exc:
            raise TikTokError("failed", f"ролик не скачался ({type(exc).__name__})") from exc
        if len(buf) < 1024:
            raise TikTokError("failed", "ролик пустой")
        return await _for_whatsapp(bytes(buf), clip.duration, max_mb)


async def _for_whatsapp(data: bytes, duration: int, max_mb: int) -> bytes:
    """H.264 + AAC и ≤ max_mb (TikTok часто отдаёт HEVC — его не на всех телефонах видно)."""
    from . import video_dl

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg:
        return data
    tmp = tempfile.mkdtemp(prefix="stella-tt-")
    try:
        path = os.path.join(tmp, "in.mp4")
        with open(path, "wb") as f:
            f.write(data)
        env = video_dl._env(tmp)
        info: dict[str, Any] = {"duration": duration}
        if ffprobe:
            code, out, _ = await video_dl._run(
                [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "json", path],
                timeout=30, env=env, cwd=tmp)
            if code == 0:
                try:
                    for st in json.loads(out.decode() or "{}").get("streams", []):
                        info["vcodec" if st.get("codec_type") == "video" else "acodec"] = st.get("codec_name", "")
                except ValueError:
                    pass
        try:
            fixed = await video_dl._fix_for_whatsapp(path, info, tmp, ffmpeg, env, max_mb)
        except video_dl.VideoError as exc:
            raise TikTokError(exc.kind if exc.kind == "too_big" else "failed", str(exc)) from exc
        with open(fixed, "rb") as f:
            return f.read()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
