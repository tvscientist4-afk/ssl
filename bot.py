import asyncio
import logging
import os
import sqlite3
import threading
import time
from flask import Flask
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
)
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "9071495798:AAFqAWzMkqG51HkrMYv8t58IQ8qA4tWk_iA")
ADMIN_IDS = {5402699872, 8920511374}
WORKER_URL = "https://sslchampionship.tvscientist4.workers.dev"

logging.basicConfig(level=logging.INFO)

session = AiohttpSession(api=TelegramAPIServer.from_base(WORKER_URL))
bot = Bot(token=BOT_TOKEN, session=session)
dp = Dispatcher(storage=MemoryStorage())

# ---------- FLASK ----------
app = Flask(__name__)

@app.route("/")
def index():
    return "SSL ChampionShip bot is running"

@app.route("/health")
def health():
    return "OK"

def run_flask():
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)

# ---------- БАЗА ----------
conn = sqlite3.connect("ssl_championship.db", check_same_thread=False)
cur = conn.cursor()

cur.execute("""
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    balance INTEGER DEFAULT 0,
    is_vip INTEGER DEFAULT 0
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    type TEXT,
    status TEXT DEFAULT 'pending',
    game_id TEXT DEFAULT '',
    comment TEXT DEFAULT ''
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS tournaments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    description TEXT,
    max_players INTEGER DEFAULT 0,
    end_time INTEGER,
    message_chat_id INTEGER DEFAULT 0,
    message_id INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS tournament_participants (
    tournament_id INTEGER,
    user_id INTEGER,
    username TEXT,
    is_vip INTEGER DEFAULT 0,
    joined_at INTEGER,
    PRIMARY KEY (tournament_id, user_id)
)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS chats (
    chat_id INTEGER PRIMARY KEY,
    title TEXT
)
""")

for stmt in (
    "ALTER TABLE users ADD COLUMN is_vip INTEGER DEFAULT 0",
    "ALTER TABLE orders ADD COLUMN comment TEXT DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN game_id TEXT DEFAULT ''",
):
    try:
        cur.execute(stmt)
    except sqlite3.OperationalError:
        pass

conn.commit()

# ---------- СКЛОНЕНИЕ ----------
def crown_word(n: int) -> str:
    n = abs(n)
    if 11 <= n % 100 <= 14:
        return "PNG Корон"
    last = n % 10
    if last == 1:
        return "PNG Корона"
    if last in (2, 3, 4):
        return "PNG Короны"
    return "PNG Корон"

def crowns(n: int) -> str:
    return f"{n} 👑 {crown_word(n)}"

# ---------- ХЕЛПЕРЫ ----------
def ensure_user(user_id: int, username: str | None):
    cur.execute(
        "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
        (user_id, username),
    )
    conn.commit()

def save_chat(chat_id: int, title: str | None):
    cur.execute(
        "INSERT OR IGNORE INTO chats (chat_id, title) VALUES (?, ?)",
        (chat_id, title),
    )
    cur.execute("UPDATE chats SET title=? WHERE chat_id=?", (title, chat_id))
    conn.commit()

def get_user(user_id: int):
    cur.execute("SELECT balance, is_vip FROM users WHERE user_id=?", (user_id,))
    return cur.fetchone() or (0, 0)

def get_balance(user_id: int) -> int:
    return get_user(user_id)[0]

def is_vip(user_id: int) -> bool:
    return bool(get_user(user_id)[1])

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

def change_balance(user_id: int, delta: int):
    ensure_user(user_id, None)
    cur.execute(
        "UPDATE users SET balance = balance + ? WHERE user_id=?",
        (delta, user_id),
    )
    conn.commit()

def set_vip(user_id: int, value: int):
    ensure_user(user_id, None)
    cur.execute("UPDATE users SET is_vip=? WHERE user_id=?", (value, user_id))
    conn.commit()

def user_status_str(user_id: int) -> str:
    if is_admin(user_id):
        return "✨ Админ"
    if is_vip(user_id):
        return "💎 VIP"
    return "—"

def user_badge(user_id: int) -> str:
    if is_admin(user_id):
        return "✨"
    if is_vip(user_id):
        return "💎"
    return ""

def now_ts() -> int:
    return int(time.time())

# ---------- ПРОВЕРКА ВЛАДЕЛЬЦА ----------
def check_owner(call: CallbackQuery, owner_id: int) -> bool:
    return call.from_user.id == owner_id

async def deny(call: CallbackQuery):
    await call.answer(
        "❌ Это меню открыл другой пользователь.\nОткрой своё меню командой /start",
        show_alert=True,
    )

# ---------- FSM ----------
class AdminFlow(StatesGroup):
    waiting_user_id = State()
    waiting_amount = State()
    waiting_announce_text = State()
    waiting_max_players = State()
    waiting_duration = State()

class BuyFlow(StatesGroup):
    waiting_game_id = State()
    waiting_comment = State()

# ---------- КЛАВИАТУРЫ ----------
def main_menu_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛒 Магазин", callback_data=f"m:{owner_id}:shop")],
        [InlineKeyboardButton(text="👤 Профиль", callback_data=f"m:{owner_id}:profile")],
        [InlineKeyboardButton(text="🏆 Топ игроков", callback_data=f"m:{owner_id}:top")],
        [InlineKeyboardButton(text="🎁 Передать короны", callback_data=f"m:{owner_id}:transfer_info")],
    ])

def shop_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🌈 Радужный ник — 1 👑", callback_data=f"b:{owner_id}:rainbow")],
        [InlineKeyboardButton(text="🏆 Ник победителя — 5 👑", callback_data=f"b:{owner_id}:winner")],
        [InlineKeyboardButton(text="💎 VIP статус — 10 👑", callback_data=f"b:{owner_id}:vip")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"m:{owner_id}:menu")],
    ])

def admin_menu_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Начислить", callback_data=f"a:{owner_id}:give")],
        [InlineKeyboardButton(text="➖ Снять", callback_data=f"a:{owner_id}:take")],
        [InlineKeyboardButton(text="✏️ Задать баланс", callback_data=f"a:{owner_id}:setbal")],
        [InlineKeyboardButton(text="💎 Выдать VIP", callback_data=f"a:{owner_id}:vip_on")],
        [InlineKeyboardButton(text="🚫 Снять VIP", callback_data=f"a:{owner_id}:vip_off")],
        [InlineKeyboardButton(text="📋 Заказы", callback_data=f"a:{owner_id}:orders")],
        [InlineKeyboardButton(text="🏆 Турниры", callback_data=f"a:{owner_id}:tournaments")],
    ])

def tournaments_menu_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆕 Создать турнир", callback_data=f"a:{owner_id}:tour_new")],
        [InlineKeyboardButton(text="📋 Список турниров", callback_data=f"a:{owner_id}:tour_list")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{owner_id}:menu")],
    ])

def cancel_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"a:{owner_id}:cancel")]
    ])

def buy_cancel_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"b:{owner_id}:cancel")]
    ])

def orders_kb(owner_id: int) -> InlineKeyboardMarkup:
    cur.execute(
        "SELECT id, user_id, username, type FROM orders "
        "WHERE status='pending' ORDER BY id DESC LIMIT 10"
    )
    rows = cur.fetchall()
    kb = []
    type_map = {"rainbow": "🌈", "winner": "🏆"}
    for oid, uid, uname, kind in rows:
        kb.append([InlineKeyboardButton(
            text=f"#{oid} {type_map.get(kind, '')} @{uname or uid}",
            callback_data=f"ov:{owner_id}:{oid}",
        )])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{owner_id}:menu")])
    return InlineKeyboardMarkup(inline_keyboard=kb)

def order_action_kb(owner_id: int, order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Выполнено", callback_data=f"od:{owner_id}:{order_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ox:{owner_id}:{order_id}"),
    ]])

def back_to_menu_kb(owner_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"m:{owner_id}:menu")]
    ])

def tournament_join_kb(tour_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Участвовать", callback_data=f"t:join:{tour_id}")],
    ])

def tournament_admin_kb(owner_id: int, tour_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Участники", callback_data=f"t:list:{owner_id}:{tour_id}")],
        [InlineKeyboardButton(text="🛑 Завершить", callback_data=f"t:stop:{owner_id}:{tour_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{owner_id}:tour_list")],
    ])

# ---------- ТУРНИРЫ: ХЕЛПЕРЫ ----------
def get_tournament(tour_id: int):
    cur.execute(
        "SELECT id, title, description, max_players, end_time, active, "
        "message_chat_id, message_id FROM tournaments WHERE id=?",
        (tour_id,),
    )
    return cur.fetchone()

def tournament_participants_count(tour_id: int) -> int:
    cur.execute("SELECT COUNT(*) FROM tournament_participants WHERE tournament_id=?", (tour_id,))
    return cur.fetchone()[0]

def tournament_participants_list(tour_id: int):
    cur.execute(
        "SELECT user_id, username, is_vip, joined_at FROM tournament_participants "
        "WHERE tournament_id=? ORDER BY is_vip DESC, joined_at ASC",
        (tour_id,),
    )
    return cur.fetchall()

def is_participant(tour_id: int, user_id: int) -> bool:
    cur.execute(
        "SELECT 1 FROM tournament_participants WHERE tournament_id=? AND user_id=?",
        (tour_id, user_id),
    )
    return cur.fetchone() is not None

def add_participant(tour_id: int, user_id: int, username: str, vip: int):
    cur.execute(
        "INSERT OR IGNORE INTO tournament_participants "
        "(tournament_id, user_id, username, is_vip, joined_at) VALUES (?, ?, ?, ?, ?)",
        (tour_id, user_id, username, vip, now_ts()),
    )
    conn.commit()

def remove_participant(tour_id: int, user_id: int):
    cur.execute(
        "DELETE FROM tournament_participants WHERE tournament_id=? AND user_id=?",
        (tour_id, user_id),
    )
    conn.commit()

def build_tournament_text(tour_id: int) -> str:
    row = get_tournament(tour_id)
    if not row:
        return "Турнир не найден"
    _, title, desc, max_players, end_time, active, _, _ = row
    count = tournament_participants_count(tour_id)
    limit_str = f"{count}/{max_players}" if max_players > 0 else f"{count} (без лимита)"
    left = end_time - now_ts()
    if left <= 0:
        time_str = "⏰ время истекло"
    else:
        h = left // 3600
        m = (left % 3600) // 60
        s = left % 60
        time_str = f"⏳ до конца: {h}ч {m}м {s}с"
    status = "🟢 активен" if active else "🔴 завершён"
    return (
        f"🏆 <b>{title}</b>\n\n"
        f"{desc}\n\n"
        f"👥 Участников: <b>{limit_str}</b>\n"
        f"{time_str}\n"
        f"Статус: {status}\n\n"
        f"💎 VIP проходят вне очереди и могут занять место вместо обычного участника."
    )

# ---------- ЗАПОМИНАНИЕ ЧАТОВ ----------
@dp.message(F.chat.type.in_({"group", "supergroup", "channel"}))
async def remember_chat(message: Message):
    save_chat(message.chat.id, message.chat.title)

# ---------- ПОЛЬЗОВАТЕЛЬСКИЕ ХЕНДЛЕРЫ ----------
@dp.message(Command("start"))
async def cmd_start(message: Message):
    uid = message.from_user.id
    ensure_user(uid, message.from_user.username)
    bal, _ = get_user(uid)
    await message.answer(
        f"👑 <b>Добро пожаловать в SSL ChampionShip!</b>\n\n"
        f"Привет, {message.from_user.first_name}!\n"
        f"Баланс: <b>{crowns(bal)}</b>\n"
        f"Статус: {user_status_str(uid)}\n\n"
        f"Выбирай действие:",
        reply_markup=main_menu_kb(uid),
        parse_mode="HTML",
    )

@dp.callback_query(F.data.startswith("m:"))
async def cb_menu(call: CallbackQuery):
    _, owner_str, action = call.data.split(":", 2)
    owner_id = int(owner_str)
    if not check_owner(call, owner_id):
        await deny(call); return

    uid = call.from_user.id
    if action == "menu":
        bal, _ = get_user(uid)
        await call.message.edit_text(
            f"👑 <b>SSL ChampionShip</b>\n\n"
            f"Баланс: <b>{crowns(bal)}</b>\n"
            f"Статус: {user_status_str(uid)}\n\n"
            f"Выбирай действие:",
            reply_markup=main_menu_kb(uid),
            parse_mode="HTML",
        )
    elif action == "profile":
        await show_profile(call, uid)
    elif action == "shop":
        await call.message.edit_text(
            "🛒 <b>Магазин SSL ChampionShip</b>\n\n"
            "Валюта: <b>👑 PNG Корона</b>\n\n"
            "Выбери товар:",
            reply_markup=shop_kb(uid),
            parse_mode="HTML",
        )
    elif action == "top":
        await show_top(call)
    elif action == "transfer_info":
        await show_transfer_info(call, uid)
    await call.answer()

async def show_profile(call: CallbackQuery, uid: int):
    bal, vip = get_user(uid)
    status = user_status_str(uid)
    if vip and not is_admin(uid):
        status += " (может передавать короны)"

    cur.execute(
        "SELECT type, status, game_id, comment FROM orders "
        "WHERE user_id=? ORDER BY id DESC LIMIT 5",
        (uid,),
    )
    orders = cur.fetchall()
    type_map = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}
    status_map = {"pending": "⏳ в ожидании", "done": "✅ выполнено", "cancelled": "❌ отклонено"}
    lines = []
    for t, s, gid, cmt in orders:
        line = f"• {type_map.get(t, t)} — {status_map.get(s, s)}"
        if gid:
            line += f"\n  🎮 {gid}"
        if cmt:
            line += f"\n  💬 {cmt}"
        lines.append(line)
    orders_text = "\n".join(lines) or "— нет заказов —"

    await call.message.edit_text(
        f"👤 <b>Профиль</b>\n\n"
        f"ID: <code>{uid}</code>\n"
        f"Баланс: <b>{crowns(bal)}</b>\n"
        f"Статус: {status}\n\n"
        f"<b>Последние заказы:</b>\n{orders_text}",
        reply_markup=back_to_menu_kb(uid),
        parse_mode="HTML",
    )

async def show_top(call: CallbackQuery):
    cur.execute("SELECT user_id, username, balance FROM users ORDER BY balance DESC LIMIT 10")
    rows = cur.fetchall()
    lines = []
    for i, (uid, uname, bal) in enumerate(rows, 1):
        name = f"@{uname}" if uname else f"ID {uid}"
        badge = user_badge(uid)
        prefix = f"{badge} " if badge else ""
        lines.append(f"{i}. {prefix}{name} — <b>{crowns(bal)}</b>")
    await call.message.edit_text(
        "🏆 <b>Топ игроков</b>\n\n" + ("\n".join(lines) or "Пока пусто"),
        reply_markup=back_to_menu_kb(call.from_user.id),
        parse_mode="HTML",
    )

async def show_transfer_info(call: CallbackQuery, uid: int):
    if not is_vip(uid):
        text = (
            "🎁 <b>Передача корон</b>\n\n"
            "Эта функция доступна только 💎 VIP.\n"
            f"Купи VIP в магазине за {crowns(10)}."
        )
    else:
        text = (
            "🎁 <b>Передача корон</b>\n\n"
            "Ты VIP — можешь передавать короны:\n"
            "<code>/transfer &lt;user_id&gt; &lt;amount&gt;</code>\n\n"
            "Пример: <code>/transfer 123456789 5</code>"
        )
    await call.message.edit_text(
        text,
        reply_markup=back_to_menu_kb(uid),
        parse_mode="HTML",
    )

# ---------- ПОКУПКА ----------
@dp.callback_query(F.data.startswith("b:"))
async def cb_buy(call: CallbackQuery, state: FSMContext):
    _, owner_str, kind = call.data.split(":", 2)
    owner_id = int(owner_str)
    if not check_owner(call, owner_id):
        await deny(call); return

    uid = call.from_user.id
    if kind == "cancel":
        await state.clear()
        await call.message.edit_text(
            "🛒 <b>Магазин SSL ChampionShip</b>\n\nВалюта: <b>👑 PNG Корона</b>\n\nВыбери товар:",
            reply_markup=shop_kb(uid),
            parse_mode="HTML",
        )
        await call.answer("Отменено")
        return

    bal = get_balance(uid)
    if kind == "rainbow":
        price = 1
    elif kind == "winner":
        price = 5
    elif kind == "vip":
        price = 10
    else:
        await call.answer("Неизвестный товар", show_alert=True)
        return

    if kind == "vip":
        if is_vip(uid):
            await call.answer("У тебя уже есть 💎 VIP.", show_alert=True)
            return
        if bal < price:
            await call.answer(
                f"Недостаточно PNG Корон! Нужно {crowns(price)}, у тебя {crowns(bal)}",
                show_alert=True,
            )
            return
        change_balance(uid, -price)
        set_vip(uid, 1)
        await call.answer(f"💎 VIP активирован! Списано {crowns(price)}.", show_alert=True)
        await notify_admin_vip(uid, call.from_user.username, price)
        return

    if bal < price:
        await call.answer(
            f"Недостаточно PNG Корон! Нужно {crowns(price)}, у тебя {crowns(bal)}",
            show_alert=True,
        )
        return

    await state.update_data(kind=kind, price=price, owner_id=uid)
    await state.set_state(BuyFlow.waiting_game_id)
    label = "🌈 Радужный ник" if kind == "rainbow" else "🏆 Ник победителя"
    await call.message.edit_text(
        f"<b>{label}</b> — {crowns(price)}\n\n"
        f"🎮 Напиши свой <b>игровой ID / ник</b> (например, Player123):",
        reply_markup=buy_cancel_kb(uid),
        parse_mode="HTML",
    )
    await call.answer()

@dp.message(BuyFlow.waiting_game_id)
async def buy_game_id(message: Message, state: FSMContext):
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    gid = message.text.strip()
    if not gid or len(gid) > 64:
        await message.answer("Слишком длинный или пустой ID. Попробуй ещё раз:",
                             reply_markup=buy_cancel_kb(message.from_user.id))
        return
    await state.update_data(game_id=gid)
    await state.set_state(BuyFlow.waiting_comment)
    await message.answer(
        f"🎮 Игровой ID: <code>{gid}</code>\n\n"
        f"💬 Теперь напиши <b>комментарий</b> к заказу (что именно хочешь).\n"
        f"Или отправь <code>-</code>, чтобы пропустить.",
        reply_markup=buy_cancel_kb(message.from_user.id),
        parse_mode="HTML",
    )

@dp.message(BuyFlow.waiting_comment)
async def buy_comment(message: Message, state: FSMContext):
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    cmt = message.text.strip()
    if cmt == "-":
        cmt = ""
    if len(cmt) > 200:
        await message.answer("Комментарий слишком длинный (макс 200). Попробуй ещё раз:")
        return

    kind = data["kind"]
    price = data["price"]
    gid = data["game_id"]
    uid = message.from_user.id
    uname = message.from_user.username or message.from_user.full_name

    if get_balance(uid) < price:
        await state.clear()
        await message.answer(
            f"❌ Недостаточно PNG Корон. Нужно {crowns(price)}.",
            reply_markup=main_menu_kb(uid),
        )
        return

    change_balance(uid, -price)
    cur.execute(
        "INSERT INTO orders (user_id, username, type, game_id, comment) VALUES (?, ?, ?, ?, ?)",
        (uid, uname, kind, gid, cmt),
    )
    conn.commit()
    order_id = cur.lastrowid

    await state.clear()
    await message.answer(
        f"✅ <b>Заказ #{order_id} оформлен!</b>\n\n"
        f"Товар: {'🌈 Радужный ник' if kind == 'rainbow' else '🏆 Ник победителя'}\n"
        f"Игровой ID: <code>{gid}</code>\n"
        f"Комментарий: {cmt or '—'}\n"
        f"Списано: {crowns(price)}\n\n"
        f"Админ выполнит заказ в ближайшее время.",
        reply_markup=main_menu_kb(uid),
        parse_mode="HTML",
    )
    await notify_admin_order(order_id, uid, uname, kind, gid, cmt)

async def notify_admin_order(order_id: int, uid: int, uname: str, kind: str, gid: str, cmt: str):
    label = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}[kind]
    price = 1 if kind == "rainbow" else 5
    text = (
        f"🆕 <b>Новый заказ #{order_id}</b>\n\n"
        f"Товар: {label}\n"
        f"Списано: {crowns(price)}\n\n"
        f"👤 Telegram: @{uname or '—'} (<code>{uid}</code>)\n"
        f"🎮 Игровой ID: <code>{gid}</code>\n"
        f"💬 Комментарий: {cmt or '—'}"
    )
    for admin_id in ADMIN_IDS:
        kb = order_action_kb(admin_id, order_id)
        try:
            await bot.send_message(admin_id, text, reply_markup=kb, parse_mode="HTML")
        except Exception as e:
            logging.warning(f"Не смог отправить заказ админу {admin_id}: {e}")

async def notify_admin_vip(uid: int, uname: str | None, price: int):
    text = (
        f"💎 <b>Куплен VIP статус</b>\n\n"
        f"Пользователь: @{uname or '—'} (<code>{uid}</code>)\n"
        f"Списано: {crowns(price)}"
    )
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, parse_mode="HTML")
        except Exception as e:
            logging.warning(f"Не смог отправить VIP-уведомление админу {admin_id}: {e}")

# ---------- ЗАКАЗЫ ----------
@dp.callback_query(F.data.startswith(("ov:", "od:", "ox:")))
async def cb_order(call: CallbackQuery):
    prefix, owner_str, order_str = call.data.split(":", 2)
    owner_id = int(owner_str)
    if call.from_user.id != owner_id or not is_admin(call.from_user.id):
        await deny(call); return

    order_id = int(order_str)

    if prefix == "ov":
        cur.execute(
            "SELECT user_id, username, type, status, game_id, comment FROM orders WHERE id=?",
            (order_id,),
        )
        row = cur.fetchone()
        if not row:
            await call.answer("Заказ не найден", show_alert=True)
            return
        uid, uname, kind, status, gid, cmt = row
        label = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}.get(kind, kind)
        await call.message.edit_text(
            f"📋 <b>Заказ #{order_id}</b>\n\n"
            f"Товар: {label}\n"
            f"👤 Telegram: @{uname or '—'} (<code>{uid}</code>)\n"
            f"🎮 Игровой ID: <code>{gid or '—'}</code>\n"
            f"💬 Комментарий: {cmt or '—'}\n"
            f"Статус: {status}",
            reply_markup=order_action_kb(owner_id, order_id),
            parse_mode="HTML",
        )
        await call.answer()
        return

    cur.execute("SELECT user_id, type, status FROM orders WHERE id=?", (order_id,))
    row = cur.fetchone()
    if not row:
        await call.answer("Заказ не найден", show_alert=True)
        return
    uid, kind, status = row
    if status != "pending":
        await call.answer("Заказ уже обработан", show_alert=True)
        return

    if prefix == "od":
        cur.execute("UPDATE orders SET status='done' WHERE id=?", (order_id,))
        conn.commit()
        await call.message.edit_text(
            call.message.text + "\n\n✅ <b>Выполнено</b>", parse_mode="HTML"
        )
        try:
            await bot.send_message(uid, f"✅ Твой заказ #{order_id} выполнен!")
        except Exception:
            pass
    else:
        cur.execute("UPDATE orders SET status='cancelled' WHERE id=?", (order_id,))
        conn.commit()
        price = 1 if kind == "rainbow" else 5
        change_balance(uid, price)
        await call.message.edit_text(
            call.message.text + f"\n\n❌ <b>Отклонено</b> (возвращено {crowns(price)})",
            parse_mode="HTML",
        )
        try:
            await bot.send_message(uid, f"❌ Твой заказ #{order_id} отклонён. Возвращено {crowns(price)}.")
        except Exception:
            pass

    await call.answer()

# ---------- ТУРНИРЫ: УЧАСТИЕ ----------
@dp.callback_query(F.data.startswith("t:join:"))
async def cb_tour_join(call: CallbackQuery):
    tour_id = int(call.data.split(":")[2])
    uid = call.from_user.id
    ensure_user(uid, call.from_user.username)

    row = get_tournament(tour_id)
    if not row:
        await call.answer("Турнир не найден", show_alert=True); return
    tid, title, desc, max_players, end_time, active, chat_id, msg_id = row
    if not active:
        await call.answer("🔴 Турнир уже завершён.", show_alert=True); return
    if now_ts() > end_time:
        await call.answer("⏰ Время турнира истекло.", show_alert=True); return
    if is_participant(tour_id, uid):
        await call.answer("✅ Ты уже участвуешь в этом турнире.", show_alert=True); return

    count = tournament_participants_count(tour_id)
    vip = 1 if is_vip(uid) else 0
    uname = call.from_user.username or call.from_user.full_name

    if max_players == 0 or count < max_players:
        add_participant(tour_id, uid, uname, vip)
        await call.answer("✅ Ты записан в турнир!", show_alert=True)
    else:
        if not vip:
            await call.answer("❌ Мест нет. Но ты можешь купить VIP, чтобы зайти вне очереди!", show_alert=True)
            return
        cur.execute(
            "SELECT user_id FROM tournament_participants "
            "WHERE tournament_id=? AND is_vip=0 ORDER BY joined_at DESC LIMIT 1",
            (tour_id,),
        )
        victim = cur.fetchone()
        if not victim:
            await call.answer("❌ В турнире только VIP — мест нет.", show_alert=True)
            return
        victim_id = victim[0]
        remove_participant(tour_id, victim_id)
        add_participant(tour_id, uid, uname, 1)
        await call.answer("💎 VIP прошёл вне очереди! Один обычный участник вытеснен.", show_alert=True)
        try:
            await bot.send_message(
                victim_id,
                f"❌ Тебя вытеснили из турнира «{title}» — VIP-игрок занял место.",
            )
        except Exception:
            pass

    # обновляем пост турнира
    new_text = build_tournament_text(tour_id)
    kb = tournament_join_kb(tour_id)
    if chat_id and msg_id:
        try:
            await bot.edit_message_text(
                chat_id=chat_id, message_id=msg_id,
                text=new_text, reply_markup=kb, parse_mode="HTML",
            )
        except Exception:
            pass
    try:
        await call.message.edit_text(
            new_text, reply_markup=kb, parse_mode="HTML"
        )
    except Exception:
        pass

# ---------- ТУРНИРЫ: АДМИН ----------
@dp.callback_query(F.data.startswith("t:"))
async def cb_tour_admin(call: CallbackQuery, state: FSMContext):
    parts = call.data.split(":")
    action = parts[1]

    if action == "join":
        await cb_tour_join(call); return

    owner_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    if not is_admin(call.from_user.id):
        await call.answer("Только админ", show_alert=True); return
    if owner_id and call.from_user.id != owner_id:
        await deny(call); return

    uid_admin = call.from_user.id

    if action == "list":
        tour_id = int(parts[3])
        await show_tour_participants(call, uid_admin, tour_id)
        return

    if action == "stop":
        tour_id = int(parts[3])
        cur.execute("UPDATE tournaments SET active=0 WHERE id=?", (tour_id,))
        conn.commit()
        await call.answer("🛑 Турнир завершён", show_alert=True)
        await call.message.edit_text(
            build_tournament_text(tour_id),
            reply_markup=tournament_admin_kb(uid_admin, tour_id),
            parse_mode="HTML",
        )
        return

    await call.answer()

async def show_tour_participants(call: CallbackQuery, admin_id: int, tour_id: int):
    row = get_tournament(tour_id)
    if not row:
        await call.answer("Турнир не найден", show_alert=True); return
    _, title, desc, max_players, end_time, active, _, _ = row
    players = tournament_participants_list(tour_id)
    lines = []
    for i, (uid, uname, vip, ts) in enumerate(players, 1):
        tag = "💎" if vip else "👤"
        lines.append(f"{i}. {tag} @{uname or '—'} (<code>{uid}</code>)")
    if not lines:
        lines = ["— пока никто —"]
    text = (
        f"🏆 <b>{title}</b>\n\n"
        f"👥 Участников: <b>{len(players)}</b>"
        + (f" / {max_players}" if max_players > 0 else " (без лимита)") + "\n\n"
        + "\n".join(lines)
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data=f"t:list:{admin_id}:{tour_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{admin_id}:tour_list")],
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await call.answer()

# ---------- ПЕРЕВОД (VIP) ----------
@dp.message(Command("transfer"))
async def cmd_transfer(message: Message):
    uid = message.from_user.id
    if not is_vip(uid):
        await message.answer("❌ Передавать короны может только 💎 VIP.")
        return
    parts = message.text.split()
    if len(parts) != 3:
        await message.answer("Формат: /transfer <user_id> <amount>")
        return
    try:
        target = int(parts[1]); amt = int(parts[2])
    except ValueError:
        await message.answer("Нужны числа.")
        return
    if amt <= 0:
        await message.answer("Сумма должна быть > 0.")
        return
    if target == uid:
        await message.answer("Нельзя перевести самому себе.")
        return
    if get_balance(uid) < amt:
        await message.answer(f"Недостаточно корон. У тебя {crowns(get_balance(uid))}.")
        return
    change_balance(uid, -amt)
    change_balance(target, amt)
    await message.answer(
        f"✅ Передано {crowns(amt)} пользователю <code>{target}</code>.\n"
        f"Твой баланс: {crowns(get_balance(uid))}",
        parse_mode="HTML",
    )
    try:
        await bot.send_message(
            target,
            f"🎁 Тебе передали <b>{crowns(amt)}</b>!\n"
            f"Баланс: <b>{crowns(get_balance(target))}</b>",
            parse_mode="HTML",
        )
    except Exception:
        pass

# ---------- АДМИН-МЕНЮ ----------
@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer(
            "❌ <b>Ошибка доступа</b>\n\n"
            "У тебя нет прав администратора.\n"
            "Эта команда доступна только админам бота.",
            parse_mode="HTML",
        )
        return
    uid = message.from_user.id
    await message.answer(
        "🛠 <b>Админ-меню SSL ChampionShip</b>\n\nВыбери действие:",
        reply_markup=admin_menu_kb(uid),
        parse_mode="HTML",
    )

@dp.callback_query(F.data.startswith("a:"))
async def cb_admin(call: CallbackQuery, state: FSMContext):
    _, owner_str, action = call.data.split(":", 2)
    owner_id = int(owner_str)
    if not is_admin(call.from_user.id):
        await call.answer("❌ У тебя нет прав администратора.", show_alert=True); return
    if call.from_user.id != owner_id:
        await deny(call); return

    uid = call.from_user.id
    if action == "menu":
        await call.message.edit_text(
            "🛠 <b>Админ-меню SSL ChampionShip</b>\n\nВыбери действие:",
            reply_markup=admin_menu_kb(uid),
            parse_mode="HTML",
        )
    elif action == "cancel":
        await state.clear()
        await call.message.edit_text(
            "🛠 <b>Админ-меню SSL ChampionShip</b>\n\nВыбери действие:",
            reply_markup=admin_menu_kb(uid),
            parse_mode="HTML",
        )
        await call.answer("Отменено"); return
    elif action == "orders":
        kb = orders_kb(uid)
        if len(kb.inline_keyboard) == 1:
            await call.message.edit_text(
                "📋 <b>Заказы</b>\n\nОжидающих заказов нет.",
                reply_markup=kb, parse_mode="HTML",
            )
        else:
            await call.message.edit_text(
                "📋 <b>Заказы в ожидании</b>\n\nВыбери заказ:",
                reply_markup=kb, parse_mode="HTML",
            )
    elif action == "tournaments":
        await call.message.edit_text(
            "🏆 <b>Турниры</b>\n\nВыбери действие:",
            reply_markup=tournaments_menu_kb(uid),
            parse_mode="HTML",
        )
    elif action == "tour_list":
        await show_tournaments_list(call, uid)
    elif action == "tour_new":
        await state.update_data(owner_id=uid)
        await state.set_state(AdminFlow.waiting_announce_text)
        await call.message.edit_text(
            "🏆 <b>Новый турнир</b>\n\nОтправь <b>название и описание</b> одним сообщением:",
            reply_markup=cancel_kb(uid),
            parse_mode="HTML",
        )
    elif action in ("give", "take", "setbal", "vip_on", "vip_off"):
        await state.update_data(action=action, owner_id=uid)
        await state.set_state(AdminFlow.waiting_user_id)
        titles = {
            "give": "➕ Начислить короны",
            "take": "➖ Снять короны",
            "setbal": "✏️ Задать баланс",
            "vip_on": "💎 Выдать VIP",
            "vip_off": "🚫 Снять VIP",
        }
        await call.message.edit_text(
            f"<b>{titles[action]}</b>\n\nОтправь <b>user_id</b> пользователя (число):",
            reply_markup=cancel_kb(uid),
            parse_mode="HTML",
        )
    await call.answer()

async def show_tournaments_list(call: CallbackQuery, admin_id: int):
    cur.execute(
        "SELECT id, title, max_players, end_time, active FROM tournaments "
        "ORDER BY id DESC LIMIT 10"
    )
    rows = cur.fetchall()
    kb = []
    for tid, title, mp, et, active in rows:
        st = "🟢" if active else "🔴"
        kb.append([InlineKeyboardButton(
            text=f"{st} #{tid} {title}",
            callback_data=f"t:list:{admin_id}:{tid}",
        )])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{admin_id}:tournaments")])
    text = "📋 <b>Турниры</b>\n\nВыбери турнир:" if rows else "📋 <b>Турниры</b>\n\nПока нет турниров."
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")

# ---------- СОЗДАНИЕ ТУРНИРА (FSM) ----------
@dp.message(AdminFlow.waiting_announce_text)
async def tour_announce_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    text = message.text.strip()
    if len(text) < 3:
        await message.answer("Слишком коротко. Напиши название и описание:")
        return
    await state.update_data(announce_text=text)
    await state.set_state(AdminFlow.waiting_max_players)
    await message.answer(
        "👥 Сколько человек максимум?\n\n"
        "Отправь число (например, <code>10</code>), или <code>0</code> — без лимита.",
        reply_markup=cancel_kb(message.from_user.id),
        parse_mode="HTML",
    )

@dp.message(AdminFlow.waiting_max_players)
async def tour_max_players(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text.strip().isdigit():
        await message.answer("Нужно число. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return
    mp = int(message.text.strip())
    await state.update_data(max_players=mp)
    await state.set_state(AdminFlow.waiting_duration)
    await message.answer(
        "⏳ Через сколько минут турнир закончится?\n\n"
        "Отправь число минут (например, <code>60</code> — 1 час):",
        reply_markup=cancel_kb(message.from_user.id),
        parse_mode="HTML",
    )

@dp.message(AdminFlow.waiting_duration)
async def tour_duration(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if not message.text.strip().isdigit():
        await message.answer("Нужно число минут. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return
    mins = int(message.text.strip())
    if mins <= 0:
        await message.answer("Время должно быть > 0. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return

    data = await state.get_data()
    announce_text = data["announce_text"]
    mp = data["max_players"]
    end_time = now_ts() + mins * 60

    lines = announce_text.split("\n", 1)
    title = lines[0].strip()[:64]
    desc = lines[1].strip() if len(lines) > 1 else ""

    cur.execute(
        "INSERT INTO tournaments (title, description, max_players, end_time, active) VALUES (?, ?, ?, ?, 1)",
        (title, desc, mp, end_time),
    )
    conn.commit()
    tour_id = cur.lastrowid

    await state.clear()

    post_text = build_tournament_text(tour_id)
    kb = tournament_join_kb(tour_id)

    # 1. Текущий чат (откуда админ создавал)
    sent = await message.answer(post_text, reply_markup=kb, parse_mode="HTML")
    cur.execute(
        "UPDATE tournaments SET message_chat_id=?, message_id=? WHERE id=?",
        (sent.chat.id, sent.message_id, tour_id),
    )
    conn.commit()

    # 2. Рассылка всем пользователям (ЛС)
    cur.execute("SELECT user_id FROM users")
    users = [r[0] for r in cur.fetchall()]
    sent_users = 0
    for u in users:
        if u == message.from_user.id:
            continue
        try:
            await bot.send_message(u, post_text, reply_markup=kb, parse_mode="HTML")
            sent_users += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass

    # 3. Рассылка во все группы/каналы, где бот был замечен
    cur.execute("SELECT chat_id FROM chats")
    chats = [r[0] for r in cur.fetchall()]
    sent_chats = 0
    for cid in chats:
        if cid == sent.chat.id:
            continue
        try:
            await bot.send_message(cid, post_text, reply_markup=kb, parse_mode="HTML")
            sent_chats += 1
            await asyncio.sleep(0.05)
        except Exception:
            pass

    await message.answer(
        f"✅ Турнир #{tour_id} создан.\n"
        f"Рассылка: {sent_users} пользователям, {sent_chats} чатам/группам.",
        reply_markup=admin_menu_kb(message.from_user.id),
    )

# ---------- ВЫДАЧА КОРОН / VIP (FSM) ----------
@dp.message(AdminFlow.waiting_user_id)
async def adm_user_id(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    if not message.text.strip().lstrip("-").isdigit():
        await message.answer("Нужно число. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return
    target = int(message.text.strip())
    action = data["action"]

    if action in ("vip_on", "vip_off"):
        val = 1 if action == "vip_on" else 0
        set_vip(target, val)
        await state.clear()
        await message.answer(
            f"✅ VIP для <code>{target}</code>: {'включён' if val else 'выключен'}",
            parse_mode="HTML",
            reply_markup=admin_menu_kb(message.from_user.id),
        )
        return

    await state.update_data(target=target)
    await state.set_state(AdminFlow.waiting_amount)
    await message.answer(
        f"Пользователь: <code>{target}</code>\n\nОтправь <b>количество</b> (число):",
        reply_markup=cancel_kb(message.from_user.id),
        parse_mode="HTML",
    )

@dp.message(AdminFlow.waiting_amount)
async def adm_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    text = message.text.strip().lstrip("-")
    if not text.isdigit():
        await message.answer("Нужно число. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return
    amt = int(message.text.strip())
    if amt <= 0:
        await message.answer("Сумма должна быть > 0. Попробуй ещё раз:",
                             reply_markup=cancel_kb(message.from_user.id))
        return
    action = data["action"]
    target = data["target"]

    if action == "give":
        change_balance(target, amt)
        msg = f"✅ Начислено {crowns(amt)} → <code>{target}</code>.\nБаланс: {crowns(get_balance(target))}"
    elif action == "take":
        change_balance(target, -amt)
        msg = f"✅ Снято {crowns(amt)} у <code>{target}</code>.\nБаланс: {crowns(get_balance(target))}"
    elif action == "setbal":
        ensure_user(target, None)
        cur.execute("UPDATE users SET balance=? WHERE user_id=?", (amt, target))
        conn.commit()
        msg = f"✅ Баланс <code>{target}</code> = {crowns(amt)}"
    else:
        msg = "Неизвестное действие."

    await state.clear()
    await message.answer(msg, parse_mode="HTML",
                         reply_markup=admin_menu_kb(message.from_user.id))

# ---------- ЗАПУСК ----------
async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    asyncio.run(main())