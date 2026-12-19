import asyncio
import logging
import os
import threading
import time
from flask import Flask
from supabase import create_client, Client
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

SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://cntapicaklulwluxyxhb.supabase.co")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "sb_secret_7Rd_emSnTJz0Qlp0TumP3w_6w5TWQth")

logging.basicConfig(level=logging.INFO)

session = AiohttpSession(api=TelegramAPIServer.from_base(WORKER_URL))
bot = Bot(token=BOT_TOKEN, session=session)
dp = Dispatcher(storage=MemoryStorage())

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# ---------- FLASK ----------
app = Flask(__name__)

@app.route("/")
def index():
    return "SSL Championship bot is running"

@app.route("/health")
def health():
    return "OK"

def run_flask():
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)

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
    res = supabase.table("users").select("user_id").eq("user_id", user_id).execute()
    if not res.data:
        supabase.table("users").insert({
            "user_id": user_id,
            "username": username or "",
            "balance": 0,
            "is_vip": 0,
        }).execute()
    elif username:
        supabase.table("users").update({"username": username}).eq("user_id", user_id).execute()

def save_chat(chat_id: int, title: str | None):
    try:
        res = supabase.table("chats").select("chat_id").eq("chat_id", chat_id).execute()
        if not res.data:
            supabase.table("chats").insert({"chat_id": chat_id, "title": title or ""}).execute()
        else:
            supabase.table("chats").update({"title": title or ""}).eq("chat_id", chat_id).execute()
    except Exception as e:
        logging.warning(f"save_chat error: {e}")

def get_user(user_id: int):
    res = supabase.table("users").select("balance, is_vip").eq("user_id", user_id).execute()
    if res.data:
        r = res.data[0]
        return int(r["balance"]), int(r["is_vip"])
    return 0, 0

def get_balance(user_id: int) -> int:
    return get_user(user_id)[0]

def is_vip(user_id: int) -> bool:
    return bool(get_user(user_id)[1])

def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

def change_balance(user_id: int, delta: int, ttype: str = "admin", reason: str = ""):
    ensure_user(user_id, None)
    bal, _ = get_user(user_id)
    supabase.table("users").update({"balance": bal + delta}).eq("user_id", user_id).execute()
    try:
        supabase.table("transactions").insert({
            "from_id": 0, "to_id": user_id, "amount": delta,
            "type": ttype, "reason": reason, "created_at": now_ts()
        }).execute()
    except Exception:
        pass

def set_vip(user_id: int, value: int):
    ensure_user(user_id, None)
    supabase.table("users").update({"is_vip": value}).eq("user_id", user_id).execute()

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

def resolve_user_target(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.lstrip("-").isdigit():
        return int(raw)
    uname = raw.lstrip("@").strip()
    if not uname:
        return None
    try:
        res = supabase.table("users").select("user_id").ilike("username", uname).limit(1).execute()
        if res.data:
            return int(res.data[0]["user_id"])
    except Exception as e:
        logging.warning(f"resolve_user_target error: {e}")
    return None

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
    res = supabase.table("orders").select("id,user_id,username,type").eq("status", "pending").order("id", desc=True).limit(10).execute()
    kb = []
    type_map = {"rainbow": "🌈", "winner": "🏆"}
    for row in res.data:
        oid = row["id"]; uname = row["username"]; uid = row["user_id"]; kind = row["type"]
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
        [InlineKeyboardButton(text="🛑 Остановить", callback_data=f"t:stop:{owner_id}:{tour_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{owner_id}:tour_list")],
    ])

# ---------- ТУРНИРЫ ----------
def get_tournament(tour_id: int):
    res = supabase.table("tournaments").select("*").eq("id", tour_id).execute()
    return res.data[0] if res.data else None

def tournament_participants_list(tour_id: int):
    res = supabase.table("tournament_participants").select("user_id,username,is_vip,joined_at").eq("tournament_id", tour_id).order("is_vip", desc=True).order("joined_at").execute()
    return res.data or []

def tournament_participants_count(tour_id: int) -> int:
    return len(tournament_participants_list(tour_id))

def is_participant(tour_id: int, user_id: int) -> bool:
    res = supabase.table("tournament_participants").select("user_id").eq("tournament_id", tour_id).eq("user_id", user_id).execute()
    return bool(res.data)

def add_participant(tour_id: int, user_id: int, username: str, vip: int):
    supabase.table("tournament_participants").upsert({
        "tournament_id": tour_id, "user_id": user_id,
        "username": username, "is_vip": vip, "joined_at": now_ts()
    }).execute()

def remove_participant(tour_id: int, user_id: int):
    supabase.table("tournament_participants").delete().eq("tournament_id", tour_id).eq("user_id", user_id).execute()

def save_tour_message(tour_id: int, chat_id: int, message_id: int):
    try:
        supabase.table("tournament_messages").insert({
            "tournament_id": tour_id, "chat_id": chat_id, "message_id": message_id
        }).execute()
    except Exception as e:
        logging.warning(f"save_tour_message error: {e}")

def get_tour_messages(tour_id: int):
    try:
        res = supabase.table("tournament_messages").select("chat_id,message_id").eq("tournament_id", tour_id).execute()
        return res.data or []
    except Exception:
        row = get_tournament(tour_id)
        if row and row.get("message_chat_id") and row.get("message_id"):
            return [{"chat_id": row["message_chat_id"], "message_id": row["message_id"]}]
        return []

def build_players_list(tour_id: int) -> str:
    players = tournament_participants_list(tour_id)
    if not players:
        return "— никто не участвовал —"
    lines = []
    for i, p in enumerate(players, 1):
        tag = "💎" if p.get("is_vip") else "👤"
        uname = p.get("username") or "—"
        lines.append(f"{i}. {tag} @{uname} (<code>{p['user_id']}</code>)")
    return "\n".join(lines)

def build_tournament_text(tour_id: int) -> str:
    row = get_tournament(tour_id)
    if not row:
        return "Турнир не найден"
    title = row["title"]; desc = row.get("description", "")
    max_players = row.get("max_players", 0)
    end_time = row.get("end_time", 0)
    active = row.get("active", 1)
    players = tournament_participants_list(tour_id)
    count = len(players)
    limit_str = f"{count}/{max_players}" if max_players > 0 else f"{count} (без лимита)"
    left = end_time - now_ts()

    if not active or left <= 0:
        return (
            f"🏆 <b>{title}</b>\n\n{desc}\n\n"
            f"👥 Участников: <b>{limit_str}</b>\n"
            f"🔴 <b>Турнир завершён</b>\n\n"
            f"📋 <b>Список игроков:</b>\n{build_players_list(tour_id)}"
        )

    h = left // 3600
    m = (left % 3600) // 60
    s = left % 60
    return (
        f"🏆 <b>{title}</b>\n\n{desc}\n\n"
        f"👥 Участников: <b>{limit_str}</b>\n"
        f"⏳ до конца: {h}ч {m}м {s}с\n"
        f"Статус: 🟢 активен\n\n"
        f"💎 VIP проходят вне очереди и могут занять место вместо обычного участника."
    )

async def update_tournament_messages(tour_id: int, text: str, reply_markup=None):
    msgs = get_tour_messages(tour_id)
    seen = set()
    for m in msgs:
        cid, mid = m["chat_id"], m["message_id"]
        if (cid, mid) in seen:
            continue
        seen.add((cid, mid))
        try:
            await bot.edit_message_text(
                chat_id=cid, message_id=mid, text=text,
                reply_markup=reply_markup, parse_mode="HTML"
            )
        except Exception:
            pass

async def pin_if_group(chat_id: int, message_id: int):
    if chat_id < 0:
        try:
            await bot.pin_chat_message(chat_id, message_id, disable_notification=True)
        except Exception as e:
            logging.warning(f"Не смог закрепить сообщение в {chat_id}: {e}")

async def unpin_if_group(chat_id: int, message_id: int):
    if chat_id < 0:
        try:
            await bot.unpin_chat_message(chat_id=chat_id, message_id=message_id)
        except Exception as e:
            logging.warning(f"Не смог открепить сообщение в {chat_id}: {e}")

async def unpin_tournament_messages(tour_id: int):
    msgs = get_tour_messages(tour_id)
    seen = set()
    for m in msgs:
        cid, mid = m["chat_id"], m["message_id"]
        if (cid, mid) in seen:
            continue
        seen.add((cid, mid))
        await unpin_if_group(cid, mid)

# ---------- ПОЛЬЗОВАТЕЛЬСКИЕ ХЕНДЛЕРЫ ----------
@dp.message(Command("start"))
async def cmd_start(message: Message):
    uid = message.from_user.id
    ensure_user(uid, message.from_user.username)
    bal, _ = get_user(uid)
    await message.answer(
        f"👑 <b>Добро пожаловать в SSL Championship!</b>\n\n"
        f"Привет, {message.from_user.first_name}!\n"
        f"Баланс: <b>{crowns(bal)}</b>\n"
        f"Статус: {user_status_str(uid)}\n\nВыбирай действие:",
        reply_markup=main_menu_kb(uid), parse_mode="HTML",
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
            f"👑 <b>SSL Championship</b>\n\nБаланс: <b>{crowns(bal)}</b>\nСтатус: {user_status_str(uid)}\n\nВыбирай действие:",
            reply_markup=main_menu_kb(uid), parse_mode="HTML")
    elif action == "profile":
        await show_profile(call, uid)
    elif action == "shop":
        await call.message.edit_text(
            "🛒 <b>Магазин SSL Championship</b>\n\nВалюта: <b>👑 PNG Корона</b>\n\nВыбери товар:",
            reply_markup=shop_kb(uid), parse_mode="HTML")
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
    res = supabase.table("orders").select("type,status,game_id,comment").eq("user_id", uid).order("id", desc=True).limit(5).execute()
    type_map = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}
    status_map = {"pending": "⏳ в ожидании", "done": "✅ выполнено", "cancelled": "❌ отклонено"}
    lines = []
    for o in res.data:
        t = o["type"]; s = o["status"]; gid = o.get("game_id", ""); cmt = o.get("comment", "")
        line = f"• {type_map.get(t, t)} — {status_map.get(s, s)}"
        if gid: line += f"\n  🎮 {gid}"
        if cmt: line += f"\n  💬 {cmt}"
        lines.append(line)
    orders_text = "\n".join(lines) or "— нет заказов —"
    await call.message.edit_text(
        f"👤 <b>Профиль</b>\n\nID: <code>{uid}</code>\nБаланс: <b>{crowns(bal)}</b>\nСтатус: {status}\n\n<b>Последние заказы:</b>\n{orders_text}",
        reply_markup=back_to_menu_kb(uid), parse_mode="HTML")

async def show_top(call: CallbackQuery):
    res = supabase.table("users").select("user_id,username,balance").order("balance", desc=True).limit(10).execute()
    lines = []
    for i, row in enumerate(res.data, 1):
        uid = row["user_id"]; uname = row["username"]; bal = row["balance"]
        name = f"@{uname}" if uname else f"ID {uid}"
        badge = user_badge(uid)
        prefix = f"{badge} " if badge else ""
        lines.append(f"{i}. {prefix}{name} — <b>{crowns(bal)}</b>")
    await call.message.edit_text(
        "🏆 <b>Топ игроков</b>\n\n" + ("\n".join(lines) or "Пока пусто"),
        reply_markup=back_to_menu_kb(call.from_user.id), parse_mode="HTML")

async def show_transfer_info(call: CallbackQuery, uid: int):
    if not is_vip(uid):
        text = f"🎁 <b>Передача корон</b>\n\nЭта функция доступна только 💎 VIP.\nКупи VIP в магазине за {crowns(10)}."
    else:
        text = "🎁 <b>Передача корон</b>\n\nТы VIP — можешь передавать короны:\n<code>/transfer &lt;user_id или @username&gt; &lt;amount&gt;</code>\n\nПример: <code>/transfer @player 5</code>"
    await call.message.edit_text(text, reply_markup=back_to_menu_kb(uid), parse_mode="HTML")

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
            "🛒 <b>Магазин SSL Championship</b>\n\nВалюта: <b>👑 PNG Корона</b>\n\nВыбери товар:",
            reply_markup=shop_kb(uid), parse_mode="HTML")
        await call.answer("Отменено"); return

    bal = get_balance(uid)
    price = {"rainbow": 1, "winner": 5, "vip": 10}.get(kind)
    if not price:
        await call.answer("Неизвестный товар", show_alert=True); return

    if kind == "vip":
        if is_vip(uid):
            await call.answer("У тебя уже есть 💎 VIP.", show_alert=True); return
        if bal < price:
            await call.answer(f"Недостаточно PNG Корон! Нужно {crowns(price)}, у тебя {crowns(bal)}", show_alert=True); return
        change_balance(uid, -price, "buy_vip", "Покупка VIP")
        set_vip(uid, 1)
        await call.answer(f"💎 VIP активирован! Списано {crowns(price)}.", show_alert=True)
        await notify_admin_vip(uid, call.from_user.username, price)
        return

    if bal < price:
        await call.answer(f"Недостаточно PNG Корон! Нужно {crowns(price)}, у тебя {crowns(bal)}", show_alert=True); return

    await state.update_data(kind=kind, price=price, owner_id=uid)
    await state.set_state(BuyFlow.waiting_game_id)
    label = "🌈 Радужный ник" if kind == "rainbow" else "🏆 Ник победителя"
    await call.message.edit_text(
        f"<b>{label}</b> — {crowns(price)}\n\n🎮 Напиши свой <b>игровой ID / ник</b> (например, Player123):",
        reply_markup=buy_cancel_kb(uid), parse_mode="HTML")
    await call.answer()

@dp.message(BuyFlow.waiting_game_id)
async def buy_game_id(message: Message, state: FSMContext):
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    gid = message.text.strip()
    if not gid or len(gid) > 64:
        await message.answer("Слишком длинный или пустой ID. Попробуй ещё раз:", reply_markup=buy_cancel_kb(message.from_user.id)); return
    await state.update_data(game_id=gid)
    await state.set_state(BuyFlow.waiting_comment)
    await message.answer(
        f"🎮 Игровой ID: <code>{gid}</code>\n\n💬 Теперь напиши <b>комментарий</b> к заказу (что именно хочешь).\nИли отправь <code>-</code>, чтобы пропустить.",
        reply_markup=buy_cancel_kb(message.from_user.id), parse_mode="HTML")

@dp.message(BuyFlow.waiting_comment)
async def buy_comment(message: Message, state: FSMContext):
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id:
        return
    cmt = message.text.strip()
    if cmt == "-": cmt = ""
    if len(cmt) > 200:
        await message.answer("Комментарий слишком длинный (макс 200). Попробуй ещё раз:"); return

    kind = data["kind"]; price = data["price"]; gid = data["game_id"]
    uid = message.from_user.id
    uname = message.from_user.username or message.from_user.full_name

    if get_balance(uid) < price:
        await state.clear()
        await message.answer(f"❌ Недостаточно PNG Корон. Нужно {crowns(price)}.", reply_markup=main_menu_kb(uid)); return

    change_balance(uid, -price, "buy_" + kind, f"Заказ: {kind}")
    res = supabase.table("orders").insert({
        "user_id": uid, "username": uname, "type": kind,
        "status": "pending", "game_id": gid, "comment": cmt
    }).execute()
    order_id = res.data[0]["id"]

    await state.clear()
    await message.answer(
        f"✅ <b>Заказ #{order_id} оформлен!</b>\n\n"
        f"Товар: {'🌈 Радужный ник' if kind == 'rainbow' else '🏆 Ник победителя'}\n"
        f"Игровой ID: <code>{gid}</code>\nКомментарий: {cmt or '—'}\nСписано: {crowns(price)}\n\n"
        f"Админ выполнит заказ в ближайшее время.",
        reply_markup=main_menu_kb(uid), parse_mode="HTML")
    await notify_admin_order(order_id, uid, uname, kind, gid, cmt)

async def notify_admin_order(order_id: int, uid: int, uname: str, kind: str, gid: str, cmt: str):
    label = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}[kind]
    price = 1 if kind == "rainbow" else 5
    text = (
        f"🆕 <b>Новый заказ #{order_id}</b>\n\nТовар: {label}\nСписано: {crowns(price)}\n\n"
        f"👤 Telegram: @{uname or '—'} (<code>{uid}</code>)\n"
        f"🎮 Игровой ID: <code>{gid}</code>\n💬 Комментарий: {cmt or '—'}")
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, text, reply_markup=order_action_kb(admin_id, order_id), parse_mode="HTML")
        except Exception as e:
            logging.warning(f"Не смог отправить заказ админу {admin_id}: {e}")

async def notify_admin_vip(uid: int, uname: str | None, price: int):
    text = f"💎 <b>Куплен VIP статус</b>\n\nПользователь: @{uname or '—'} (<code>{uid}</code>)\nСписано: {crowns(price)}"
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
        res = supabase.table("orders").select("*").eq("id", order_id).execute()
        if not res.data:
            await call.answer("Заказ не найден", show_alert=True); return
        o = res.data[0]
        uid = o["user_id"]; uname = o["username"]; kind = o["type"]; status = o["status"]
        gid = o.get("game_id", ""); cmt = o.get("comment", "")
        label = {"rainbow": "🌈 Радужный ник", "winner": "🏆 Ник победителя"}.get(kind, kind)
        await call.message.edit_text(
            f"📋 <b>Заказ #{order_id}</b>\n\nТовар: {label}\n"
            f"👤 Telegram: @{uname or '—'} (<code>{uid}</code>)\n"
            f"🎮 Игровой ID: <code>{gid or '—'}</code>\n💬 Комментарий: {cmt or '—'}\nСтатус: {status}",
            reply_markup=order_action_kb(owner_id, order_id), parse_mode="HTML")
        await call.answer(); return

    res = supabase.table("orders").select("user_id,type,status").eq("id", order_id).execute()
    if not res.data:
        await call.answer("Заказ не найден", show_alert=True); return
    o = res.data[0]
    uid = o["user_id"]; kind = o["type"]; status = o["status"]
    if status != "pending":
        await call.answer("Заказ уже обработан", show_alert=True); return

    if prefix == "od":
        supabase.table("orders").update({"status": "done"}).eq("id", order_id).execute()
        await call.message.edit_text(call.message.text + "\n\n✅ <b>Выполнено</b>", parse_mode="HTML")
        try: await bot.send_message(uid, f"✅ Твой заказ #{order_id} выполнен!")
        except Exception: pass
    else:
        supabase.table("orders").update({"status": "cancelled"}).eq("id", order_id).execute()
        price = 1 if kind == "rainbow" else 5
        change_balance(uid, price, "refund", f"Возврат за заказ #{order_id}")
        await call.message.edit_text(call.message.text + f"\n\n❌ <b>Отклонено</b> (возвращено {crowns(price)})", parse_mode="HTML")
        try: await bot.send_message(uid, f"❌ Твой заказ #{order_id} отклонён. Возвращено {crowns(price)}.")
        except Exception: pass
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
    if not row.get("active", 1):
        await call.answer("🔴 Турнир уже завершён.", show_alert=True); return
    if now_ts() > row.get("end_time", 0):
        await call.answer("⏰ Время турнира истекло.", show_alert=True); return
    if is_participant(tour_id, uid):
        await call.answer("✅ Ты уже участвуешь в этом турнире.", show_alert=True); return

    max_players = row.get("max_players", 0)
    count = tournament_participants_count(tour_id)
    vip = 1 if is_vip(uid) else 0
    uname = call.from_user.username or call.from_user.full_name

    if max_players == 0 or count < max_players:
        add_participant(tour_id, uid, uname, vip)
        await call.answer("✅ Ты записан в турнир!", show_alert=True)
    else:
        if not vip:
            await call.answer("❌ Мест нет. Но ты можешь купить VIP, чтобы зайти вне очереди!", show_alert=True); return
        res = supabase.table("tournament_participants").select("user_id").eq("tournament_id", tour_id).eq("is_vip", 0).order("joined_at", desc=True).limit(1).execute()
        if not res.data:
            await call.answer("❌ В турнире только VIP — мест нет.", show_alert=True); return
        victim_id = res.data[0]["user_id"]
        remove_participant(tour_id, victim_id)
        add_participant(tour_id, uid, uname, 1)
        await call.answer("💎 VIP прошёл вне очереди! Один обычный участник вытеснен.", show_alert=True)
        try:
            await bot.send_message(victim_id, f"❌ Тебя вытеснили из турнира «{row['title']}» — VIP-игрок занял место.")
        except Exception: pass

    new_text = build_tournament_text(tour_id)
    await update_tournament_messages(tour_id, new_text, reply_markup=tournament_join_kb(tour_id))

# ---------- ТУРНИРЫ: АДМИН (СТОП) ----------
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
        await show_tour_participants(call, uid_admin, tour_id); return
    if action == "stop":
        tour_id = int(parts[3])
        supabase.table("tournaments").update({"active": 0}).eq("id", tour_id).execute()
        final_text = build_tournament_text(tour_id)
        await update_tournament_messages(tour_id, final_text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
        await unpin_tournament_messages(tour_id)
        await call.answer("🛑 Турнир остановлен и откреплён", show_alert=True)
        await call.message.edit_text(
            final_text + "\n\n📋 <b>Список игроков:</b>\n" + build_players_list(tour_id),
            reply_markup=tournament_admin_kb(uid_admin, tour_id),
            parse_mode="HTML"
        )
        return
    await call.answer()

async def show_tour_participants(call: CallbackQuery, admin_id: int, tour_id: int):
    row = get_tournament(tour_id)
    if not row:
        await call.answer("Турнир не найден", show_alert=True); return
    players = tournament_participants_list(tour_id)
    mp = row.get("max_players", 0)
    text = (
        f"🏆 <b>{row['title']}</b>\n\n"
        f"👥 Участников: <b>{len(players)}</b>"
        + (f" / {mp}" if mp > 0 else " (без лимита)")
        + f"\n\n📋 <b>Список игроков:</b>\n{build_players_list(tour_id)}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data=f"t:list:{admin_id}:{tour_id}")],
        [InlineKeyboardButton(text="🛑 Остановить", callback_data=f"t:stop:{admin_id}:{tour_id}")],
        [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{admin_id}:tour_list")],
    ])
    await call.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    await call.answer()

# ---------- ФОНОВЫЙ ТАЙМЕР ----------
last_tour_texts = {}

async def tournament_scheduler():
    while True:
        try:
            res = supabase.table("tournaments").select("*").eq("active", 1).execute()
            for row in (res.data or []):
                tid = row["id"]
                end_time = row.get("end_time", 0)
                if now_ts() >= end_time:
                    supabase.table("tournaments").update({"active": 0}).eq("id", tid).execute()
                    text = build_tournament_text(tid)
                    await update_tournament_messages(tid, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[]))
                    await unpin_tournament_messages(tid)
                    last_tour_texts.pop(tid, None)
                    for admin_id in ADMIN_IDS:
                        try:
                            await bot.send_message(
                                admin_id,
                                f"⏰ Турнир «{row['title']}» завершён и откреплён.\n\n📋 Список игроков:\n{build_players_list(tid)}",
                                parse_mode="HTML"
                            )
                        except Exception:
                            pass
                else:
                    text = build_tournament_text(tid)
                    if last_tour_texts.get(tid) != text:
                        last_tour_texts[tid] = text
                        await update_tournament_messages(tid, text, reply_markup=tournament_join_kb(tid))
        except Exception as e:
            logging.warning(f"tournament_scheduler error: {e}")
        await asyncio.sleep(30)

# ---------- ПЕРЕВОД (VIP) ----------
@dp.message(Command("transfer"))
async def cmd_transfer(message: Message):
    uid = message.from_user.id
    if not is_vip(uid):
        await message.answer("❌ Передавать короны может только 💎 VIP."); return
    parts = message.text.split()
    if len(parts) != 3:
        await message.answer("Формат: /transfer <user_id или @username> <amount>"); return
    target = resolve_user_target(parts[1])
    if target is None:
        await message.answer("❌ Пользователь не найден. Укажи user_id или @username."); return
    try:
        amt = int(parts[2])
    except ValueError:
        await message.answer("Нужно число."); return
    if amt <= 0:
        await message.answer("Сумма должна быть > 0."); return
    if target == uid:
        await message.answer("Нельзя перевести самому себе."); return
    if get_balance(uid) < amt:
        await message.answer(f"Недостаточно корон. У тебя {crowns(get_balance(uid))}."); return
    change_balance(uid, -amt, "transfer_out", f"Перевод → {target}")
    change_balance(target, amt, "transfer_in", f"Перевод от {uid}")
    await message.answer(f"✅ Передано {crowns(amt)} пользователю <code>{target}</code>.\nТвой баланс: {crowns(get_balance(uid))}", parse_mode="HTML")
    try:
        await bot.send_message(target, f"🎁 Тебе передали <b>{crowns(amt)}</b>!\nБаланс: <b>{crowns(get_balance(target))}</b>", parse_mode="HTML")
    except Exception: pass

# ---------- АДМИН-МЕНЮ ----------
@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("❌ <b>Ошибка доступа</b>\n\nУ тебя нет прав администратора.\nЭта команда доступна только админам бота.", parse_mode="HTML")
        return
    uid = message.from_user.id
    await message.answer("🛠 <b>Админ-меню SSL Championship</b>\n\nВыбери действие:", reply_markup=admin_menu_kb(uid), parse_mode="HTML")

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
        await call.message.edit_text("🛠 <b>Админ-меню SSL Championship</b>\n\nВыбери действие:", reply_markup=admin_menu_kb(uid), parse_mode="HTML")
    elif action == "cancel":
        await state.clear()
        await call.message.edit_text("🛠 <b>Админ-меню SSL Championship</b>\n\nВыбери действие:", reply_markup=admin_menu_kb(uid), parse_mode="HTML")
        await call.answer("Отменено"); return
    elif action == "orders":
        kb = orders_kb(uid)
        if len(kb.inline_keyboard) == 1:
            await call.message.edit_text("📋 <b>Заказы</b>\n\nОжидающих заказов нет.", reply_markup=kb, parse_mode="HTML")
        else:
            await call.message.edit_text("📋 <b>Заказы в ожидании</b>\n\nВыбери заказ:", reply_markup=kb, parse_mode="HTML")
    elif action == "tournaments":
        await call.message.edit_text("🏆 <b>Турниры</b>\n\nВыбери действие:", reply_markup=tournaments_menu_kb(uid), parse_mode="HTML")
    elif action == "tour_list":
        await show_tournaments_list(call, uid)
    elif action == "tour_new":
        await state.update_data(owner_id=uid)
        await state.set_state(AdminFlow.waiting_announce_text)
        await call.message.edit_text("🏆 <b>Новый турнир</b>\n\nОтправь <b>название и описание</b> одним сообщением:", reply_markup=cancel_kb(uid), parse_mode="HTML")
    elif action in ("give", "take", "setbal", "vip_on", "vip_off"):
        await state.update_data(action=action, owner_id=uid)
        await state.set_state(AdminFlow.waiting_user_id)
        titles = {"give": "➕ Начислить короны", "take": "➖ Снять короны", "setbal": "✏️ Задать баланс", "vip_on": "💎 Выдать VIP", "vip_off": "🚫 Снять VIP"}
        await call.message.edit_text(
            f"<b>{titles[action]}</b>\n\nОтправь <b>user_id</b> или <b>@username</b> пользователя:",
            reply_markup=cancel_kb(uid), parse_mode="HTML")
    await call.answer()

async def show_tournaments_list(call: CallbackQuery, admin_id: int):
    try:
        res = supabase.table("tournaments").select("id,title,max_players,end_time,active").order("id", desc=True).limit(10).execute()
        rows = res.data or []
    except Exception as e:
        logging.warning(f"show_tournaments_list error: {e}")
        await call.message.edit_text(
            f"❌ Ошибка загрузки турниров:\n<code>{e}</code>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{admin_id}:tournaments")]
            ]),
            parse_mode="HTML"
        )
        await call.answer()
        return
    kb = []
    for row in rows:
        st = "🟢" if row.get("active", 1) else "🔴"
        kb.append([InlineKeyboardButton(text=f"{st} #{row['id']} {row['title']}", callback_data=f"t:list:{admin_id}:{row['id']}")])
    kb.append([InlineKeyboardButton(text="⬅️ Назад", callback_data=f"a:{admin_id}:tournaments")])
    text = "📋 <b>Турниры</b>\n\nВыбери турнир:" if rows else "📋 <b>Турниры</b>\n\nПока нет турниров."
    await call.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb), parse_mode="HTML")
    await call.answer()

# ---------- СОЗДАНИЕ ТУРНИРА ----------
@dp.message(AdminFlow.waiting_announce_text)
async def tour_announce_text(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    text = message.text.strip()
    if len(text) < 3:
        await message.answer("Слишком коротко. Напиши название и описание:"); return
    await state.update_data(announce_text=text)
    await state.set_state(AdminFlow.waiting_max_players)
    await message.answer("👥 Сколько человек максимум?\n\nОтправь число (например, <code>10</code>), или <code>0</code> — без лимита.", reply_markup=cancel_kb(message.from_user.id), parse_mode="HTML")

@dp.message(AdminFlow.waiting_max_players)
async def tour_max_players(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    if not message.text.strip().isdigit():
        await message.answer("Нужно число. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id)); return
    mp = int(message.text.strip())
    await state.update_data(max_players=mp)
    await state.set_state(AdminFlow.waiting_duration)
    await message.answer("⏳ Через сколько минут турнир закончится?\n\nОтправь число минут (например, <code>60</code> — 1 час):", reply_markup=cancel_kb(message.from_user.id), parse_mode="HTML")

@dp.message(AdminFlow.waiting_duration)
async def tour_duration(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    if not message.text.strip().isdigit():
        await message.answer("Нужно число минут. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id)); return
    mins = int(message.text.strip())
    if mins <= 0:
        await message.answer("Время должно быть > 0. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id)); return

    data = await state.get_data()
    announce_text = data["announce_text"]; mp = data["max_players"]
    end_time = now_ts() + mins * 60
    lines = announce_text.split("\n", 1)
    title = lines[0].strip()[:64]; desc = lines[1].strip() if len(lines) > 1 else ""

    res = supabase.table("tournaments").insert({
        "title": title, "description": desc, "max_players": mp,
        "end_time": end_time, "active": 1, "message_chat_id": 0, "message_id": 0
    }).execute()
    tour_id = res.data[0]["id"]

    await state.clear()
    post_text = build_tournament_text(tour_id)
    kb = tournament_join_kb(tour_id)

    sent = await message.answer(post_text, reply_markup=kb, parse_mode="HTML")
    supabase.table("tournaments").update({"message_chat_id": sent.chat.id, "message_id": sent.message_id}).eq("id", tour_id).execute()
    save_tour_message(tour_id, sent.chat.id, sent.message_id)
    await pin_if_group(sent.chat.id, sent.message_id)

    res_u = supabase.table("users").select("user_id").execute()
    sent_users = 0
    for row in (res_u.data or []):
        u = row["user_id"]
        if u == message.from_user.id: continue
        try:
            m = await bot.send_message(u, post_text, reply_markup=kb, parse_mode="HTML")
            save_tour_message(tour_id, m.chat.id, m.message_id)
            sent_users += 1
            await asyncio.sleep(0.05)
        except Exception: pass

    res_c = supabase.table("chats").select("chat_id").execute()
    sent_chats = 0
    for row in (res_c.data or []):
        cid = row["chat_id"]
        if cid == sent.chat.id: continue
        try:
            m = await bot.send_message(cid, post_text, reply_markup=kb, parse_mode="HTML")
            save_tour_message(tour_id, m.chat.id, m.message_id)
            await pin_if_group(cid, m.message_id)
            sent_chats += 1
            await asyncio.sleep(0.05)
        except Exception: pass

    await message.answer(f"✅ Турнир #{tour_id} создан и закреплён.\nРассылка: {sent_users} пользователям, {sent_chats} чатам/группам.", reply_markup=admin_menu_kb(message.from_user.id))

# ---------- ВЫДАЧА КОРОН / VIP ----------
@dp.message(AdminFlow.waiting_user_id)
async def adm_user_id(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id: return

    target = resolve_user_target(message.text)
    if target is None:
        await message.answer("❌ Не нашёл пользователя по ID/@username. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id))
        return

    action = data["action"]
    if action in ("vip_on", "vip_off"):
        val = 1 if action == "vip_on" else 0
        set_vip(target, val)
        await state.clear()
        await message.answer(f"✅ VIP для <code>{target}</code>: {'включён' if val else 'выключен'}", parse_mode="HTML", reply_markup=admin_menu_kb(message.from_user.id)); return
    await state.update_data(target=target)
    await state.set_state(AdminFlow.waiting_amount)
    await message.answer(f"Пользователь: <code>{target}</code>\n\nОтправь <b>количество</b> (число):", reply_markup=cancel_kb(message.from_user.id), parse_mode="HTML")

@dp.message(AdminFlow.waiting_amount)
async def adm_amount(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    data = await state.get_data()
    owner_id = data.get("owner_id")
    if owner_id and message.from_user.id != owner_id: return
    text = message.text.strip().lstrip("-")
    if not text.isdigit():
        await message.answer("Нужно число. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id)); return
    amt = int(message.text.strip())
    if amt <= 0:
        await message.answer("Сумма должна быть > 0. Попробуй ещё раз:", reply_markup=cancel_kb(message.from_user.id)); return
    action = data["action"]; target = data["target"]
    if action == "give":
        change_balance(target, amt, "admin_give", "Начисление админом")
        msg = f"✅ Начислено {crowns(amt)} → <code>{target}</code>.\nБаланс: {crowns(get_balance(target))}"
    elif action == "take":
        change_balance(target, -amt, "admin_take", "Списание админом")
        msg = f"✅ Снято {crowns(amt)} у <code>{target}</code>.\nБаланс: {crowns(get_balance(target))}"
    elif action == "setbal":
        ensure_user(target, None)
        supabase.table("users").update({"balance": amt}).eq("user_id", target).execute()
        msg = f"✅ Баланс <code>{target}</code> = {crowns(amt)}"
    else:
        msg = "Неизвестное действие."
    await state.clear()
    await message.answer(msg, parse_mode="HTML", reply_markup=admin_menu_kb(message.from_user.id))

# ---------- ПИНГ-ОТВЕТЧИК В ЛС ----------
@dp.message(F.chat.type == "private", ~F.text.startswith("/"))
async def private_ping_reply(message: Message, state: FSMContext):
    current_state = await state.get_state()
    if current_state is not None:
        return
    await message.answer("Что тебе надо? Корон раздобудь а потом возвращайся. Бедолага.")

# ---------- ПИНГ-ОТВЕТЧИК В ГРУППАХ (ВЫШЕ remember_chat) ----------
@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def group_ping_reply(message: Message):
    me = await bot.me()
    is_ping = False
    if message.text and f"@{me.username}" in message.text:
        is_ping = True
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.id == me.id:
            is_ping = True
    if is_ping and not (message.text and message.text.startswith("/")):
        await message.reply("Что тебе надо? Корон раздобудь а потом возвращайся. Бедолага.")

# ---------- ЗАПОМИНАНИЕ ЧАТОВ (ПОСЛЕ ПИНГА) ----------
@dp.message(F.chat.type.in_({"group", "supergroup", "channel"}))
async def remember_chat(message: Message):
    me = await bot.me()
    if message.text and f"@{me.username}" in message.text:
        return
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.id == me.id:
            return
    save_chat(message.chat.id, message.chat.title)

# ---------- ЗАПУСК ----------
async def main():
    me = await bot.get_me()
    logging.info(f"🚀 Бот запущен: @{me.username}")
    asyncio.create_task(tournament_scheduler())
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    asyncio.run(main())