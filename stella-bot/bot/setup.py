"""Подключение номера WhatsApp к Evolution API.

    docker compose exec bot python -m bot.setup --number 77771234567  # код сопряжения (удобно на сервере)
    docker compose exec bot python -m bot.setup                       # QR-код -> data/qr.png
    docker compose exec bot python -m bot.setup --status
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import os
import sys
from typing import Any, Awaitable, Callable

from .config import settings
from .evolution import Evolution, EvolutionError

PAIR_HELP = ("WhatsApp на телефоне Стеллы -> Настройки -> Связанные устройства -> Привязка устройства -> "
             "«Привязать по номеру телефона» -> ввести код")


CODE_TTL = 60  # сколько живёт код сопряжения WhatsApp, с


def _pairing_code(data: dict[str, Any]) -> str | None:
    code = data.get("pairingCode") or (data.get("qrcode") or {}).get("pairingCode")
    if not code:
        return None
    code = str(code).replace("-", "").strip()
    return f"{code[:4]}-{code[4:]}" if len(code) == 8 else code


async def pair_by_number(evo: Evolution, number: str, webhook_url: str, webhook_secret: str, *,
                         out: Callable[[str], None] = print, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                         timeout: float = 240, poll: float = 3) -> bool:
    """Пересоздать инстанс с номером и показывать код сопряжения, пока телефон не подключится.

    Evolution выдаёт код только если номер указан при создании инстанса: если он уже «подключается» по QR,
    номер игнорируется. Инстанс ещё не подключён, так что терять нечего.
    """
    out("готовлю вход по коду…")
    await evo.delete_instance()
    await sleep(2)
    await evo.create_instance(number=number)
    await evo.set_webhook(webhook_url, webhook_secret)
    last = None
    waited = 0.0
    asked_at = -1e9
    # код просим ОДИН раз и ждём; повторный /instance/connect обрывает привязку, которая уже идёт на телефоне
    # («не удалось связать устройство»). Новый код — только когда старый истёк (через минуту)
    while waited < timeout:
        try:
            if await evo.connection_state() == "open":
                out("\nномер подключён ✅ Стелла в сети, добавляй её в группу")
                return True
            code = None
            if waited - asked_at >= CODE_TTL:
                code = _pairing_code(await evo.connect())
                if code:  # кода ещё нет — спросим на следующем шаге; есть — следующий только через минуту
                    asked_at = waited
        except EvolutionError as exc:
            out(f"(Evolution: {exc})")
            code = None
        if code and code != last:
            if last is None:
                out(PAIR_HELP)
            else:
                out("старый код истёк, вот новый:")
            out(f"\n   КОД:  {code}\n")
            out("введи его на телефоне Стеллы и жди здесь — не нажимай Ctrl+C, я сам скажу, когда подключится")
            last = code
        await sleep(poll)
        waited += poll
    out("время вышло — запусти команду ещё раз" if last else
        "Evolution не выдала код. Посмотри: docker compose logs evolution | tail -50")
    return False


def qr_to_text(png: bytes) -> str:
    """QR-картинку от WhatsApp-шлюза — в текст из блоков, чтобы отсканировать прямо с экрана консоли."""
    import io

    from PIL import Image

    img = Image.open(io.BytesIO(png)).convert("L")
    w, h = img.size
    px = img.load()
    dark = [[px[x, y] < 128 for x in range(w)] for y in range(h)]
    ys = [y for y in range(h) if any(dark[y])]
    xs = [x for x in range(w) if any(dark[y][x] for y in ys)]
    if not ys or not xs:
        raise ValueError("на картинке нет QR")
    top, left, bottom, right = ys[0], xs[0], ys[-1], xs[-1]
    run = 0  # левый верхний «глазок» QR — 7 модулей: по нему узнаём размер одного модуля в пикселях
    while left + run <= right and dark[top][left + run]:
        run += 1
    module = max(1, round(run / 7))
    n = round((right - left + 1) / module)
    grid = [[dark[min(h - 1, top + int((r + 0.5) * module))][min(w - 1, left + int((c + 0.5) * module))]
             for c in range(n)] for r in range(n)]
    quiet = 4  # светлая рамка в 4 модуля — без неё сканер не находит QR на тёмном фоне консоли
    size = n + quiet * 2
    full = [[False] * size for _ in range(quiet)] + [[False] * quiet + row + [False] * quiet for row in grid] + \
        [[False] * size for _ in range(quiet + 1)]
    lines = []
    for r in range(0, size + 1, 2):  # два ряда модулей — одна строка: ▀ ▄ █ и пробел (светлый фон консоли не нужен)
        line = ""
        for c in range(size):
            a, b = full[r][c], full[r + 1][c] if r + 1 < len(full) else False
            line += "█" if not a and not b else "▀" if not a and b else "▄" if a and not b else " "
        lines.append(line)
    return "\n".join(lines)


async def qr_in_console(evo: Evolution, *, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
                        out: Callable[[str], None] = print, timeout: float = 300) -> int:
    """QR в консоли: новый — раз в 30 с, пока телефон не отсканирует."""
    out("готовлю QR… (WhatsApp Стеллы → Настройки → Связанные устройства → Привязка устройства → наведи камеру)")
    await evo.delete_instance()
    await sleep(2)
    await evo.create_instance()
    await evo.set_webhook(settings.webhook_url, settings.webhook_secret)
    waited, shown_at = 0.0, -1e9
    while waited < timeout:
        if await evo.connection_state() == "open":
            out("\nномер подключён ✅ Стелла в сети")
            return 0
        if waited - shown_at >= 30:
            data = await evo.connect()
            b64 = str(data.get("base64") or (data.get("qrcode") or {}).get("base64") or "")
            if b64:
                out("\n" + qr_to_text(base64.b64decode(b64.split(",", 1)[-1])) + "\n")
                out("сканируй сейчас — через 30 с покажу новый. Ctrl+C не нажимай")
                shown_at = waited
        await sleep(3)
        waited += 3
    out("время вышло — запусти ещё раз")
    return 1


async def main() -> int:
    ap = argparse.ArgumentParser(description="Подключить номер к Стелле")
    ap.add_argument("--number", help="номер телефона Стеллы в международном формате (+7 707 ... или 7707...)")
    ap.add_argument("--status", action="store_true", help="только показать состояние")
    ap.add_argument("--qr", action="store_true", help="вход по QR-коду прямо в консоли")
    ap.add_argument("--instance", help="какой номер (инстанс): stella2, stella3… — добавленный в панели")
    args = ap.parse_args()

    evo = Evolution(settings.evolution_url, settings.evolution_api_key, args.instance or settings.evolution_instance)
    try:
        if await evo.find_own_instance() is None:
            await evo.create_instance()
            print(f"создан инстанс «{args.instance or settings.evolution_instance}»")
        await evo.set_webhook(settings.webhook_url, settings.webhook_secret)
        state = await evo.connection_state()
        print(f"состояние: {state}")
        if state == "open":
            print("номер уже подключён ✅")
            return 0
        if args.status:
            return 0
        if args.qr:
            return await qr_in_console(evo)
        number = "".join(ch for ch in (args.number or "") if ch.isdigit())
        if number:
            ok = await pair_by_number(evo, number, settings.webhook_url, settings.webhook_secret)
            return 0 if ok else 1
        data = await evo.connect()
        b64 = data.get("base64") or (data.get("qrcode") or {}).get("base64") or ""
        if b64.startswith("data:image"):
            os.makedirs(settings.data_dir, exist_ok=True)
            path = os.path.join(settings.data_dir, "qr.png")
            with open(path, "wb") as f:
                f.write(base64.b64decode(b64.split(",", 1)[1]))
            print(f"\nQR-код сохранён в {path} (на сервере: ./data/qr.png). Живёт ~40 секунд.")
            print("Удобнее по коду: python -m bot.setup --number НОМЕР_СТЕЛЛЫ")
        else:
            print(f"ответ Evolution: {data}")
        return 0
    except EvolutionError as exc:
        print(f"ошибка Evolution API: {exc}", file=sys.stderr)
        return 1
    finally:
        await evo.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
