import asyncio
from datetime import timedelta

from bot import personas
from bot.personas import MARK, STELLA, numbers_text, parse_vote, wants_switch, winner
from bot.util import utcnow

from .conftest import GROUP, PETYA, VASYA, settle, upsert


def test_vote_parsing():
    assert parse_vote("1", MARK) == MARK and parse_vote("марк", MARK) == MARK and parse_vote(" 2 ") == STELLA
    assert parse_vote("Стелла!") == STELLA and parse_vote("1 и 2") is None and parse_vote("привет") is None
    assert parse_vote("1") == personas.MINION and parse_vote("за миньона") == personas.MINION
    assert wants_switch("смени модель") and wants_switch("стелла смени модель на марка")
    assert wants_switch("поменяй бота") and not wants_switch("смени аву")
    assert not wants_switch("надо смени модель телефона купить")
    assert winner({"a": MARK, "b": MARK, "c": STELLA}, STELLA) == MARK
    assert winner({"a": MARK, "b": STELLA}, STELLA) == STELLA and winner({}, MARK) == MARK
    assert numbers_text(1, 5) == "1\n2\n3\n4\n5" and numbers_text(3, 1) == "3\n2\n1"


def test_mark_prompt_keeps_tools_and_format(settings):
    from bot.persona import system_prompt

    stella = system_prompt(settings)
    mark = personas.mark_prompt(settings, stella)
    assert mark.startswith("Ты — Марк") and "Что ты умеешь" in mark and "<молчу>" in mark
    assert "без мата" in mark  # школьный чат — без мата и у Марка
    assert "Ты — Стелла" not in mark and "девочка-подросток" not in mark


async def test_switch_vote_changes_persona(brain):
    gate = asyncio.Event()

    async def wait_gate(_s):
        await gate.wait()

    brain.sleep = wait_gate
    await brain.handle_payload(upsert("стелла смени модель", chat=GROUP, sender=VASYA))
    await asyncio.sleep(0.05)
    assert brain.personas.voting(GROUP)
    assert any("кто будет с вами общаться" in (m.get("text") or "") for m in brain.evo.sent)
    await brain.handle_payload(upsert("1", chat=GROUP, sender=VASYA))
    await brain.handle_payload(upsert("марк", chat=GROUP, sender=PETYA, name="Петя"))
    gate.set()
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, GROUP)
    assert await brain.personas.current(chat["id"]) == MARK
    assert [m for m in brain.evo.sent if m["type"] == "delete"]  # голосование удалено
    assert any("Mark 0.1 побеждает" in (m.get("text") or "") for m in brain.evo.sent)
    assert not brain.llm.calls  # голоса — не повод отвечать моделью
    # теперь в этом чате отвечает Марк
    brain.sleep = lambda _s: asyncio.sleep(0)
    brain.llm.queue = ["ну"]
    await brain.handle_payload(upsert("стелла как дела", chat=GROUP, sender=VASYA))
    await settle(brain)
    assert brain.llm.calls and brain.llm.calls[-1]["system"].startswith("Ты — Марк")


async def test_first_contact_starts_vote(brain):
    brain.s.persona_vote_first = True
    await brain.handle_payload(upsert("стелла привет", chat=GROUP, sender=VASYA))
    await settle(brain)
    assert any("кто будет с вами общаться" in (m.get("text") or "") for m in brain.evo.sent)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, GROUP)
    assert await brain.personas.get(chat["id"]) == STELLA  # никто не голосовал — Стелла
    assert any("никто не проголосовал" in (m.get("text") or "") for m in brain.evo.sent)


async def test_write_numbers_big_goes_as_file(brain):
    async def use_tool(tools, prompt):
        await tools["write_numbers"].handler({"start": 1, "end": 90000})
        return "ну ладно"

    brain.llm.queue = [use_tool]
    await brain.handle_payload(upsert("стелла пиши от 1 до 90000", chat=VASYA, sender=VASYA))
    await settle(brain)
    docs = [m for m in brain.evo.sent if m["type"] == "media" and m.get("mediatype") == "document"]
    assert docs and docs[0]["filename"].endswith(".txt")


async def test_mark_nags_quiet_member(brain):
    brain.llm.queue = ["<молчу>"] * 5
    for text in ("йо", "как дела", "го в майн"):
        await brain.handle_payload(upsert(text, chat=GROUP, sender=VASYA))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, GROUP)
    await brain.personas.set(chat["id"], MARK)
    await brain.db.update_chat(chat["id"], chime_level="normal")
    from sqlalchemy import update

    from bot.db import messages
    async with brain.db.engine.begin() as conn:  # Вася писал 3 дня назад и замолчал
        await conn.execute(update(messages).where(messages.c.chat_id == chat["id"])
                           .values(created_at=utcnow() - timedelta(days=3)))
    brain.connection_state = "open"
    brain.rng.random = lambda: 0.0
    brain._in_initiative_hours = lambda now: True
    before = len(brain.evo.sent)
    assert await personas.nag_tick(brain) == [chat["id"]]
    nag = [m for m in brain.evo.sent[before:] if m["type"] == "text"]
    assert nag and "77011111111" in (nag[0].get("mentioned") or [])
    assert await personas.nag_tick(brain) == []  # раз в день на чат


def test_vote_lines_hidden_from_model():
    from datetime import datetime

    from bot.persona import format_transcript

    now = datetime(2026, 12, 1, 12, 0)
    rows = [{"role": "assistant", "text": personas.vote_text(), "created_at": now},
            {"role": "assistant", "text": "голосов: 2. Mark 0.1 побеждает", "created_at": now},
            {"role": "assistant", "text": "никто не проголосовал — остаётся Stella 3.0", "created_at": now},
            {"role": "assistant", "text": "привет, это снова я", "created_at": now},
            {"role": "user", "text": "1", "created_at": now, "sender_name": "Вася"}]
    lines = format_transcript(rows, {}, "Стелла", "UTC", set(), {})
    joined = "\n".join(lines)
    assert "голосование" not in joined and "побеждает" not in joined and "проголосовал" not in joined
    assert "привет, это снова я" in joined


async def test_forget_chat_history_command(brain):
    from .conftest import OWNER

    owner = f"{OWNER}@s.whatsapp.net"
    brain.llm.queue = ["ок"]
    await brain.handle_payload(upsert("стелла привет", chat=owner, sender=owner))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, owner)
    assert await brain.db.recent_messages(chat["id"], 50)
    await brain.handle_payload(upsert("стелла забудь переписку", chat=owner, sender=owner))
    await settle(brain)
    left = await brain.db.recent_messages(chat["id"], 50)
    assert [m["text"] for m in left] == ["всё, переписку забыла, начинаем с чистого листа"]


async def test_owner_switches_in_dm_and_calls(brain):
    import json
    from pathlib import Path

    from .conftest import OWNER

    owner = f"{OWNER}@s.whatsapp.net"
    await brain.handle_payload(upsert("смени на марка", chat=owner, sender=owner))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, owner)
    assert await brain.personas.current(chat["id"]) == MARK
    saved = json.loads((Path(brain.s.data_dir) / "caller" / "persona.json").read_text())
    assert saved == {"persona": "mark"}  # и звонки теперь берёт Марк
    assert any("марк" in (m.get("text") or "") for m in brain.evo.sent)
    assert personas.switch_target("стелла смени модель на стеллу") == STELLA
    assert personas.switch_target("смени на миньона") == personas.MINION
    assert wants_switch("смени на марка") and wants_switch("поменяй на стеллу")


async def test_forget_clears_her_chat_notes_and_everything(brain):
    from .conftest import OWNER

    owner = f"{OWNER}@s.whatsapp.net"
    brain.llm.queue = ["ок"]
    await brain.handle_payload(upsert("стелла привет", chat=owner, sender=owner))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, owner)
    await brain.db.update_chat(chat["id"], notes="горжусь собой кнщ тяжёлое ядро")
    person = (await brain.db.chat_members(chat["id"], limit=5))[0]
    await brain.db.add_fact(person.id, chat["id"], "любит майн", "tool", 50)
    await brain.db.update_profile(person.id, chat["id"], {"игры": "майн"})
    await brain.handle_payload(upsert("стелла забудь переписку", chat=owner, sender=owner))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, owner)
    assert not chat.get("notes")  # её заметки о чате — тоже стёрты
    assert await brain.db.get_profile(person.id, chat["id"])  # анкеты остались
    await brain.handle_payload(upsert("стелла забудь всё", chat=owner, sender=owner))
    await settle(brain)
    assert not await brain.db.get_profile(person.id, chat["id"])


def test_loose_votes():
    assert parse_vote("давай 1", MARK) == MARK and parse_vote("го 2!") == STELLA and parse_vote("за марка", MARK) == MARK
    assert parse_vote("1 и 2") is None and parse_vote("давай завтра в 1 час") is None


def test_minion_prompt(settings):
    from bot.persona import system_prompt

    p = personas.minion_prompt(settings, system_prompt(settings))
    assert p.startswith("Ты — Миньон") and "Bello" in p and "Poopaye" in p and "банан" in p.lower()
    assert "Что ты умеешь" in p and "<молчу>" in p and "Ты — Стелла" not in p


async def test_minion_replaces_mark(brain):
    from .conftest import OWNER

    brain.s.second_persona = "minion"
    owner = f"{OWNER}@s.whatsapp.net"
    await brain.handle_payload(upsert("смени на миньона", chat=owner, sender=owner))
    await settle(brain)
    chat = await brain.db.get_chat_by_jid(brain.s.evolution_instance, owner)
    assert await brain.personas.current(chat["id"]) == personas.MINION
    assert any("Bello" in (m.get("text") or "") for m in brain.evo.sent)
    brain.llm.queue = ["Bello! 🍌"]
    await brain.handle_payload(upsert("как дела", chat=owner, sender=owner))
    await settle(brain)
    assert brain.llm.calls[-1]["system"].startswith("Ты — Миньон")
    # чат, где раньше был Марк, теперь — Миньон (Марк на отдыхе)
    await brain.personas.set(chat["id"], MARK)
    assert await brain.personas.current(chat["id"]) == personas.MINION
    assert personas.vote_text(second=personas.MINION).splitlines()[1].startswith("1 — Миньон")
