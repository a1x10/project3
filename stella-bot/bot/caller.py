"""Звонки: WhatsApp Web в браузере на сервере сам берёт трубку, а говорит голосовой агент ElevenLabs.

Отдельная служба (docker compose --profile calls up -d), тот же образ, что у бота:
- виртуальный экран (Xvfb) и виртуальный звук (PulseAudio):
    call_out  — «динамик» браузера: туда идёт голос звонящего, мы его записываем (call_out.monitor);
    agent_out — сюда играем голос агента; agent_mic (= agent_out.monitor) — «микрофон» браузера;
- Chromium с web.whatsapp.com (вход — QR-код в панели; профиль хранится в data/caller/profile);
- раз в секунду: входящий звонок → «Принять» → разговор через WebSocket агента ElevenLabs →
  звонок закончился или агент попрощался → «Завершить».
- маленький HTTP (порт 8090, только внутри docker): статус, QR, скриншот — для панели бота.

Ключ — ELEVENLABS_API_KEY; агента «Стелла» служба создаёт сама (или ELEVENLABS_AGENT_ID).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

import httpx

log = logging.getLogger("stella.caller")

API = "https://api.elevenlabs.io/v1"
PORT = 8090
ACCEPT = (r"^(accept|answer|accept call|answer call|join|join call|принять|ответить|принять звонок|"
          r"ответить на звонок|присоединиться|войти в звонок)$")
END = r"^(end call|hang up|leave call|cancel call|завершить|завершить звонок|положить трубку|сбросить|отменить звонок)$"
# признак идущего звонка: кнопка «завершить» или микрофон
IN_CALL = (r"^(end call|hang up|leave call|завершить|завершить звонок|положить трубку|сбросить|mute|unmute|"
           r"mute microphone|unmute microphone|turn off microphone|turn on microphone|выключить микрофон|"
           r"включить микрофон)$")
# исходящий звонок: кнопка в шапке чата (иногда сначала меню «Голосовой / Видео»)
VOICE_CALL = (r"^(voice call|audio call|call|start voice call|аудиозвонок|голосовой звонок|позвонить|звонок|"
              r"начать аудиозвонок)$")
TIMER_JS = """() => [...document.querySelectorAll('span,div')].filter(e => e.children.length === 0
  && /^\\d{1,2}:\\d{2}$/.test((e.innerText || '').trim()) && e.getBoundingClientRect().width > 0)
  .map(e => (e.innerText || '').trim())"""
CALL_CONFIRM = (r"^(позвонить|call|call now|start call|начать звонок|начать аудиозвонок|голосовой звонок|"
                r"аудиозвонок|voice call|audio call|звонок|voice|голосовой)$")
SPOTS_JS = """() => [...document.querySelectorAll('button,[role="button"],[aria-label],[title]')].map(el => {
  const r = el.getBoundingClientRect();
  const t = (el.getAttribute('aria-label') || el.getAttribute('title') || el.innerText || '').trim();
  return r.width > 0 && r.height > 0 && t && t.length < 40 ? [t, Math.round(r.x + r.width / 2), Math.round(r.y + r.height / 2)] : null;
}).filter(Boolean)"""
# у видеозвонка в WhatsApp Web камера может быть выключена при ответе — включаем
CAMERA_ON = (r"^(turn on camera|turn camera on|start video|start camera|camera on|video on|switch on camera|"
             r"включить камеру|включить видео|камера выключена|видео выключено)$")
DECLINE = r"^(decline|decline call|reject|ignore|dismiss|отклонить|отклонить звонок|игнорировать|не сейчас)$"
USE_HERE = r"^(use here|использовать здесь)$"
FALLBACK_VOICE = "EXAVITQu4vr4xnSDxMaL"  # Sarah — стандартный голос, есть в любом аккаунте ElevenLabs
CHUNK = 3200  # 100 мс PCM 16 кГц 16 бит моно

FIND_BUTTON_JS = """(pattern) => {
  const re = new RegExp(pattern, 'i');
  const els = document.querySelectorAll('button,[role="button"],[aria-label],[title]');
  for (const el of els) {
    const own = [el.getAttribute('aria-label'), el.getAttribute('title'), el.innerText];
    // Telegram: у круглой кнопки звонка подпись лежит рядом («Accept» под кнопкой), а не в самой кнопке
    if (!own.some(t => (t || '').trim()) && el.parentElement) own.push(el.parentElement.innerText);
    for (const label of own) {
      const t = (label || '').trim();
      if (!t || t.length > 40 || !re.test(t)) continue;
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) return {x: r.x + r.width / 2, y: r.y + r.height / 2, label: t};
    }
  }
  return null;
}"""
READY_JS = """() => !!document.querySelector('#pane-side,[aria-label="Chat list"],[aria-label="Список чатов"],'
  + '[data-testid="chat-list"],[aria-label="Чаты"],[aria-label="Chats"]')"""
QR_SELECTOR = "canvas[aria-label], div[data-ref] canvas, canvas"
# Telegram Web (web.telegram.org/a): список чатов, QR входа и поле облачного пароля (двухэтапная проверка)
TG_URL = "https://web.telegram.org/a/"
TG_READY_JS = """() => !!document.querySelector('#LeftColumn .chat-list, #LeftColumn-main, .chat-list')"""
TG_QR_SELECTOR = "#auth-qr-form .qr-container, .qr-container"
TG_PASSWORD = "#sign-in-password, input[type=password]"
TG_SEARCH = "#telegram-search-input, #LeftColumn input[type=text]"

VOICE_PROMPT = """Ты — Стелла, девушка-подросток с характером. Тебе звонят в WhatsApp, и ты говоришь голосом.
Говори по-русски, коротко и живо, как в обычном телефонном разговоре: одна-две фразы, без списков и длинных
объяснений. Без мата. Эмоции — голосом и словами. Если не расслышала — переспроси.
Вообще ты ИИ (тебя создал {creator}). Сама об этом не говоришь, но если тебя всерьёз и прямо спросят, живая ли ты,
не ври — скажи с юмором, что ты ИИ-подруга. Не флиртуешь и ни с кем не «встречаешься», не просишь личные данные,
адреса и фото, не зовёшь встретиться. Если человек прощается — попрощайся и закончи разговор.
Если это видеозвонок, тебя видно в твоей комнате: стены из зелёного кирпича, стол с компьютером, полка с книгами,
на стене картина «Бобры правят миром», и у тебя есть питомец — пингвин. Попросят показать комнату — расскажи, что
тут есть (ты при этом ходишь по комнате). Можешь сказать, что сидишь за компом, читаешь, или взять пингвина."""


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


# ---------- агент ElevenLabs ----------
MARK_PROMPT = """Ты — Марк, ленивый пацан-подросток. Тебе звонят в WhatsApp, и ты говоришь голосом.
Говори по-русски, коротко и лениво, как обычный пацан по телефону: «ну», «чё», «давай», «лан». Одна-две фразы.
Без мата. Ворчишь, но помогаешь нормально. Если не расслышал — переспроси.
Вообще ты ИИ (тебя создал {creator}). Сам об этом не говоришь, но если тебя всерьёз и прямо спросят, живой ли ты,
не ври. Не флиртуешь, не просишь личные данные, адреса и фото, не зовёшь встретиться. Если человек прощается —
попрощайся и закончи разговор."""

MINION_PROMPT = """Ты — Миньон, маленький жёлтый миньон. Тебе звонят в WhatsApp, и ты говоришь голосом.
Говори по-русски, но с восторгом и словечками миньонского языка: Bello! (привет), Poopaye! (пока), Tank yu! (спасибо),
BANANAAA!, Bapple (яблоко), Kanpai! (ура). Иногда короткая фраза целиком на тарабарском, потом по-русски. Одна-две
фразы за раз, смешно и весело, обожаешь бананы. Без мата. Помогаешь по-настоящему, но по-миньонски.
Вообще ты ИИ (тебя создал {creator}). Сам об этом не говоришь, но если тебя всерьёз и прямо спросят, живой ли ты,
не ври. Не флиртуешь, не просишь личные данные, адреса и фото, не зовёшь встретиться. Если человек прощается —
скажи «Poopaye!» и закончи разговор."""

PERSONAS = {
    "minion": {"name": "Миньон (звонки WhatsApp)", "first": "Bello!! миньон слушает! бананааа?", "prompt": MINION_PROMPT,
               "voice_env": "ELEVENLABS_VOICE_MINION", "voice": "AMBVcbDUrtlxvHXHb36e"},
    "stella": {"name": "Стелла (звонки WhatsApp)", "first": "алло, это стелла", "prompt": VOICE_PROMPT,
               "voice_env": "ELEVENLABS_VOICE_STELLA", "voice": "OowtKaZH9N7iuGbsd00l"},
    "mark": {"name": "Марк (звонки WhatsApp)", "first": "алло, марк слушает", "prompt": MARK_PROMPT,
             "voice_env": "ELEVENLABS_VOICE_MARK", "voice": "g1G73EpCIdK4HUyDiLYF"},
}
FALLBACK_MARK = "TX3LPaxmHKxFdv7VOQHJ"  # Liam — стандартный


def call_persona(data_dir: Path) -> str:
    """Кто отвечает на звонки — пишет бот (команда владельца «смени на марка»), файл data/caller/persona.json."""
    try:
        value = str(json.loads((data_dir / "persona.json").read_text()).get("persona") or "")
    except (OSError, ValueError):
        value = ""
    return value if value in PERSONAS else "stella"


async def ensure_agent(http: httpx.AsyncClient, key: str, data_dir: Path, persona: str = "stella") -> str:
    """ID голосового агента для Стеллы или Марка: из data/caller/agent.json (если голос тот же) или создать нового."""
    p = PERSONAS.get(persona, PERSONAS["stella"])
    if persona == "stella" and env("ELEVENLABS_AGENT_ID"):
        return env("ELEVENLABS_AGENT_ID")
    voice = env(p["voice_env"]) or p["voice"]
    saved = data_dir / "agent.json"
    try:
        agents = json.loads(saved.read_text())
    except (OSError, ValueError):
        agents = {}
    agents = agents if isinstance(agents, dict) else {}
    mine = agents.get(persona)
    import hashlib

    prompt_hash = hashlib.sha256(p["prompt"].encode()).hexdigest()[:12]
    key_hash = hashlib.sha256(key.encode()).hexdigest()[:12]  # новый ключ — другой аккаунт: старых агентов там нет
    if (isinstance(mine, dict) and mine.get("id") and mine.get("voice") == voice and mine.get("prompt") == prompt_hash
            and mine.get("key", key_hash) == key_hash):
        return str(mine["id"])
    body = {
        "name": p["name"],
        "conversation_config": {
            "agent": {"first_message": p["first"], "language": "ru",
                      "prompt": {"prompt": (env("CALL_AGENT_PROMPT") if persona == "stella" else "")
                                 or p["prompt"].format(creator=env("BOT_CREATOR", "Алексей"))}},
            "tts": {"voice_id": voice, "model_id": "eleven_flash_v2_5"},
        },
    }
    resp = await http.post(f"{API}/convai/agents/create", json=body, headers={"xi-api-key": key})
    if resp.status_code == 400 and "voice_not_found" in resp.text:  # голос не добавлен в аккаунт — стандартный
        log.warning("звонки: голоса %s нет в аккаунте ElevenLabs — беру стандартный голос", voice)
        body["conversation_config"]["tts"]["voice_id"] = FALLBACK_MARK if persona in ("mark", "minion") else FALLBACK_VOICE
        resp = await http.post(f"{API}/convai/agents/create", json=body, headers={"xi-api-key": key})
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"ElevenLabs не создал агента ({resp.status_code}): {resp.text[:200]}")
    agent = str(resp.json().get("agent_id") or "")
    if not agent:
        raise RuntimeError("ElevenLabs не вернул agent_id")
    agents = {k: v for k, v in agents.items() if k in PERSONAS}  # старый формат {"agent_id": …} — выкидываем
    agents[persona] = {"id": agent, "voice": voice, "prompt": prompt_hash, "key": key_hash}
    saved.write_text(json.dumps(agents))
    log.warning("звонки: создан голосовой агент ElevenLabs %s (%s)", agent, persona)
    return agent


def forget_agent(data_dir: Path, persona: str) -> None:
    """Агента удалили или ключ от другого аккаунта — забыть, чтобы создать нового."""
    saved = data_dir / "agent.json"
    try:
        agents = json.loads(saved.read_text())
    except (OSError, ValueError):
        return
    if isinstance(agents, dict) and agents.pop(persona, None) is not None:
        saved.write_text(json.dumps(agents))


async def signed_url(http: httpx.AsyncClient, key: str, agent_id: str) -> str:
    resp = await http.get(f"{API}/convai/conversation/get-signed-url", params={"agent_id": agent_id},
                          headers={"xi-api-key": key})
    if resp.status_code != 200:
        raise RuntimeError(f"ElevenLabs не дал ссылку на разговор ({resp.status_code}): {resp.text[:200]}")
    return str(resp.json()["signed_url"])


# ---------- звук ----------
class Audio:
    """Запись голоса звонящего и проигрывание голоса агента через PulseAudio (parec / pacat)."""

    async def record(self, rate: int) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            "parec", "--device=call_out.monitor", "--format=s16le", f"--rate={rate}", "--channels=1",
            "--latency-msec=120", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)

    async def play(self, rate: int) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            "pacat", "--playback", "--device=agent_out", "--format=s16le", f"--rate={rate}", "--channels=1",
            "--latency-msec=150", stdin=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)


def _kill(proc: Any) -> None:
    if proc is not None and proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _rate(fmt: str, default: int = 16000) -> int:
    m = re.search(r"pcm_(\d+)", fmt or "")
    return int(m.group(1)) if m else default


def _peak(chunk: bytes) -> int:
    import array

    a = array.array("h")
    a.frombytes(chunk[: len(chunk) - len(chunk) % 2])
    return max((abs(x) for x in a), default=0)


async def bridge(url: str, audio: Any, stop: asyncio.Event, *, max_seconds: float,
                 connect: Callable[..., Any] | None = None, silence_seconds: float = 45,
                 on_text: Callable[[str, str], Awaitable[None]] | None = None) -> str:
    """Разговор: голос звонящего → агенту, голос агента → в звонок. -> почему закончился."""
    if connect is None:
        import websockets

        connect = websockets.connect
    rec = player = pump_task = None
    out_rate = 16000
    deadline = time.monotonic() + max_seconds
    stats = {"heard": 0, "said": 0, "last_sound": time.monotonic()}
    async with connect(url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "conversation_initiation_client_data"}))

        async def pump(proc: Any) -> None:
            while True:
                chunk = await proc.stdout.readexactly(CHUNK)
                if _peak(chunk) > 500:  # звонящий что-то говорит
                    stats["heard"] += 1
                    stats["last_sound"] = time.monotonic()
                await ws.send(json.dumps({"user_audio_chunk": base64.b64encode(chunk).decode()}))

        try:
            while True:
                if stop.is_set():
                    return "звонящий положил трубку"
                if time.monotonic() > deadline:
                    return "звонок длиннее лимита"
                if time.monotonic() - stats["last_sound"] > silence_seconds:
                    return f"тишина {int(silence_seconds)} с (звонящего не слышно)"
                if pump_task is not None and pump_task.done():
                    exc = pump_task.exception()
                    if exc is not None and not isinstance(exc, asyncio.IncompleteReadError):
                        log.warning("звонки: запись звука оборвалась: %s", exc)
                    return "оборвался звук"
                try:
                    raw = await asyncio.wait_for(ws.recv(), 0.5)
                except asyncio.TimeoutError:
                    continue
                except Exception:  # соединение закрыто — агент закончил разговор
                    return "агент закончил разговор"
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                kind = msg.get("type")
                if kind == "conversation_initiation_metadata":
                    meta = msg.get("conversation_initiation_metadata_event") or {}
                    out_rate = _rate(str(meta.get("agent_output_audio_format") or ""))
                    in_rate = _rate(str(meta.get("user_input_audio_format") or ""))
                    rec = await audio.record(in_rate)
                    pump_task = asyncio.ensure_future(pump(rec))
                    log.warning("звонки: агент подключился (звук от агента %s, к агенту %s)",
                                meta.get("agent_output_audio_format"), meta.get("user_input_audio_format"))
                elif kind == "audio":
                    data = base64.b64decode((msg.get("audio_event") or {}).get("audio_base_64") or "")
                    if data:
                        stats["said"] += 1
                        stats["last_sound"] = time.monotonic()
                        if stats["said"] == 1:
                            log.warning("звонки: агент заговорил — играю его голос в звонок")
                        if player is None or player.returncode is not None:
                            player = await audio.play(out_rate)
                        player.stdin.write(data)
                        await player.stdin.drain()
                elif kind == "interruption":  # звонящий перебил — сбрасываем недоигранное
                    _kill(player)
                    player = None
                elif kind == "user_transcript":
                    said = (msg.get("user_transcription_event") or {}).get("user_transcript")
                    log.warning("звонки: агент услышал: %s", str(said or "")[:120])
                    if on_text is not None and said:
                        await on_text("user", str(said))
                elif kind == "agent_response":
                    said = (msg.get("agent_response_event") or {}).get("agent_response")
                    log.warning("звонки: агент ответил: %s", str(said or "")[:120])
                    if on_text is not None and said:
                        await on_text("agent", str(said))
                elif kind == "ping":
                    event = (msg.get("ping_event") or {}).get("event_id")
                    await ws.send(json.dumps({"type": "pong", "event_id": event}))
        finally:
            log.warning("звонки: кусков голоса звонящего %d, кусков голоса агента %d", stats["heard"], stats["said"])
            if pump_task is not None:
                pump_task.cancel()
            _kill(rec)
            _kill(player)


# ---------- страница WhatsApp Web ----------
class Phone:
    """WhatsApp Web: главное окно и окна звонков (звонок может открыться отдельным окном браузера)."""

    def __init__(self, page: Any, context: Any = None, app: str = "whatsapp"):
        self.page = page
        self.context = context
        self.app = app  # whatsapp | telegram

    def pages(self) -> list[Any]:
        pages = [p for p in (self.context.pages if self.context is not None else []) if not p.is_closed()]
        return pages or [self.page]

    async def _find(self, pattern: str) -> tuple[Any, dict[str, Any]] | None:
        for page in reversed(self.pages()):  # окно звонка — обычно последнее
            try:
                found = await page.evaluate(FIND_BUTTON_JS, pattern)
            except Exception:  # окно закрылось на ходу
                continue
            if found:
                return page, found
        return None

    async def find(self, pattern: str) -> dict[str, Any] | None:
        hit = await self._find(pattern)
        return hit[1] if hit else None

    async def click(self, pattern: str) -> str | None:
        hit = await self._find(pattern)
        if not hit:
            return None
        page, found = hit
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await page.mouse.click(found["x"], found["y"])
        return str(found.get("label") or "")

    async def ready(self) -> bool:
        return bool(await self.page.evaluate(TG_READY_JS if self.app == "telegram" else READY_JS))

    async def needs_password(self) -> bool:
        """Telegram просит облачный пароль (двухэтапная проверка) после QR."""
        if self.app != "telegram":
            return False
        try:
            loc = self.page.locator(TG_PASSWORD).first
            return await loc.count() > 0 and await loc.is_visible()
        except Exception:
            return False

    async def type_password(self, password: str) -> None:
        loc = self.page.locator(TG_PASSWORD).first
        await loc.fill(password)
        await loc.press("Enter")

    async def room(self, name: str) -> bool:
        """Сказать Стелле в видеокомнате, что делать (tour, penguin, fall…). True — если комната есть."""
        ok = False
        for page in self.pages():
            try:
                ok = bool(await page.evaluate("(n) => !!(window.__stella && window.__stella.act(n))", name)) or ok
            except Exception:
                continue
        return ok

    async def diagnose(self, folder: Path) -> None:
        """Видеозвонок: скриншоты всех окон и что WhatsApp просил у камеры — в лог и в data/caller."""
        for i, page in enumerate(self.pages()):
            try:
                await page.screenshot(path=str(folder / f"call_window_{i}.png"), timeout=5000)
                info = await page.evaluate("""() => ({url: location.href, gum: window.__stellaGUM || [],
                    frames: window.__stellaFrames || 0, room: !!(window.__stella && window.__stella.room()),
                    stella: !!(window.__stella && window.__stella.room() && window.__stella.room().stella),
                    videos: [...document.querySelectorAll('video')].map(v => [v.videoWidth, v.videoHeight,
                      v.srcObject ? v.srcObject.getTracks().map(t => t.kind + ':' + t.readyState + (t.enabled ? '' : ':off')).join(',') : '-'])})""")
                log.warning("звонки: окно %d: %s", i, json.dumps(info, ensure_ascii=False)[:900])
            except Exception as exc:
                log.warning("звонки: окно %d не снять: %s", i, exc)
        log.warning("звонки: кнопки в окнах: %s", (await self.buttons())[:80])

    async def press(self, labels: list[str]) -> str | None:
        """Нажать кнопку «по-настоящему» — через сам элемент (Playwright сам доскроллит и дождётся),
        а не по координатам: поверх кнопки бывает прозрачный слой, который съедает клик."""
        for page in reversed(self.pages()):
            for label in labels:
                for sel in (f'[aria-label="{label}"]', f'[title="{label}"]', f'button:has-text("{label}")'):
                    loc = page.locator(sel).first
                    try:
                        if await loc.count() and await loc.is_visible():
                            await loc.click(timeout=4000)
                            return label
                    except Exception:
                        continue
        return None

    async def spots(self) -> list[tuple[int, str, int, int]]:
        """Все видимые кнопки: (окно, подпись, x, y) — чтобы найти ту, что появилась после клика."""
        out: list[tuple[int, str, int, int]] = []
        for i, page in enumerate(self.pages()):
            try:
                out += [(i, t, x, y) for t, x, y in await page.evaluate(SPOTS_JS)]
            except Exception:
                continue
        return out

    async def click_spot(self, spot: tuple[int, str, int, int]) -> None:
        pages = self.pages()
        page = pages[spot[0]] if spot[0] < len(pages) else pages[-1]
        await page.mouse.click(spot[2], spot[3])

    async def _timers(self) -> set[str]:
        out: set[str] = set()
        for i, page in enumerate(self.pages()):
            try:
                out |= {f"{i}:{t}" for t in await page.evaluate(TIMER_JS)}
            except Exception:
                continue
        return out

    async def connected(self) -> bool:
        """Исходящий звонок взяли: пошёл таймер разговора — цифры «0:01, 0:02…» меняются каждую секунду
        (время в списке чатов «12:30» стоит на месте — его не путаем)."""
        before = await self._timers()
        await asyncio.sleep(1.2)
        return bool((await self._timers()) - before)

    async def room_sleep(self) -> None:
        for page in self.pages():
            try:
                await page.evaluate("() => window.__stella && window.__stella.sleep()")
            except Exception:
                continue

    async def video(self) -> bool:
        """Идёт видеозвонок: WhatsApp попросил камеру (её подменяет комната)."""
        for page in self.pages():
            try:
                if await page.evaluate("() => !!window.__stellaVideo"):
                    return True
            except Exception:
                continue
        return False

    async def ringing(self) -> bool:
        """Входящий звонок: есть и «Принять», и «Отклонить» (просто «Ответить» в меню сообщения — не звонок)."""
        return await self.find(ACCEPT) is not None and await self.find(DECLINE) is not None

    async def in_call(self) -> bool:
        return await self.find(IN_CALL) is not None

    async def qr_png(self) -> bytes | None:
        loc = self.page.locator(TG_QR_SELECTOR if self.app == "telegram" else QR_SELECTOR).first
        try:
            if await loc.count() == 0 or not await loc.is_visible():
                return None
            return await loc.screenshot(timeout=3000)
        except Exception:
            return None

    async def screenshot(self) -> bytes:
        """Последнее окно (во время звонка — окно звонка)."""
        return await self.pages()[-1].screenshot(timeout=5000)

    async def search_type(self, text: str) -> bool:
        box = self.page.locator(TG_SEARCH).first
        try:
            await box.click(timeout=5000)
            await box.fill(text, timeout=5000)
            return True
        except Exception:
            return False

    async def search_results(self) -> list[dict[str, Any]]:
        """Видимые результаты поиска Telegram: центр для клика и текст."""
        return await self.page.evaluate("""() => {
          const out = [];
          for (const el of document.querySelectorAll('#LeftColumn .ListItem, .LeftSearch .ListItem, .search-result')) {
            const target = el.querySelector('.ListItem-button') || el;
            const r = target.getBoundingClientRect();
            if (!r.width || !r.height) continue;
            const x = r.x + r.width / 2, y = r.y + r.height / 2;
            const top = document.elementFromPoint(x, y);
            if (!top || !el.contains(top)) continue;
            const text = (el.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
            if (text && !out.some(o => o.text === text)) out.push({xy: [x, y], text});
          }
          return out;
        }""")

    async def chat_has_nick(self, nick: str) -> bool | None:
        """Открытый чат — тот ли это @ник? Открываем профиль из шапки и ищем ник. None — профиль не открылся."""
        xy = await self.page.evaluate("""() => {
          for (const el of document.querySelectorAll('.MiddleHeader .ChatInfo, .MiddleHeader .chat-info-wrapper, #MiddleColumn .ChatInfo')) {
            const r = el.getBoundingClientRect();
            if (r.width && r.height) return [r.x + r.width / 2, r.y + r.height / 2];
          }
          return null;
        }""")
        if not xy:
            return None
        pat = re.compile(r"(?<![\w])" + re.escape(nick.lower()) + r"(?![\w])")

        async def count() -> int:
            return len(pat.findall((await self.page.evaluate("() => document.body.innerText || ''")).lower()))

        before = await count()  # ник мог уже быть на экране (в результатах поиска) — нужен НОВЫЙ, из профиля
        await self.page.mouse.click(xy[0], xy[1])
        for _ in range(6):
            await asyncio.sleep(0.5)
            if await count() > before:
                await self.page.keyboard.press("Escape")
                return True
        await self.page.keyboard.press("Escape")
        return False

    async def search_open(self, nick: str) -> bool:
        """Telegram Web: найти @ник через поиск и открыть чат. Жмём только результат, где написано «@ник»."""
        if not await self.search_type(nick):
            return False
        seen: list[str] = []
        for _ in range(12):
            await asyncio.sleep(1)
            hit = await self.page.evaluate("""(nick) => {
              const want = '@' + nick.toLowerCase();
              const seen = [];
              for (const el of document.querySelectorAll('#LeftColumn *, .LeftSearch *, .search-result *')) {
                // в результате «@ник, last seen …», а подсветка совпадения дробит ник на части —
                // берём весь текст элемента: он должен начинаться ровно с «@ник» (дальше не буква/цифра)
                const t = (el.textContent || '').trim().toLowerCase();
                if (!t.startsWith(want) || /[\\w]/.test(t.charAt(want.length))) continue;
                const item = el.closest('.ListItem, .chat-item-clickable, [role="button"], a, li') || el;
                const target = item.querySelector('.ListItem-button') || item;
                const r = target.getBoundingClientRect();
                const x = r.x + r.width / 2, y = r.y + r.height / 2;
                // Telegram держит невидимые копии списков (анимации) — жмём только то, что реально под мышью
                const top = r.width && r.height ? document.elementFromPoint(x, y) : null;
                seen.push(`${t.slice(0, 30)} @${Math.round(x)},${Math.round(y)} ${top && item.contains(top) ? 'видно' : 'скрыто'}`);
                if (top && item.contains(top)) return {xy: [x, y], seen};
              }
              return {xy: null, seen};
            }""", nick)
            seen = hit["seen"] or seen
            if hit["xy"]:
                await self.page.mouse.click(hit["xy"][0], hit["xy"][1])  # настоящий клик мышью
                log.warning("пранк: в поиске нашла @%s… и нажала", nick[:3])
                return True
        log.warning("пранк: в поиске @%s… не нажался; совпадения: %s", nick[:3], seen[:6])
        return False

    async def buttons(self) -> list[str]:
        """Подписи всех кнопок во всех окнах — для логов, если звонок не распознался."""
        out: list[str] = []
        for page in self.pages():
            try:
                out += await page.evaluate("""() => [...document.querySelectorAll('button,[role="button"]')]
                  .map(e => (e.getAttribute('aria-label') || e.getAttribute('title') || e.innerText || '').trim())
                  .filter(t => t && t.length < 40).slice(0, 60)""")
            except Exception:
                continue
        return out


# ---------- служба ----------
@dataclass
class Caller:
    data_dir: Path
    key: str = ""
    audio: Any = field(default_factory=Audio)
    phone: Phone | None = None
    state: str = "starting"  # starting | need_qr | ready | in_call | off | error
    detail: str = ""
    enabled: bool = True
    calls: list[dict[str, Any]] = field(default_factory=list)
    max_minutes: float = 10
    max_per_day: int = 30
    last_tick: float = field(default_factory=time.monotonic)  # последняя удачная проверка браузера
    prank_only: bool = False  # пранк-линия: входящие не берёт, только звонит с пранками
    _hinted: float = -1e9
    ctx: Any = None
    room_ready: bool = False
    _skipped: float = -1e9

    def __post_init__(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        try:
            saved = json.loads((self.data_dir / "state.json").read_text())
            self.enabled = bool(saved.get("enabled", True))
        except (OSError, ValueError):
            pass

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        (self.data_dir / "state.json").write_text(json.dumps({"enabled": on}))

    def today_calls(self) -> int:
        """Сколько звонков сегодня состоялось (неудачные попытки взять трубку — не в счёт)."""
        day = time.strftime("%Y-%m-%d")
        return sum(1 for c in self.calls if c.get("day") == day and c.get("connected"))

    def status(self) -> dict[str, Any]:
        return {"state": self.state, "detail": self.detail, "enabled": self.enabled,
                "has_key": bool(self.key), "today": self.today_calls(), "recent": self.calls[-10:],
                "video_room": self.room_ready}

    async def tick(self) -> None:
        phone = self.phone
        if phone is None:
            return
        await phone.click(USE_HERE)  # «WhatsApp открыт в другом окне» — забираем себе
        ringing = await phone.ringing()  # звонок ищем всегда — даже если главный экран не узнали
        if self.prank_only:
            return await self.prank_line_tick(ringing)
        if not ringing and await phone.find(ACCEPT) is not None and time.monotonic() - self._hinted > 30:
            self._hinted = time.monotonic()
            log.warning("звонки: вижу «Принять», но нет «Отклонить» — кнопки: %s", await phone.buttons())
        tg = phone.app == "telegram"
        if not ringing and not await phone.ready():
            if await phone.needs_password():
                self._set("need_password", "Telegram просит облачный пароль — введи его в панели")
            elif await phone.qr_png():
                self._set("need_qr", "отсканируй QR в Telegram: Настройки → Устройства → Подключить устройство"
                          if tg else "отсканируй QR-код номером Стеллы")
            else:
                self._set("starting", "Telegram Web загружается" if tg else "WhatsApp Web загружается")
            return
        if not ringing and self.enabled and await self.prank_tick():
            return
        if not ringing:
            self._set("ready" if self.enabled else "off", "жду звонков" if self.enabled else "звонки выключены")
            if (not self.room_ready and not self.prank_only and self.ctx is not None
                    and model_path(self.data_dir).exists()):
                self.room_ready = await install_room(self.ctx, self.data_dir)  # модель прислали — включаем видео
                if self.room_ready:
                    await phone.page.reload()
            return
        if not self.enabled:
            return self._skip("звонят, но звонки выключены (кнопка в панели)")
        if not self.key:
            return self._skip("звонят, но нет ключа ElevenLabs (ELEVENLABS_API_KEY)")
        if self.today_calls() >= self.max_per_day:
            return self._skip(f"звонят, но на сегодня лимит {self.max_per_day} звонков (CALL_MAX_PER_DAY)")
        log.warning("звонки: входящий звонок")
        await self.handle_call()

    def _skip(self, reason: str) -> None:
        """Звонок не берём — причину в лог (не чаще раза в 30 с), чтобы было видно, почему."""
        self.detail = reason
        if time.monotonic() - self._skipped > 30:
            self._skipped = time.monotonic()
            log.warning("звонки: %s", reason)

    # ---------- пранк: позвонить и включить запись владельца ----------
    def prank_job(self) -> tuple[dict[str, Any], Path] | None:
        job = self.data_dir / "prank" / "job.json"
        try:
            data = json.loads(job.read_text())
        except (OSError, ValueError):
            return None
        audio = self.data_dir / "prank" / str(data.get("audio") or "")
        if not data.get("number") or not audio.is_file():
            job.unlink(missing_ok=True)
            return None
        return data, audio

    async def run_prank(self, number: str, audio: Path, record_to: Path | None = None) -> str:
        """Набрать номер в WhatsApp Web, дождаться ответа, проиграть запись в звонок, положить трубку."""
        phone = self.phone
        assert phone is not None
        pcm = await asyncio.to_thread(decode_audio, audio)
        seconds = len(pcm) / (PRANK_RATE * 2)
        page = phone.page
        if phone.app == "telegram":
            failed = await self._dial_telegram(number)
            if failed:
                return failed
            return await self._after_dial(number, pcm, seconds, record_to)
        await page.goto(f"https://web.whatsapp.com/send?phone={number}&text=", wait_until="domcontentloaded",
                        timeout=60000)
        for _ in range(40):  # чат открылся (или WhatsApp сказал, что номера нет)
            await asyncio.sleep(1)
            body = (await page.evaluate("() => document.body.innerText || ''"))[:4000].lower()
            if "invalid" in body or "недействит" in body or "не зарегистр" in body:
                return "номера нет в WhatsApp"
            if await phone.find(VOICE_CALL):
                break
        else:
            log.warning("пранк: не нашла кнопку звонка; кнопки: %s", (await phone.buttons())[:60])
            return "не нашла кнопку звонка в чате"
        before = set(await phone.spots())
        text_before = await page.evaluate("() => document.body.innerText || ''")
        pressed = await phone.press(["Аудиозвонок", "Голосовой звонок", "Voice call", "Audio call", "Позвонить"])
        if not pressed:
            await phone.click(VOICE_CALL)
        await asyncio.sleep(1.5)
        for _ in range(8):  # окно звонка может открыться не сразу
            if len(phone.pages()) > 1 or await phone.in_call():
                break
            await asyncio.sleep(0.5)
        text_after = await page.evaluate("() => document.body.innerText || ''")
        new_text = [ln for ln in text_after.splitlines() if ln.strip() and ln not in text_before.splitlines()]
        log.warning("пранк: нажала «%s»; окон %d; новый текст на экране: %s", pressed or "по координатам",
                    len(phone.pages()), new_text[:10])
        # новый WhatsApp Web: по «Аудиозвонок» открывается окошко с кнопкой «Позвонить» — жмём именно НОВУЮ кнопку
        # (повторный клик по «Аудиозвонок» закрывал окошко, и звонок не начинался)
        fresh = [sp for sp in await phone.spots() if sp not in before]
        log.warning("пранк: после «Аудиозвонок» появились кнопки: %s", [sp[1] for sp in fresh][:30])
        confirm = next((sp for sp in fresh if re.search(CALL_CONFIRM, sp[1], re.I)), None)
        if confirm:
            await phone.click_spot(confirm)
            log.warning("пранк: нажала «%s»", confirm[1])
        log.warning("пранк: звоню %s…", number[:4] + "…")
        await asyncio.sleep(2)
        log.warning("пранк: после набора — окон %d, кнопки: %s", len(phone.pages()), (await phone.buttons())[:60])
        try:
            await phone.pages()[-1].screenshot(path=str(self.data_dir / "prank_dial.png"), timeout=5000)
            if len(phone.pages()) > 1:
                await phone.pages()[0].screenshot(path=str(self.data_dir / "prank_dial_main.png"), timeout=5000)
        except Exception:
            pass
        return await self._after_dial(number, pcm, seconds, record_to)

    async def _dial_telegram(self, nick: str) -> str | None:
        """Открыть чат по нику в Telegram Web и нажать «Позвонить». None — звонок пошёл, иначе — почему нет."""
        phone = self.phone
        assert phone is not None
        nick = nick.lstrip("@")
        if not re.fullmatch(r"[A-Za-z][\w]{3,31}", nick):
            return "странный ник Telegram"
        page = phone.page
        call_re = r"^(call|voice call|start call|позвонить|звонок|аудиозвонок)$"
        more_re = r"^(more|more actions|ещё|еще|другие действия|дополнительно)$"
        found = False

        async def call_button(wait: int) -> bool | str:
            for _ in range(wait):
                await asyncio.sleep(1)
                body = (await page.evaluate("() => document.body.innerText || ''"))[:6000].lower()
                if "doesn't seem to exist" in body or "не существует" in body or "username not found" in body:
                    return "нет"
                if await phone.find(call_re):
                    return True
                # узкое окно: «Позвонить» спрятана в меню «⋮» в шапке чата
                if await phone.click(more_re):
                    await asyncio.sleep(0.8)
                    if await phone.find(call_re):
                        return True
                    await page.keyboard.press("Escape")
            return False

        # поиск Telegram (ссылки #@ник и tgaddr Telegram Web не открывает); жмём только результат с именно @ником
        for _ in range(3):  # закрыть истории/всплывашки, если открылись
            await page.keyboard.press("Escape")
            await asyncio.sleep(0.3)
        if await phone.search_open(nick):
            res = await call_button(15)
            if res == "нет":
                return "такого ника нет в Telegram"
            found = bool(res)
        else:
            # человек уже есть в чатах — Telegram показывает его без «@ника» (только имя). Открываем найденные
            # результаты по очереди и сверяем ник в профиле, чтобы не позвонить не тому
            cands = await phone.search_results()
            log.warning("пранк: результаты поиска: %s", [c["text"] for c in cands][:6])
            for i, cand in enumerate(cands[:4]):
                if i:
                    await phone.search_type(nick)
                    await asyncio.sleep(2)
                    again = await phone.search_results()
                    cand = next((c for c in again if c["text"] == cand["text"]), None)
                    if cand is None:
                        continue
                await page.mouse.click(cand["xy"][0], cand["xy"][1])
                if await call_button(8) is not True:
                    continue
                same = await phone.chat_has_nick(nick)
                log.warning("пранк: «%s» — ник в профиле %s", cand["text"][:20],
                            {True: "совпал", False: "другой", None: "не проверить"}[same])
                if same or (same is None and len(cands) == 1):
                    found = True
                    break
        if not found:
            log.warning("пранк: через поиск @%s… кнопки звонка нет; кнопки: %s", nick[:3], (await phone.buttons())[:60])
        if not found:
            try:
                await page.screenshot(path=str(self.data_dir / "prank_dial.png"), timeout=5000)
            except Exception:
                pass
            return "не нашла кнопку звонка — скриншот в панели «Звонки в Telegram» → «Скриншот последнего набора»"
        await phone.click(call_re)
        log.warning("пранк: звоню в Telegram @%s…", nick[:3] + "…")
        await asyncio.sleep(2)
        try:
            await page.screenshot(path=str(self.data_dir / "prank_dial.png"), timeout=5000)
        except Exception:
            pass
        body = (await page.evaluate("() => document.body.innerText || ''"))[:6000].lower()
        if "privacy" in body or "приватност" in body or "can't call" in body or "не можете позвонить" in body:
            await phone.click(r"^(ok|ок|close|закрыть)$")
            return "человек запретил звонки в настройках приватности"
        return None

    async def _after_dial(self, number: str, pcm: bytes, seconds: float, record_to: Path | None) -> str:
        """Номер набран: ждём ответа, играем запись, слушаем реакцию, кладём трубку, собираем запись."""
        phone = self.phone
        assert phone is not None
        for _ in range(28):  # ждём ответа до минуты (каждая проверка ~2 с); раньше времени не бросаем
            if await phone.connected():
                break
            await asyncio.sleep(1)
        else:
            await phone.click(END) or await phone.click(r"^(cancel|cancel call|отмена|отменить|отменить звонок)$")
            return "не ответили за минуту"
        log.warning("пранк: ответили — включаю запись (%.0f с)", seconds)
        heard = bytearray()  # голос друга (что идёт из звонка) — для записи владельцу
        rec = await self.audio.record(PRANK_RATE) if record_to is not None else None

        async def listen() -> None:
            while rec is not None:
                chunk = await rec.stdout.read(PRANK_RATE // 5)
                if not chunk:
                    return
                heard.extend(chunk)

        listener = asyncio.ensure_future(listen())
        player = await self.audio.play(PRANK_RATE)
        result = "запись проиграна целиком"
        try:
            player.stdin.write(pcm)
            await player.stdin.drain()
            waited = 0.0
            while waited < seconds + PRANK_REACTION:  # после записи — ещё послушать реакцию
                await asyncio.sleep(0.5)
                waited += 0.5
                if not await phone.in_call():
                    result = ("друг положил трубку раньше конца записи 😄" if waited < seconds
                              else "запись проиграна, друг положил трубку")
                    break
        finally:
            _kill(player)
            listener.cancel()
            _kill(rec)
        if await phone.in_call():
            await phone.click(END)
        if record_to is not None and heard:
            try:
                ogg = await asyncio.to_thread(mix_to_voice, pcm, bytes(heard))
                record_to.write_bytes(ogg)
                log.warning("пранк: запись разговора готова (%d КБ)", len(ogg) // 1024)
            except Exception as exc:
                log.warning("пранк: запись разговора не собралась: %s", exc)
        return result

    async def prank_tick(self) -> bool:
        found = self.prank_job()
        if not found:
            return False
        data, audio = found
        (self.data_dir / "prank" / "job.json").unlink(missing_ok=True)
        record = {"day": time.strftime("%Y-%m-%d"), "at": time.strftime("%H:%M"), "seconds": 0, "result": ""}
        self.calls.append(record)
        started = time.monotonic()
        self._set("in_call", "пранк-звонок")
        results = self.data_dir / "prank" / "results"
        results.mkdir(parents=True, exist_ok=True)
        stamp = str(int(time.time() * 1000))
        voice = results / f"{stamp}.ogg"
        try:
            alarm = bool(data.get("alarm"))
            label = "🚨 тревожный звонок тебе" if alarm else "пранк"
            record["result"] = f"{label}: " + await self.run_prank(str(data["number"]), audio,
                                                                  record_to=None if alarm else voice)
        except Exception as exc:
            log.warning("пранк не получился: %s", exc)
            record["result"] = f"пранк: ошибка {str(exc)[:120]}"
        finally:
            record["seconds"] = int(time.monotonic() - started)
            audio.unlink(missing_ok=True)
            # итог (и запись, если есть) — боту: он пришлёт владельцу в личку
            (results / f"{stamp}.json").write_text(json.dumps({
                "chat_id": data.get("chat_id"), "result": record["result"],
                "voice": voice.name if voice.exists() else ""}, ensure_ascii=False))
            if self.phone is not None:
                try:
                    await self.phone.page.goto(TG_URL if self.phone.app == "telegram" else "https://web.whatsapp.com/",
                                               wait_until="domcontentloaded")
                except Exception:
                    pass
        log.warning("звонки: %s", record["result"])
        return True

    async def prank_line_tick(self, ringing: bool) -> None:
        """Пранк-линия: входящие не берём (пусть звонят и сбрасываются), только задания на пранк."""
        phone = self.phone
        assert phone is not None
        if not ringing and not await phone.ready():
            qr = await phone.qr_png()
            self._set("need_qr" if qr else "starting",
                      "отсканируй QR-код вторым номером (для пранков)" if qr else "WhatsApp Web загружается")
            return
        if ringing:
            self._set("ready", "звонят на пранк-линию — не беру")
            return
        if await self.prank_tick():
            return
        self._set("ready", "жду пранков")

    def stuck(self) -> bool:
        """Проверки браузера давно не удаются. Во время разговора ждём дольше: звонок обрывать нельзя."""
        limit = (self.max_minutes + 20) * 60 if self.state == "in_call" else 300
        return time.monotonic() - self.last_tick > limit

    def _set(self, state: str, detail: str) -> None:
        if state != self.state:
            log.warning("звонки: состояние — %s (%s)", state, detail)
        self.state, self.detail = state, detail

    async def handle_call(self) -> None:
        phone = self.phone
        assert phone is not None
        label = await phone.click(ACCEPT)
        log.warning("звонки: беру трубку (%s)", label)
        started = time.monotonic()
        record = {"day": time.strftime("%Y-%m-%d"), "at": time.strftime("%H:%M"), "seconds": 0, "result": ""}
        self.calls.append(record)
        self.calls[:] = self.calls[-200:]
        for _ in range(10):  # ждём, пока звонок соединится
            if await phone.in_call():
                break
            await asyncio.sleep(0.5)
        else:
            log.warning("звонки: после «Принять» не вижу кнопок звонка; кнопки на экране: %s", await phone.buttons())
            if await phone.find(ACCEPT) is not None:
                record["result"] = "не получилось взять трубку"
                return
            log.warning("звонки: «Принять» пропало — считаю, что звонок идёт (закончу по тишине)")
        record["connected"] = True
        self.state, self.detail = "in_call", "говорю"
        stop = asyncio.Event()

        async def watch() -> None:
            misses, seen = 0, False
            while not stop.is_set():
                await asyncio.sleep(1)
                now_in = await phone.in_call()
                seen = seen or now_in
                misses = 0 if now_in else misses + 1
                if seen and misses >= 3:  # 3 секунды подряд нет звонка — положили трубку
                    stop.set()  # (если кнопки звонка так и не нашлись — конец по тишине)

        watcher = asyncio.ensure_future(watch())
        try:
            video = False
            for _ in range(4):  # видеозвонок? WhatsApp просит камеру сразу после ответа
                if await phone.video():
                    video = True
                    break
                await asyncio.sleep(0.5)
            async with httpx.AsyncClient(timeout=30) as http:
                persona = "stella" if video else call_persona(self.data_dir)  # на видео — всегда Стелла
                log.warning("звонки: %s, отвечает %s", "видеозвонок" if video else "голосовой звонок",
                            {"mark": "Марк", "minion": "Миньон"}.get(persona, "Стелла"))
                agent = await ensure_agent(http, self.key, self.data_dir, persona)
                try:
                    url = await signed_url(http, self.key, agent)
                except RuntimeError as exc:
                    if "(404)" not in str(exc) or (persona == "stella" and env("ELEVENLABS_AGENT_ID")):
                        raise
                    log.warning("звонки: агента %s нет в аккаунте ElevenLabs (сменили ключ?) — создаю заново", agent)
                    forget_agent(self.data_dir, persona)
                    agent = await ensure_agent(http, self.key, self.data_dir, persona)
                    url = await signed_url(http, self.key, agent)
            if video:
                await phone.room("greet")  # встаёт, подходит к камере, машет: «о, ты тут»

                async def camera_check() -> None:
                    await asyncio.sleep(4)
                    label = await phone.click(CAMERA_ON)
                    if label:
                        log.warning("звонки: камера была выключена — включила (%s)", label)
                    await phone.diagnose(self.data_dir)

                asyncio.ensure_future(camera_check())

            async def on_text(who: str, text: str) -> None:
                action = room_action(text) if video else None
                if action:
                    log.warning("звонки: в комнате — %s", action)
                    await phone.room(action)

            record["result"] = await bridge(url, self.audio, stop, max_seconds=self.max_minutes * 60,
                                            on_text=on_text)
        except Exception as exc:
            log.warning("звонки: агент ElevenLabs не подключился — кладу трубку: %s", exc)
            record["result"] = f"ошибка: {str(exc)[:150]}"
            self.detail = record["result"]
        finally:
            watcher.cancel()
            if await phone.in_call():
                await phone.click(END)
            await phone.room_sleep()  # звонок кончился — комната не рисуется, процессор свободен
            record["seconds"] = int(time.monotonic() - started)
            log.warning("звонки: звонок закончился за %d с — %s", record["seconds"], record["result"])


PRANK_RATE = 48000
PRANK_MAX_SECONDS = 120
PRANK_REACTION = 15  # секунд после записи — слушаем реакцию друга


def mix_to_voice(prank: bytes, heard: bytes) -> bytes:
    """Пранк + голос друга (оба PCM 16 бит моно 48 кГц, с начала разговора) -> голосовое OGG/Opus."""
    import numpy as np

    a = np.frombuffer(prank[: len(prank) - len(prank) % 2], dtype=np.int16).astype(np.int32)
    b = np.frombuffer(heard[: len(heard) - len(heard) % 2], dtype=np.int16).astype(np.int32)
    n = max(len(a), len(b))
    mix = np.zeros(n, dtype=np.int32)
    mix[: len(a)] += a
    mix[: len(b)] += b
    mix = np.clip(mix, -32768, 32767).astype(np.int16).tobytes()
    res = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "s16le", "-ar",
                          str(PRANK_RATE), "-ac", "1", "-i", "pipe:0", "-c:a", "libopus", "-b:a", "32k",
                          "-application", "voip", "-f", "ogg", "pipe:1"], input=mix, capture_output=True, timeout=120)
    if res.returncode != 0 or not res.stdout.startswith(b"OggS"):
        raise RuntimeError("ffmpeg не собрал голосовое")
    return res.stdout


def decode_audio(path: Path) -> bytes:
    """Любое аудио (голосовое ogg, mp3, m4a…) -> PCM 16 бит моно 48 кГц, не длиннее 2 минут."""
    res = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path),
                          "-t", str(PRANK_MAX_SECONDS), "-f", "s16le", "-ac", "1", "-ar", str(PRANK_RATE), "pipe:1"],
                         capture_output=True, timeout=120)
    if res.returncode != 0 or not res.stdout:
        raise RuntimeError("запись не читается: " + (res.stderr or b"").decode(errors="replace")[:150])
    return res.stdout


# ---------- запуск на сервере ----------
def _run(*cmd: str, check: bool = True) -> None:
    subprocess.run(list(cmd), check=check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)


def _clean_leftovers(display: str) -> None:
    """После падения в контейнере остаются хвосты: замок экрана Xvfb, живой или «мёртвый» PulseAudio. Убираем."""
    import glob
    import shutil

    num = display.lstrip(":")
    for cmd in (["pkill", "-f", f"Xvfb {display}"], ["pulseaudio", "--kill"], ["pkill", "-x", "pulseaudio"]):
        try:  # pkill может не быть в образе — не беда
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
    time.sleep(0.5)
    for path in [f"/tmp/.X{num}-lock", f"/tmp/.X11-unix/X{num}", *glob.glob("/tmp/pulse-*"),
                 *glob.glob(os.path.expanduser("~/.config/pulse/*-runtime")),
                 *glob.glob(os.path.expanduser("~/.config/pulse/*.pid"))]:
        try:
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
        except OSError:
            pass


def _sinks() -> str:
    res = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True)
    res_src = subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True)
    return res.stdout + res_src.stdout


def setup_display_and_sound() -> None:
    os.environ.setdefault("DISPLAY", ":99")
    _clean_leftovers(os.environ["DISPLAY"])
    subprocess.Popen(["Xvfb", os.environ["DISPLAY"], "-screen", "0", "960x720x24", "-nolisten", "tcp"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _run("pulseaudio", "--start", "--exit-idle-time=-1", "--disallow-exit", check=False)
    for _ in range(40):
        if subprocess.run(["pactl", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("PulseAudio не запустился")
    have = _sinks()  # уже настроено (служба перезапустилась без перезапуска контейнера) — второй раз не создаём
    if "call_out" not in have:
        _run("pactl", "load-module", "module-null-sink", "sink_name=call_out")
    if "agent_out" not in have:
        _run("pactl", "load-module", "module-null-sink", "sink_name=agent_out")
    if "agent_mic" not in have:
        _run("pactl", "load-module", "module-remap-source", "master=agent_out.monitor", "source_name=agent_mic")
    _run("pactl", "set-default-sink", "call_out")
    _run("pactl", "set-default-source", "agent_mic")
    log.warning("звонки: экран и звук готовы")


ROOM_JS = Path(__file__).parent / "static" / "callroom.js"


def model_path(data_dir: Path) -> Path:
    return data_dir / "stella.vrm"


async def install_room(ctx: Any, data_dir: Path) -> bool:
    """Видеозвонки: камера = 3D-комната со Стеллой. Без модели (data/caller/stella.vrm) — не ставим."""
    model = model_path(data_dir)
    if not model.exists() or not ROOM_JS.exists():
        log.warning("звонки: модели Стеллы для видео нет (пришли .vrm Стелле в личку) — видео без комнаты")
        return False

    async def serve_model(route: Any) -> None:
        await route.fulfill(path=str(model), content_type="model/gltf-binary")

    await ctx.route("**/__stella/stella.vrm", serve_model)
    await ctx.add_init_script(path=str(ROOM_JS))
    log.warning("звонки: видеокомната со Стеллой включена")
    return True


# что она делает в комнате по словам в разговоре (своим и звонящего)
ROOM_ACTIONS = [
    (r"комнат|экскурс|где ты живёшь|где ты живешь|покажи.*(где|что у тебя)", "tour"),
    (r"пингвин", "penguin"),
    (r"упад|упал|свалил", "fall"),
    (r"чита|книг", "read"),
    (r"монитор|компьютер|комп\b|код", "monitor"),
    (r"телефон|трубк", "phone"),
    (r"помаши|помахай|привет", "wave"),
    (r"улыбн|улыбк", "smile"),
]


def room_action(text: str) -> str | None:
    t = (text or "").lower()
    for pattern, action in ROOM_ACTIONS:
        if re.search(pattern, t):
            return action
    return None


def make_app(caller: Caller) -> Any:
    from fastapi import FastAPI, Header, HTTPException

    app = FastAPI()
    token = env("WEBHOOK_SECRET")

    def check(x_caller_token: str | None) -> None:
        if token and x_caller_token != token:
            raise HTTPException(403)

    def data_url(png: bytes | None) -> str:
        return "data:image/png;base64," + base64.b64encode(png).decode() if png else ""

    @app.get("/health")
    async def health() -> dict[str, Any]:
        if caller.stuck():  # браузер завис или упал — Docker пометит, сторож перезапустит
            raise HTTPException(503, "браузер не отвечает")
        return {"ok": True}

    @app.get("/status")
    async def status(x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        check(x_caller_token)
        out = caller.status()
        if caller.state == "need_qr" and caller.phone is not None:
            out["qr"] = data_url(await caller.phone.qr_png())
        return out

    @app.get("/screenshot")
    async def screenshot(x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        check(x_caller_token)
        if caller.phone is None:
            raise HTTPException(503, "браузер ещё не запущен")
        return {"png": data_url(await caller.phone.screenshot())}

    @app.get("/last_dial")
    async def last_dial(x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        check(x_caller_token)
        shot = caller.data_dir / "prank_dial.png"
        return {"png": data_url(shot.read_bytes()) if shot.exists() else ""}

    @app.post("/enable")
    async def enable(body: dict[str, Any], x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        check(x_caller_token)
        caller.set_enabled(bool(body.get("on")))
        return caller.status()

    @app.post("/password")
    async def password(body: dict[str, Any], x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        """Облачный пароль Telegram при входе: вводим в поле и сразу забываем (не храним и не пишем в лог)."""
        check(x_caller_token)
        pw = str(body.get("password") or "")
        if caller.phone is None or not pw or len(pw) > 256:
            raise HTTPException(400, "нет пароля")
        if not await caller.phone.needs_password():
            raise HTTPException(409, "пароль сейчас не спрашивают")
        await caller.phone.type_password(pw)
        return caller.status()

    @app.post("/reload")
    async def reload(x_caller_token: str | None = Header(None)) -> dict[str, Any]:
        check(x_caller_token)
        if caller.phone is not None:
            await caller.phone.page.reload()
        return caller.status()

    return app


async def main() -> None:
    import uvicorn
    from playwright.async_api import async_playwright

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    line = env("CALLER_LINE", "caller")  # caller — Стелла; prankline — второй номер только для пранков
    app = env("CALLER_APP") or ("telegram" if line.startswith("tg") else "whatsapp")  # tgcalls — звонки в Telegram
    data = Path(env("DATA_DIR", "data")) / line
    caller = Caller(data, key=env("ELEVENLABS_API_KEY"), max_minutes=float(env("CALL_MAX_MINUTES", "10") or 10),
                    max_per_day=int(env("CALL_MAX_PER_DAY", "30") or 30), prank_only=line.startswith("prankline"))
    setup_display_and_sound()
    server = uvicorn.Server(uvicorn.Config(make_app(caller), host="0.0.0.0", port=PORT, log_level="warning"))
    serve = asyncio.ensure_future(server.serve())
    async with async_playwright() as pw:
        for lock in ("SingletonLock", "SingletonCookie", "SingletonSocket"):  # замки браузера от прошлого запуска
            try:
                os.remove(data / "profile" / lock)
            except OSError:
                pass
        size = {"width": 1280, "height": 800} if app == "telegram" else {"width": 960, "height": 680}  # Telegram прячет звонок в меню на узком
        ctx = await pw.chromium.launch_persistent_context(
            str(data / "profile"), headless=False, viewport=size, locale="en-US",
            bypass_csp=True,  # скрипт комнаты грузит модель Стеллы — CSP WhatsApp бы не дал
            args=["--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required",
                  "--disable-features=MediaSessionService", "--disable-background-timer-throttling",
                  "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
                  "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist",
                  # окно WhatsApp рисуем простым программным способом, а не через эмуляцию видеокарты:
                  # без видеокарты это главный расход процессора; WebGL комнаты при этом работает
                  "--disable-gpu-compositing", "--disable-smooth-scrolling", "--disable-features=CalculateNativeWinOcclusion",
                  "--force-device-scale-factor=1"],
            permissions=["microphone", "camera", "notifications"])
        caller.ctx = ctx
        caller.room_ready = False if caller.prank_only else await install_room(ctx, data)
        ctx.on("page", lambda p: log.warning("звонки: открылось новое окно браузера %s", p.url))
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        tg = app == "telegram"
        await page.goto(TG_URL if tg else "https://web.whatsapp.com/", wait_until="domcontentloaded", timeout=120000)
        caller.phone = Phone(page, ctx, app)
        log.warning("звонки: %s открыт, жду вход по QR или звонков", "Telegram Web" if tg else "WhatsApp Web")
        while not serve.done():
            try:
                await caller.tick()
                caller.last_tick = time.monotonic()
            except Exception as exc:
                log.warning("звонки: ошибка: %s", exc)
                caller.state, caller.detail = "error", str(exc)[:200]
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
