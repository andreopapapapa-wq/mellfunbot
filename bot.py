import asyncio
import random
import sqlite3
import os
from datetime import datetime
from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton
)
from aiogram.filters import Command

TOKEN = os.getenv("BOT_TOKEN")

bot = Bot(token=TOKEN)
dp = Dispatcher()

# ---------- БАЗА ----------
def db():
    return sqlite3.connect("game.db")

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY,
            balance INTEGER DEFAULT 1000,
            farms INTEGER DEFAULT 0,
            last_collect TEXT DEFAULT ''
        )""")

def get_user(uid):
    with db() as con:
        cur = con.execute("SELECT balance, farms, last_collect FROM users WHERE id=?", (uid,))
        row = cur.fetchone()
        if not row:
            con.execute("INSERT INTO users(id) VALUES(?)", (uid,))
            return (1000, 0, "")
        return row

def update(uid, **kw):
    with db() as con:
        for k, v in kw.items():
            con.execute(f"UPDATE users SET {k}=? WHERE id=?", (v, uid))

# ---------- КЛАВИАТУРЫ ----------
def main_menu():
    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="🏭 Фермы")],
            [KeyboardButton(text="🎰 Казино"), KeyboardButton(text="🎁 Кейсы")],
        ],
        resize_keyboard=True
    )
    return kb

def profile_inline():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_profile")],
    ])

def farms_inline():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏭 Купить ферму (500)", callback_data="buy_farm")],
        [InlineKeyboardButton(text="💰 Собрать доход", callback_data="collect")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="to_menu")],
    ])

def casino_inline():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔴 Красное x2", callback_data="bet_red"),
         InlineKeyboardButton(text="⚫ Чёрное x2", callback_data="bet_black")],
        [InlineKeyboardButton(text="🟢 Зелёное x10", callback_data="bet_green")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="to_menu")],
    ])

def cases_inline():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Открыть кейс (100)", callback_data="open_case")],
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="to_menu")],
    ])

def back_inline():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⬅️ В меню", callback_data="to_menu")],
    ])

# ---------- ТЕКСТЫ ----------
def profile_text(uid):
    b, f, lc = get_user(uid)
    return (
        f"👤 <b>Твой профиль</b>\n\n"
        f"🆔 ID: <code>{uid}</code>\n"
        f"💼 Баланс: <b>{b}</b> монет\n"
        f"🏭 Ферм: <b>{f}</b>\n"
        f"📈 Доход: <b>{f * 50}</b> монет/час"
    )

def farms_text(uid):
    b, f, lc = get_user(uid)
    return (
        f"🏭 <b>Фермы</b>\n\n"
        f"У тебя ферм: <b>{f}</b>\n"
        f"Доход: <b>{f * 50}</b> монет/час\n"
        f"💼 Баланс: <b>{b}</b>"
    )

# ---------- ХЕНДЛЕРЫ ----------
@dp.message(Command("start"))
async def start(m: Message):
    get_user(m.from_user.id)
    await m.answer(
        "Привет! Это твоя ферма-казино 🎰\nВыбирай кнопки снизу 👇",
        reply_markup=main_menu()
    )

@dp.message(F.text == "👤 Профиль")
async def profile(m: Message):
    await m.answer(profile_text(m.from_user.id), reply_markup=profile_inline())

@dp.message(F.text == "🏭 Фермы")
async def farms(m: Message):
    await m.answer(farms_text(m.from_user.id), reply_markup=farms_inline())

@dp.message(F.text == "🎰 Казино")
async def casino(m: Message):
    await m.answer("Выбери ставку (100 монет):", reply_markup=casino_inline())

@dp.message(F.text == "🎁 Кейсы")
async def cases(m: Message):
    await m.answer("Открой кейс и получи приз!", reply_markup=cases_inline())

# ---------- INLINE ACTIONS ----------
@dp.callback_query(F.data == "to_menu")
async def to_menu(c: CallbackQuery):
    await c.message.edit_text("Главное меню 👇", reply_markup=back_inline())
    await c.answer()

@dp.callback_query(F.data == "refresh_profile")
async def refresh(c: CallbackQuery):
    await c.message.edit_text(profile_text(c.from_user.id), reply_markup=profile_inline())
    await c.answer("Обновлено")

@dp.callback_query(F.data == "buy_farm")
async def buy_farm(c: CallbackQuery):
    uid = c.from_user.id
    b, f, lc = get_user(uid)
    if b < 500:
        await c.answer("Не хватает монет!", show_alert=True)
        return
    update(uid, balance=b - 500, farms=f + 1)
    await c.answer("Ферма куплена! 🏭", show_alert=True)
    await c.message.edit_text(farms_text(uid), reply_markup=farms_inline())

@dp.callback_query(F.data == "collect")
async def collect(c: CallbackQuery):
    uid = c.from_user.id
    b, f, lc = get_user(uid)
    if f == 0:
        await c.answer("У тебя нет ферм!", show_alert=True)
        return
    now = datetime.now()
    hours = (now - datetime.fromisoformat(lc)).total_seconds() / 3600 if lc else 0
    income = int(f * 50 * hours)
    update(uid, balance=b + income, last_collect=now.isoformat())
    await c.answer(f"Собрано {income} монет 💰", show_alert=True)
    await c.message.edit_text(farms_text(uid), reply_markup=farms_inline())

@dp.callback_query(F.data.startswith("bet_"))
async def bet(c: CallbackQuery):
    uid = c.from_user.id
    b, f, lc = get_user(uid)
    if b < 100:
        await c.answer("Недостаточно монет!", show_alert=True)
        return
    choice = c.data.split("_")[1]
    roll = random.choice(["red", "black", "green"])
    win = 100 * (10 if choice == "green" else 2) if choice == roll else 0
    update(uid, balance=b - 100 + win)
    emoji = {"red": "🔴", "black": "⚫", "green": "🟢"}[roll]
    text = f"Выпало: {emoji} {roll}\n" + (f"Выигрыш: {win} 🎉" if win else "Проиграл 😢")
    text += f"\n💼 Баланс: {b - 100 + win}"
    await c.message.edit_text(text, reply_markup=casino_inline())
    await c.answer()

@dp.callback_query(F.data == "open_case")
async def open_case(c: CallbackQuery):
    uid = c.from_user.id
    b, f, lc = get_user(uid)
    if b < 100:
        await c.answer("Недостаточно монет!", show_alert=True)
        return
    prizes = [("100 монет", 100, 40), ("500 монет", 500, 30), ("1000 монет", 1000, 20), ("Ферма", 0, 10)]
    names = [p[0] for p in prizes]
    weights = [p[2] for p in prizes]
    prize = random.choices(names, weights=weights)[0]
    if prize == "Ферма":
        update(uid, balance=b - 100, farms=f + 1)
        result = "🏭 Ферма!"
    else:
        amount = next(p[1] for p in prizes if p[0] == prize)
        update(uid, balance=b - 100 + amount)
        result = f"💰 {prize}"
    await c.message.edit_text(
        f"📦 Ты открыл кейс!\n\nВыпало: {result}\n💼 Баланс: {get_user(uid)[0]}",
        reply_markup=cases_inline()
    )
    await c.answer()