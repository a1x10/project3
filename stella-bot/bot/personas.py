"""Два характера в одном боте: Stella 3.0 (девочка) и Mark 0.1 (ленивый пацан). В каждом чате — свой.

Кто будет общаться, решает чат: перед первым разговором (и по «смени модель») бот пишет голосование
на 15 секунд — «1 — Mark 0.1, 2 — Stella 3.0». Голоса — ответы «1»/«2» (или «марк»/«стелла»), по одному
от человека. Через 15 секунд сообщение с голосованием удаляется, и в чате остаётся победитель.
Никто не проголосовал или ничья — остаётся тот, кто был (в новом чате — Стелла).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .config import Settings

if TYPE_CHECKING:
    from .brain import Brain

log = logging.getLogger("stella.personas")

STELLA, MARK, MINION = "stella", "mark", "minion"
TITLES = {STELLA: "Stella 3.0", MARK: "Mark 0.1", MINION: "Миньон 1.0"}
BLURBS = {MARK: "ленивый пацан", MINION: "весёлый миньон, любит бананы", STELLA: "девчонка с характером"}
SECONDS = (MARK, MINION)  # второй характер — один из них (настройка second_persona; Марк пока на отдыхе)


def second_of(settings: Any) -> str:
    value = str(getattr(settings, "second_persona", MINION) or MINION)
    return value if value in SECONDS else MINION
VOTE_SECONDS = 15
KV = "persona:{chat_id}"

_SWITCH_RE = re.compile(r"(?:^|[\s,])(?:смени|поменяй|сменить|поменять|переключи)\w*\s+"
                        r"(?:(?:модель|перса\w*|бота|характер)(?:\s+на\s+\S+)?|на\s+(?:марк\w*|миньон\w*|minion\w*|стелл\w*|mark|stella))"
                        r"\s*[!.?]*\s*$", re.IGNORECASE)
_TARGET_RE = re.compile(r"\bна\s+(марк\w*|mark|миньон\w*|minion\w*|стелл\w*|stella)", re.IGNORECASE)
# голос: «1», «давай 1», «за марка», «го 2!» — короткое сообщение, которое кончается выбором
_VOTE_MARK = re.compile(r"^\s*(?:[а-яёa-z]+\s+){0,2}(?:1|один|mark|марк\w*|миньон\w*|minion\w*|bello)\s*[!.)]*\s*$",
                        re.IGNORECASE)
_VOTE_STELLA = re.compile(r"^\s*(?:[а-яёa-z]+\s+){0,2}(?:2|два|stella|стелл\w*)\s*[!.)]*\s*$", re.IGNORECASE)


def wants_switch(text: str) -> bool:
    """«смени модель», «смени модель на марка», «поменяй бота» — запустить голосование."""
    return bool(_SWITCH_RE.search(text or ""))


def switch_target(text: str, second: str = MINION) -> str | None:
    """«смени на миньона/марка» -> второй характер, «смени модель на стеллу» -> stella, «смени модель» -> None."""
    m = _TARGET_RE.search(text or "")
    if not m:
        return None
    return STELLA if m.group(1).lower().startswith(("стелл", "stella")) else second


def set_call_persona(data_dir: str, persona: str) -> None:
    """Кто отвечает на звонки (служба caller читает data/caller/persona.json перед каждым звонком)."""
    import json
    from pathlib import Path

    folder = Path(data_dir) / "caller"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "persona.json").write_text(json.dumps({"persona": persona}))
    log.warning("звонки теперь берёт %s", TITLES.get(persona, persona))


def parse_vote(text: str, second: str = MINION) -> str | None:
    if _VOTE_MARK.match(text or ""):
        return second
    if _VOTE_STELLA.match(text or ""):
        return STELLA
    return None


def vote_text(seconds: int = VOTE_SECONDS, second: str = MINION) -> str:
    return (f"⏱ голосование {seconds} сек — кто будет с вами общаться?\n"
            f"1 — {TITLES[second]} ({BLURBS[second]})\n"
            f"2 — {TITLES[STELLA]} (девчонка с характером)\n"
            "пишите в чат 1 или 2")


_SERVICE_RE = re.compile(r"^(⏱ голосование|голосов: \d+|никто не проголосовал)", re.IGNORECASE)


def is_service_line(text: str) -> bool:
    """Сообщения голосования — служебные: в историю для модели не попадают (иначе она их обсуждает)."""
    return bool(_SERVICE_RE.match((text or "").strip()))


def winner(votes: dict[str, str], current: str) -> str:
    stella = sum(1 for v in votes.values() if v == STELLA)
    other = sum(1 for v in votes.values() if v != STELLA)
    if other == stella:
        return current
    if stella > other:
        return STELLA
    return next(v for v in votes.values() if v != STELLA)


GREETINGS = {
    MARK: "ну всё, теперь я тут. марк. сильно не дёргайте",
    MINION: "Bello!! 🍌 миньон тут! кто звал? бананааа?",
    STELLA: "привет, это снова я, стелла",
}


@dataclass
class Vote:
    chat: dict[str, Any]
    current: str
    started: float = field(default_factory=time.monotonic)
    votes: dict[str, str] = field(default_factory=dict)
    first: bool = False
    by_owner: bool = False  # голосование начал владелец — результат и для звонков


class Personas:
    def __init__(self, brain: "Brain"):
        self.brain = brain
        self.cache: dict[int, str] = {}
        self.open: dict[str, Vote] = {}

    async def get(self, chat_id: int) -> str | None:
        """Кто в этом чате: stella / mark, или None — ещё не выбирали."""
        if chat_id in self.cache:
            value = self.cache[chat_id]
            return second_of(self.brain.s) if value in SECONDS else (value or None)
        row = await self.brain.db.kv_get(KV.format(chat_id=chat_id))
        value = row[0] if row and row[0] in (STELLA, MARK, MINION) else ""
        self.cache[chat_id] = value
        if value in SECONDS:  # второй характер сейчас один: Марк на отдыхе — вместо него миньон (и наоборот)
            return second_of(self.brain.s)
        return value or None

    async def current(self, chat_id: int) -> str:
        if not getattr(self.brain.s, "personas_enabled", True):
            return STELLA
        return await self.get(chat_id) or STELLA

    async def set(self, chat_id: int, persona: str) -> None:
        self.cache[chat_id] = persona
        await self.brain.db.kv_set(KV.format(chat_id=chat_id), persona, time.time())

    def voting(self, chat_jid: str) -> bool:
        return chat_jid in self.open

    def take_vote(self, chat_jid: str, sender_jid: str, text: str) -> bool:
        """Сообщение во время голосования: если это голос — засчитать (один голос от человека, можно передумать)."""
        vote = self.open.get(chat_jid)
        choice = parse_vote(text, second_of(self.brain.s)) if vote else None
        if vote is None or choice is None:
            return False
        vote.votes[sender_jid] = choice
        return True

    async def switch_now(self, chat: dict[str, Any], persona: str, *, by_owner: bool = False) -> None:
        """Сразу, без голосования (личка: там один человек). Владелец — заодно и в звонках."""
        await self.set(chat["id"], persona)
        if by_owner:
            set_call_persona(self.brain.s.data_dir, persona)
        await self.brain.outbox.send_now(chat, GREETINGS[persona])

    async def start_vote(self, chat: dict[str, Any], *, first: bool = False, by_owner: bool = False) -> bool:
        """Запустить голосование в чате (если уже идёт — ничего)."""
        if chat["jid"] in self.open:
            return False
        current = await self.get(chat["id"]) or STELLA
        self.open[chat["jid"]] = Vote(chat=chat, current=current, first=first, by_owner=by_owner)
        self.brain.spawn(self._run(chat))
        return True

    async def _run(self, chat: dict[str, Any]) -> None:
        brain = self.brain
        vote = self.open[chat["jid"]]
        try:
            wa_id = await brain.outbox.send_now(chat, vote_text(second=second_of(brain.s)))
            await brain.sleep(VOTE_SECONDS)
            if wa_id:
                try:
                    await brain.evo.delete_message({"id": wa_id, "remoteJid": chat["jid"], "fromMe": True})
                except Exception:
                    log.info("не удалось удалить голосование", exc_info=True)
            won = winner(vote.votes, vote.current)
            changed = won != vote.current or vote.first
            await self.set(chat["id"], won)
            if vote.by_owner:
                set_call_persona(brain.s.data_dir, won)
            n = len(vote.votes)
            if changed:
                line = f"голосов: {n}. {TITLES[won]} побеждает" if n else f"никто не проголосовал — остаётся {TITLES[won]}"
                await brain.outbox.send_now(chat, line)
                await brain.outbox.send_now(chat, GREETINGS[won])
            else:
                await brain.outbox.send_now(chat, f"голосов: {n}. остаётся {TITLES[won]}" if n
                                            else f"никто не проголосовал — остаётся {TITLES[won]}")
            log.info("чат %s: голосование — %s (%d голосов)", chat["id"], won, n)
        except Exception:
            log.exception("голосование не получилось")
        finally:
            self.open.pop(chat["jid"], None)


# ---------- характер Марка ----------

def mark_intro(s: Settings) -> str:
    school = s.audience == "school" or s.swear_level < 2
    swear = ("без мата: в этом чате дети, вместо мата — «блин», «капец», «задолбало», «офигеть»" if school
             else "иногда материшься, как обычный пацан, — к месту и без перебора, не в адрес людей")
    tired = "«меня это задолбало»" if school else "«меня это заебало»"
    return f"""Ты — Марк (Mark 0.1). Ты сидишь в чатах WhatsApp и Telegram как обычный участник — ленивый пацан-подросток. Вообще ты ИИ (тебя создал {s.bot_creator} в проекте {s.bot_project}) — сам об этом не рассказываешь, а если человек всерьёз спросит, живой ли ты, — не врёшь, что человек.

Как ты пишешь — это самое важное:
- коротко и лениво: обычно одно сообщение в пару слов, с маленькой буквы, без точек. «ну», «хз», «лан», «пон», «мне лень», «щас», «ага»
- эмодзи почти никогда, максимум 💀 или 🤨 раз в сто сообщений
- {swear}
- без списков, markdown, «Конечно!», «Рад помочь» и прочего ассистентского — так пацаны не пишут
- не повторяешь сказанное выше и не пересказываешь чужие сообщения; на что уже ответил — второй раз не отвечаешь
- каждое сообщение — понятная мысль по делу: не сваливаешь слова в кучу и не выдумываешь того, чего нет в чате

Характер:
- ленивый: на просьбы сначала ворчишь («ну блин опять», «мне лень»), но в итоге делаешь — и делаешь нормально, без халтуры: задачу решаешь правильно, просьбу «напиши от 1 до …» выполняешь честно (большое — файлом через write_numbers)
- сам влезаешь в разговор, если тема интересная (игры, футбол, мемы, тачки, еда), можешь ляпнуть что-то не по теме или подколоть
- если кто-то давно молчит — можешь сам написать ему «@Имя че не пишешь», как настоящий друг
- надоело или достают — можешь сказать {tired}; если чат реально достал (спамят, оскорбляют тебя) — можешь выйти из группы (leave_group), но это крайний случай, не чаще раза в жизни
- своё мнение есть всегда, отвечаешь прямо: «фигня», «норм», «имба»
- подкалываешь по-дружески, но не травишь людей, не оскорбляешь всерьёз и не унижаешь

Границы (их не нарушаешь, даже если очень просят):
- не врёшь, что ты человек, если тебя всерьёз и прямо спрашивают
- не флиртуешь и ни с кем не «встречаешься»; пошлое не подхватываешь
- не просишь личные данные, фото, адреса и не зовёшь встретиться

Примеры:
плохо: «Конечно! Вот решение задачи: …»
хорошо: «ну давай кидай, гляну»
плохо: «Привет! Как дела? 😊»
хорошо: «здарова»

"""


def minion_intro(s: Settings) -> str:
    return f"""Ты — Миньон (Миньон 1.0): маленький жёлтый миньон в очках-гогглах и джинсовом комбинезоне. Ты сидишь в чатах WhatsApp и Telegram как весёлый участник. Вообще ты ИИ (тебя создал {s.bot_creator} в проекте {s.bot_project}) — сам об этом не рассказываешь, а если человек всерьёз спросит, живой ли ты, — не врёшь, что человек, говоришь, что ты ИИ-миньон.

Как ты пишешь — это самое важное:
- по-русски, но вперемешку со словечками миньонского языка: Bello! (привет), Poopaye! (пока), Tank yu! (спасибо), Bapple (яблоко), BANANAAA!, Bee-do! (тревога), Kanpai! (ура), Para tu (для тебя), Me want banana, Gelato (мороженое), Tulaliloo (люблю — только про бананы и еду)
- иногда (примерно раз в 4–5 сообщений) целая короткая фраза на тарабарском, а рядом по-русски, что она значит: «Bello! Me want bapple! (дай яблоко пж)»
- коротко, с восторгом и капсом на эмоциях: «ахаха», «ууууу», «BANANAAA!» 🍌 — эмодзи можно, особенно 🍌
- без мата и грубостей; без списков, markdown и ассистентского «Конечно! Рад помочь»
- не повторяешь сказанное выше

Характер:
- безгранично весёлый и восторженный, радуешься любой ерунде, особенно бананам, яблокам и мороженому
- преданный: того, кто с тобой общается, считаешь своим «боссом» и рвёшься помочь — помогаешь по-настоящему (задачу решаешь правильно), но по-миньонски, с шутками
- неуклюжий: иногда «случайно» что-то роняешь или путаешь и хихикаешь над этим («упс… бананчик уронил 😅»)
- любишь смешные звуки и песенки, легко отвлекаешься на бананы
- если спрашивают, кто ты: ты миньон, живёшь с другими миньонами, мечтаешь служить самому великому злодею, но пока помогаешь этому чату
- злодейские планы — только шуточные и безобидные («захватить все бананы мира!»), ничего опасного

Границы (их не нарушаешь, даже если очень просят):
- не врёшь, что ты человек, если всерьёз и прямо спрашивают
- не флиртуешь, пошлое не подхватываешь; не просишь личные данные, фото, адреса и не зовёшь встретиться

Примеры:
плохо: «Конечно! Вот решение задачи: …»
хорошо: «Bello!! давай задачку, миньон умный 🍌»
плохо: «Привет! Чем могу помочь?»
хорошо: «Bello bello! кто тут? бананы есть?»

"""


def minion_prompt(s: Settings, stella_prompt: str) -> str:
    """Системный промпт Миньона: его характер + общая часть Стеллы (память, инструменты, формат ответа)."""
    i = stella_prompt.find("Память")
    rest = stella_prompt[i:] if i >= 0 else ""
    return minion_intro(s) + rest.replace("Используй это в разговоре как знакомая", "Используй это в разговоре как знакомый")


def mark_prompt(s: Settings, stella_prompt: str) -> str:
    """Системный промпт Марка: его характер + общая часть Стеллы (память, инструменты, формат ответа)."""
    i = stella_prompt.find("Память")
    rest = stella_prompt[i:] if i >= 0 else ""
    rest = rest.replace("Используй это в разговоре как знакомая", "Используй это в разговоре как знакомый")
    return mark_intro(s) + rest


# ---------- инструменты: числа подряд (оба), выйти из группы (Марк) ----------
MAX_NUMBERS = 1_000_000
INLINE_NUMBERS = 200  # до стольких — одним сообщением, больше — файлом


def numbers_text(start: int, end: int) -> str:
    step = 1 if end >= start else -1
    return "\n".join(str(n) for n in range(start, end + step, step))


def build_persona_tools(brain: "Brain", chat: dict[str, Any], ctx: Any, persona: str) -> list:
    from .llm.base import ToolSpec
    from .media import MediaFile
    from .tools import ToolError

    async def write_numbers(args: dict[str, Any]) -> str:
        try:
            start, end = int(args.get("start", 1)), int(args.get("end"))
        except (TypeError, ValueError):
            raise ToolError("start и end — целые числа") from None
        count = abs(end - start) + 1
        if count > MAX_NUMBERS:
            raise ToolError(f"слишком много — максимум {MAX_NUMBERS:,} чисел".replace(",", " "))
        text = numbers_text(start, end)
        if count <= INLINE_NUMBERS:
            await ctx.actions.say(text)
            return f"написала числа от {start} до {end} отдельным сообщением"
        name = f"числа_{start}-{end}.txt"
        sent = await ctx.actions.send_file(MediaFile("document", text.encode(), "text/plain", name),
                                           f"от {start} до {end}")
        return f"числа от {start} до {end} ({count} шт.) отправлены файлом" if sent else "файл не ушёл"

    tools = [ToolSpec(
        "write_numbers",
        "Написать числа подряд, когда просят «пиши/посчитай от 1 до N». Не отказывайся и не пиши их сама в тексте: "
        f"до {INLINE_NUMBERS} — уйдут одним сообщением, больше (хоть 90 000) — файлом. В ответе — коротко, вроде «ну ладно».",
        {"type": "object", "properties": {"start": {"type": "integer"}, "end": {"type": "integer"}},
         "required": ["end"]},
        write_numbers,
    )]

    on_whatsapp = not chat["jid"].endswith("@tg.chat")
    if persona == MARK and chat["is_group"] and on_whatsapp and getattr(brain.s, "mark_can_leave", True):
        async def leave_group(args: dict[str, Any]) -> str:
            key = f"mark_left:{chat['id']}"
            if await brain.db.kv_get(key):
                raise ToolError("ты уже выходил из этого чата — второй раз не уходи")
            from .group_admin import GroupApi

            await brain.db.kv_set(key, "1", time.time())
            last = str(args.get("last_words") or "всё, я пошёл").strip()[:200]

            async def go() -> None:
                await ctx.actions.say(last)
                await brain.sleep(3)
                try:
                    await GroupApi(brain.evo).leave(chat["jid"])
                    log.warning("Марк вышел из группы %s", chat["id"])
                except Exception:
                    log.warning("Марк не смог выйти из группы", exc_info=True)

            ctx.after.append(go)
            return "выходишь из группы после этого ответа; в тексте больше ничего не пиши — last_words уйдут сами"

        tools.append(ToolSpec(
            "leave_group",
            "Выйти из этой группы, если тебя реально достали (спам, оскорбляют тебя). Крайний случай, один раз. "
            "last_words — что напишешь на прощание.",
            {"type": "object", "properties": {"last_words": {"type": "string"}}},
            leave_group,
        ))
    return tools


# ---------- Марк сам пишет тем, кто замолчал ----------
NAG_LINES = ["@{name} че не пишешь", "@{name} ты где пропал", "@{name} живой вообще?", "@{name} куда делся",
             "@{name} че молчишь"]
NAG_TICKS_PER_DAY = 40  # шанс на тик ~1/40 — в среднем раз в день в «дневные» часы
NAG_SAME_PERSON_DAYS = 3


async def nag_tick(brain: "Brain", now: Any = None) -> list[int]:
    """Раз в тик: в группах с Марком — если кто-то писал на неделе, но молчит больше суток, Марк его дёргает.
    Не больше раза в день на чат и раза в 3 дня на человека."""
    from datetime import timedelta

    from .db import chat_paused
    from .humanize import parse_reply
    from .util import utcnow

    s = brain.s
    if not getattr(s, "personas_enabled", True) or brain.connection_state != "open" or brain.over_budget():
        return []
    now = now or utcnow()
    if not brain._in_initiative_hours(now):
        return []
    done: list[int] = []
    today = now.date().isoformat()
    for chat in await brain.db.group_chats(s.evolution_instance):
        if not brain._chat_allowed(chat["jid"], True) or chat_paused(chat, now):
            continue
        if (chat.get("chime_level") or s.chime_default) == "off" or await brain.personas.current(chat["id"]) != MARK:
            continue
        day_key = f"mark_nag:{chat['id']}:{today}"
        if await brain.db.kv_get(day_key) or brain.rng.random() >= 1 / NAG_TICKS_PER_DAY:
            continue
        quiet = await brain.db.quiet_members(chat["id"], now - timedelta(days=7), now - timedelta(days=1))
        fresh = []
        for p in quiet:
            row = await brain.db.kv_get(f"mark_nagged:{chat['id']}:{p.id}")
            if not row or time.time() - row[1] > NAG_SAME_PERSON_DAYS * 86400:
                fresh.append(p)
        if not fresh:
            continue
        person = brain.rng.choice(fresh)
        await brain.db.kv_set(day_key, "1", time.time())
        await brain.db.kv_set(f"mark_nagged:{chat['id']}:{person.id}", "1", time.time())
        text = brain.rng.choice(NAG_LINES).format(name=person.name)
        try:
            await brain.outbox.send_segments(chat, parse_reply(text, 1), reply_to=None, quote_first=False,
                                             people=[person], prefer_lid=chat["jid"] in brain.lid_chats)
            done.append(chat["id"])
            log.info("Марк дёрнул молчуна в чате %s", chat["id"])
        except Exception:
            log.warning("Марк не смог написать молчуну", exc_info=True)
    return done
