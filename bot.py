import asyncio
import json
import logging
import os

from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

BOT_TOKEN = os.getenv("BOT_TOKEN")

# Папка данных: на Bothost /app/shared (если включено) не стирается при обновлении
DATA_DIR = os.getenv("DATA_DIR") or ("/app/shared" if os.path.isdir("/app/shared") else "data")
DATA_FILE = os.path.join(DATA_DIR, "giftbot_data.json")

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

data = {"owner": None, "users": {}}


def load_data():
    global data
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        pass
    except Exception as e:
        logging.error(f"Не удалось прочитать {DATA_FILE}: {e}")
    data.setdefault("owner", None)
    data.setdefault("users", {})


def save_data():
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DATA_FILE)


def person(u) -> str:
    name = " ".join(x for x in (u.first_name, u.last_name) if x)
    return f"{name} (@{u.username})" if u.username else name


def is_owner(uid: int) -> bool:
    return data["owner"] == uid


# выбранный получатель для владельца (в памяти): owner_id -> recipient_id
pending: dict[int, int] = {}


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    u = message.from_user
    data["users"][str(u.id)] = person(u)
    first = data["owner"] is None
    if first:
        data["owner"] = u.id
    save_data()
    if first:
        await message.answer(
            "🎁 Привет! Ты — <b>владелец</b> этого бота-дарителя.\n\n"
            "Команды:\n"
            "/gifts — каталог подарков и цены\n"
            "/balance — баланс звёзд бота\n"
            "/send — отправить подарок тому, кто запустил бота\n\n"
            "Чтобы подарить человеку — он должен сначала нажать /start у этого бота.",
            parse_mode="HTML")
    else:
        await message.answer("🎁 Привет! Ты в списке — тебе могут прислать подарок от этого бота. "
                             "Жди сюрприза 😉")


@dp.message(Command("balance"))
async def cmd_balance(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    try:
        bal = await bot.get_my_star_balance()
        await message.answer(f"⭐️ Баланс бота: <b>{bal.amount}</b> звёзд", parse_mode="HTML")
    except Exception as e:
        await message.answer(f"Не удалось получить баланс: {e}")


async def gift_catalog() -> list:
    gifts = await bot.get_available_gifts()
    return list(gifts.gifts)


@dp.message(Command("gifts"))
async def cmd_gifts(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    try:
        gifts = await gift_catalog()
    except Exception as e:
        await message.answer(f"Не удалось получить каталог: {e}")
        return
    lines = []
    for g in gifts[:50]:
        emoji = g.sticker.emoji if g.sticker else "🎁"
        left = f", осталось {g.remaining_count}" if g.remaining_count is not None else ""
        lines.append(f"{emoji} <code>{g.id}</code> — ⭐️ {g.star_count}{left}")
    await message.answer("🎁 <b>Доступные подарки:</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@dp.message(Command("send"))
async def cmd_send(message: types.Message):
    if not is_owner(message.from_user.id):
        return
    recipients = {uid: name for uid, name in data["users"].items()}
    if not recipients:
        await message.answer("Пока некому дарить — попроси человека нажать /start у бота.")
        return
    kb = [[InlineKeyboardButton(text=name[:40], callback_data=f"r:{uid}")]
          for uid, name in recipients.items()]
    await message.answer("Кому подарок?", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))


@dp.callback_query(F.data.startswith("r:"))
async def cb_pick_recipient(call: types.CallbackQuery):
    if not is_owner(call.from_user.id):
        await call.answer()
        return
    rid = int(call.data[2:])
    pending[call.from_user.id] = rid
    try:
        gifts = await gift_catalog()
    except Exception as e:
        await call.message.edit_text(f"Не удалось получить каталог: {e}")
        await call.answer()
        return
    kb = []
    for g in gifts[:50]:
        emoji = g.sticker.emoji if g.sticker else "🎁"
        kb.append([InlineKeyboardButton(text=f"{emoji} {g.star_count}⭐️",
                                        callback_data=f"g:{g.id}:{g.star_count}")])
    name = data["users"].get(str(rid), str(rid))
    await call.message.edit_text(f"Получатель: <b>{name}</b>\nВыбери подарок:",
                                 parse_mode="HTML",
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await call.answer()


@dp.callback_query(F.data.startswith("g:"))
async def cb_pick_gift(call: types.CallbackQuery):
    if not is_owner(call.from_user.id):
        await call.answer()
        return
    _, gift_id, stars = call.data.split(":")
    rid = pending.get(call.from_user.id)
    if not rid:
        await call.message.edit_text("Получатель не выбран, начни заново: /send")
        await call.answer()
        return
    name = data["users"].get(str(rid), str(rid))
    kb = [[InlineKeyboardButton(text=f"✅ Подарить за {stars}⭐️", callback_data=f"c:{gift_id}")],
          [InlineKeyboardButton(text="✖️ Отмена", callback_data="cancel")]]
    await call.message.edit_text(
        f"Подарить <b>{name}</b> подарок за <b>{stars}⭐️</b>?",
        parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=kb))
    await call.answer()


@dp.callback_query(F.data == "cancel")
async def cb_cancel(call: types.CallbackQuery):
    pending.pop(call.from_user.id, None)
    await call.message.edit_text("Отменено.")
    await call.answer()


@dp.callback_query(F.data.startswith("c:"))
async def cb_confirm(call: types.CallbackQuery):
    if not is_owner(call.from_user.id):
        await call.answer()
        return
    gift_id = call.data[2:]
    rid = pending.pop(call.from_user.id, None)
    if not rid:
        await call.message.edit_text("Получатель не выбран, начни заново: /send")
        await call.answer()
        return
    name = data["users"].get(str(rid), str(rid))
    try:
        await bot.send_gift(gift_id=gift_id, user_id=rid,
                            text="🎁 Это тебе!")
        await call.message.edit_text(f"✅ Подарок отправлен: <b>{name}</b>", parse_mode="HTML")
    except Exception as e:
        msg = str(e)
        if "BALANCE_TOO_LOW" in msg or "balance" in msg.lower():
            hint = "\n\n⭐️ Не хватает звёзд на балансе бота. Пополни и попробуй снова."
        else:
            hint = ""
        await call.message.edit_text(f"❌ Не удалось отправить подарок: {msg}{hint}",
                                     parse_mode="HTML")
    await call.answer()


async def main():
    if not BOT_TOKEN:
        raise ValueError("Не задана переменная окружения BOT_TOKEN!")
    load_data()
    logging.info(f"Бот-даритель запущен. Владелец: {data['owner']}, пользователей: {len(data['users'])}")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
