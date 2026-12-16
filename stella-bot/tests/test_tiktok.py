"""TikTok прямо в чате: «тикток», «тикток про котов», «ещё» — ролик приходит видео, без ссылки."""

import httpx
import pytest

from bot import tiktok_feed
from bot.tiktok_feed import TikTokError, TikTokFeed, caption, is_more, parse_request

from .conftest import GROUP, PETYA, settle, upsert


def _item(i: int, **kw):
    base = {"video_id": str(7000 + i), "duration": 15, "title": f"ролик {i} #fyp",
            "play": f"https://v19.tiktokcdn.com/v/{i}.mp4", "author": {"unique_id": f"user{i}"},
            "digg_count": 12345, "play_count": 1_500_000, "size": 100_000}
    base.update(kw)
    return base


def mock_api(calls, trending=None, posts=None, tags=None):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        path = request.url.path
        if path.endswith("/feed/list"):
            return httpx.Response(200, json={"code": 0, "data": trending or []})
        if path.endswith("/challenge/search"):
            return httpx.Response(200, json={"code": 0, "data": {"challenge_list": tags or []}})
        if path.endswith("/challenge/posts"):
            return httpx.Response(200, json={"code": 0, "data": {"videos": posts or [], "cursor": "20",
                                                                  "hasMore": False}})
        if request.url.host.endswith("tiktokcdn.com"):
            return httpx.Response(200, content=b"\x00\x00\x00\x18ftypmp42" + b"0" * 4096)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(tiktok_feed, "API_GAP", 0)

    async def as_is(data, duration, max_mb):
        return data

    monkeypatch.setattr(tiktok_feed, "_for_whatsapp", as_is)


@pytest.mark.parametrize("text, topic", [
    ("тикток", ""), ("покажи тикток", ""), ("тикток про котов", "котов"), ("скинь тиктоки с собаками", "собаками"),
    ("покажи смешной тикток", ""), ("tiktok cats", "cats"), ("го тт", ""),
])
def test_requests(text, topic):
    assert parse_request(text) == (True, topic)


@pytest.mark.parametrize("text", ["я смотрел тикток вчера и там было смешно", "тиктокер", "привет"])
def test_not_requests(text):
    assert parse_request(text)[0] is False


def test_more():
    assert all(is_more(t) for t in ("ещё", "еще", "дальше", "ну ещё", "ещё тикток", "некст"))
    assert not any(is_more(t) for t in ("ещё бы", "ещё не знаю", "дальше сам"))


def test_caption():
    c = caption(tiktok_feed._clip_of(_item(1), 180))
    assert "@user1" in c and "❤️ 12.3K" in c and "▶️ 1.5M" in c and "«ещё»" in c


async def test_trending_no_repeats_and_skips_bad():
    calls = []
    trending = [_item(1), _item(2, is_ad=True), _item(3, duration=0), _item(4, duration=999), _item(5)]
    feed = TikTokFeed(transport=mock_api(calls, trending=trending))
    a = await feed.next(1, "")
    b = await feed.next(1, None)
    assert (a.id, b.id) == ("7001", "7005")  # реклама, фото-карусель и длинное — мимо
    with pytest.raises(TikTokError):  # тренды отдают те же — показанные не повторяем
        await feed.next(1, None)
    assert len(await feed.fetch(a)) > 1024


async def test_topic_uses_best_hashtag():
    calls = []
    tags = [{"id": "1", "cha_name": "котикисмешные", "view_count": 10}, {"id": "2", "cha_name": "котики", "view_count": 5}]
    feed = TikTokFeed(transport=mock_api(calls, posts=[_item(7)], tags=tags))
    clip = await feed.next(5, "котики")
    assert clip.id == "7007" and any("challenge_id=2" in c for c in calls)  # точное совпадение важнее
    assert feed.topic(5) == "котики"


async def test_unknown_topic_says_so():
    feed = TikTokFeed(transport=mock_api([]))
    with pytest.raises(TikTokError, match="ничего не нашла"):
        await feed.next(1, "абракадабра")


async def test_only_tiktok_cdn():
    feed = TikTokFeed(transport=mock_api([]))
    bad = tiktok_feed.Clip("1", "a", "t", "http://127.0.0.1:8080/x.mp4", 10)
    with pytest.raises(TikTokError):
        await feed.fetch(bad)
    assert not tiktok_feed.allowed_cdn("https://evil.com/tiktokcdn.com/x")
    assert tiktok_feed.allowed_cdn("https://v19.tiktokcdn.com/x")


# ---------- в чате ----------
@pytest.fixture
def tt(brain):
    calls = []
    brain.tiktok = TikTokFeed(transport=mock_api(calls, trending=[_item(1), _item(2)], posts=[_item(9)],
                                                 tags=[{"id": "3", "cha_name": "котики", "view_count": 1}]))
    return calls


async def feed_msgs(brain, *payloads):
    for p in payloads:
        await brain.handle_payload(p)
    await settle(brain, timeout=20)


def videos(brain):
    return [m for m in brain.evo.sent if m["type"] == "media" and m["mimetype"] == "video/mp4"]


async def test_tiktok_comes_as_video_and_more_continues(brain, tt):
    await feed_msgs(brain, upsert("стелла покажи тикток", msg_id="T1"))
    got = videos(brain)
    assert len(got) == 1 and "@user1" in got[0]["caption"] and got[0]["quoted"]["key"]["id"] == "T1"
    assert brain.llm.calls == []  # без модели — сразу видео
    await feed_msgs(brain, upsert("ещё", sender=PETYA, name="Петя"))
    got = videos(brain)
    assert len(got) == 2 and "@user2" in got[1]["caption"]
    chat = await brain.db.get_chat_by_jid("stella", GROUP)
    last = (await brain.db.recent_messages(chat["id"], 1))[0]
    assert last["text"].startswith("[ты прислала тикток @user2")


async def test_tiktok_by_topic(brain, tt):
    await feed_msgs(brain, upsert("стелла тикток про котики"))
    assert len(videos(brain)) == 1 and "@user9" in videos(brain)[0]["caption"]


async def test_more_without_recent_tiktok_is_not_a_command(brain, tt):
    await feed_msgs(brain, upsert("ещё"))
    assert videos(brain) == [] and tt == []


async def test_plain_mention_of_tiktok_in_group_is_ignored(brain, tt):
    await feed_msgs(brain, upsert("тикток"))  # в группе без обращения — не команда
    assert videos(brain) == []


async def test_daily_limit(brain, tt):
    brain.s.tiktok_per_day = 1
    await feed_msgs(brain, upsert("стелла тикток"))
    await feed_msgs(brain, upsert("стелла тикток"))
    assert len(videos(brain)) == 1
    texts = [m.get("text", "") for m in brain.evo.sent if m["type"] == "text"]
    assert any("хватит" in t for t in texts)


async def test_disabled(brain, tt):
    brain.s.tiktok_enabled = False
    await feed_msgs(brain, upsert("стелла тикток"))
    assert videos(brain) == []



async def test_model_switched_once_to_gemini(brain, monkeypatch):
    from bot import keys
    from bot.admin import OVERRIDES_KV, load_overrides, migrate_model

    monkeypatch.setitem(keys.ENV_KEYS, "openrouter", "sk-or-v1-" + "x" * 40)
    await brain.db.kv_set(OVERRIDES_KV, '{"alt_model": "~deepseek/deepseek-flash-latest", "llm_backend": "openrouter"}')
    assert await migrate_model(brain) is True
    await load_overrides(brain)
    assert brain.s.alt_model == brain.s.video_watch_model == "google/gemini-3.5-flash-lite"
    brain.s.alt_model = "openrouter/auto"  # потом выбрали другую в панели — второй раз не перебиваем
    assert await migrate_model(brain) is False
