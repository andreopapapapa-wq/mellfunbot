"""Игровой Telegram-бот в стиле БФГ.

Работы с заданиями, казино (слоты), рулетка, "все или ничего", дуэли, бизнесы,
ежедневный бонус, переводы и топ игроков.

Запуск:  BOT_TOKEN=... python bot.py
"""
import asyncio
import html
import logging
import os
import random
import secrets
import sqlite3
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import BotCommand, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web

# ───────────────────────── Настройки ─────────────────────────

TOKEN = os.getenv("BOT_TOKEN", "")
DB_PATH = os.getenv("DB_PATH", "bot.db")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
# 1 — команды работают и словами ("баланс"), 0 — только через "/"
PLAIN_COMMANDS = os.getenv("PLAIN_COMMANDS", "1") != "0"

START_BALANCE = 1000
MIN_BET = 10
BONUS_COOLDOWN = 24 * 3600
WORK_COOLDOWN = 20 * 60
TASK_TIME_LIMIT = 60          # секунд на решение задания
ALLIN_MIN_BALANCE = 100
ALLIN_WIN_CHANCE = 0.48       # выигрыш x2
DUEL_FEE = 0.05               # комиссия с банка дуэли
DUEL_TTL = 120                # секунд на принятие вызова
BIZ_MAX_HOURS = 12            # сколько часов копится доход
MAX_BIZ_LEVEL = 5

# (id, название, мин. уровень, (мин. оплата, макс. оплата))
JOBS = [
    ("courier", "🚴 Курьер", 1, (80, 150)),
    ("cook", "🍳 Повар", 2, (150, 300)),
    ("programmer", "💻 Программист", 4, (400, 800)),
    ("trader", "📈 Трейдер", 7, (900, 1800)),
]

# (id, название, цена, доход в час на 1 уровне)
BUSINESSES = [
    ("kiosk", "🏪 Ларёк", 5_000, 100),
    ("cafe", "☕ Кафе", 25_000, 550),
    ("farm", "🌾 Ферма", 100_000, 2_400),
    ("factory", "🏭 Завод", 500_000, 13_000),
    ("bank", "🏦 Банк", 2_500_000, 70_000),
]
BIZ_BY_ID = {b[0]: b for b in BUSINESSES}

RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
SLOT_SYMBOLS = ["BAR", "🍇", "🍋", "7️⃣"]

BOT_USERNAME = ""

# ───────────────────────── База данных ─────────────────────────

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.executescript(
    """
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        balance INTEGER NOT NULL DEFAULT 0,
        xp INTEGER NOT NULL DEFAULT 0,
        last_bonus INTEGER NOT NULL DEFAULT 0,
        last_work INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS biz(
        user_id INTEGER NOT NULL,
        biz_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        last_collect INTEGER NOT NULL,
        PRIMARY KEY(user_id, biz_id)
    );
    """
)
db.commit()


def get_user(uid: int, name: str) -> sqlite3.Row:
    row = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if row is None:
        db.execute(
            "INSERT INTO users(id, name, balance, created) VALUES(?,?,?,?)",
            (uid, name, START_BALANCE, int(time.time())),
        )
        db.commit()
    elif row["name"] != name:
        db.execute("UPDATE users SET name=? WHERE id=?", (name, uid))
        db.commit()
    return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def balance_of(uid: int) -> int:
    row = db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()
    return row["balance"] if row else 0


def change_balance(uid: int, delta: int) -> None:
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (delta, uid))
    db.commit()


def charge(uid: int, amount: int) -> bool:
    """Атомарно списать amount. False, если не хватает денег."""
    cur = db.execute(
        "UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (amount, uid, amount)
    )
    db.commit()
    return cur.rowcount == 1


# ───────────────────────── Утилиты ─────────────────────────


def fmt(n: int) -> str:
    return f"{n:,}".replace(",", " ")


def fmt_time(sec: float) -> str:
    sec = max(int(sec), 0)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} ч {m} мин"
    if m:
        return f"{m} мин {s} с"
    return f"{s} с"


def level_of(xp: int) -> int:
    return xp // 100 + 1


def mention(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={uid}">{html.escape(name)}</a>'


def parse_amount(text: str, balance: int):
    """'500', '1.5к', '2кк', 'все' → число или None."""
    s = text.lower().replace(",", ".").replace(" ", "")
    if s in ("все", "всё", "all"):
        return balance
    mult = 1
    if s.endswith(("кк", "kk")):
        mult, s = 1_000_000, s[:-2]
    elif s.endswith(("к", "k")):
        mult, s = 1_000, s[:-1]
    try:
        value = int(float(s) * mult)
    except (ValueError, OverflowError):
        return None
    return value if value > 0 else None


async def safe_edit(msg: Message, text: str, markup=None) -> None:
    try:
        await msg.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        pass


async def get_bet(m: Message, args: list, u: sqlite3.Row, usage: str):
    if not args:
        await m.reply(usage)
        return None
    bet = parse_amount(args[0], u["balance"])
    if bet is None or bet < MIN_BET:
        await m.reply(f"Ставка должна быть числом не меньше {MIN_BET}.\n{usage}")
        return None
    if bet > u["balance"]:
        await m.reply(f"Не хватает денег. Ваш баланс: {fmt(u['balance'])} 💰")
        return None
    return bet


# ───────────────────────── Команды ─────────────────────────

COMMANDS = {}


def command(*names):
    def deco(fn):
        for n in names:
            COMMANDS[n] = fn
        return fn

    return deco


HELP = """🎮 <b>Игровой бот</b>

💰 <b>Экономика</b>
/balance — профиль и баланс
/bonus — ежедневный бонус
/work — работа с заданиями
/business — бизнесы, /collect — собрать доход
/pay [сумма] — перевод (ответом на сообщение)
/top — богатейшие игроки

🎲 <b>Игры</b>
/casino [ставка] — слоты
/roulette [ставка] [красное|чёрное|0-36]
/allin — всё или ничего (шанс 48%, выигрыш x2)
/duel [ставка] — дуэль (ответом на сообщение соперника)

Ставку можно писать так: 500, 2к, 1.5к, 1кк, все.
Команды работают и словами: «баланс», «работа», «казино 500»."""


@command("start", "help", "помощь", "команды")
async def cmd_help(m: Message, args: list, u: sqlite3.Row):
    await m.reply(HELP)


@command("balance", "баланс", "б", "профиль", "profile")
async def cmd_balance(m: Message, args: list, u: sqlite3.Row):
    lvl = level_of(u["xp"])
    await m.reply(
        f"👤 {mention(u['id'], u['name'])}\n"
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>\n"
        f"⭐ Уровень: {lvl} ({u['xp'] % 100}/100 XP)"
    )


@command("bonus", "бонус")
async def cmd_bonus(m: Message, args: list, u: sqlite3.Row):
    now = int(time.time())
    left = u["last_bonus"] + BONUS_COOLDOWN - now
    if left > 0:
        await m.reply(f"🎁 Бонус уже получен. Следующий через {fmt_time(left)}.")
        return
    amount = random.randint(300, 700) + (level_of(u["xp"]) - 1) * 50
    db.execute(
        "UPDATE users SET balance=balance+?, last_bonus=? WHERE id=?", (amount, now, u["id"])
    )
    db.commit()
    await m.reply(f"🎁 Ежедневный бонус: <b>+{fmt(amount)}</b> 💰")


@command("top", "топ")
async def cmd_top(m: Message, args: list, u: sqlite3.Row):
    rows = db.execute("SELECT id, name, balance FROM users ORDER BY balance DESC LIMIT 10").fetchall()
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Топ игроков</b>\n"]
    for i, r in enumerate(rows):
        icon = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{icon} {html.escape(r['name'])} — {fmt(r['balance'])}")
    await m.reply("\n".join(lines))


@command("pay", "перевод", "передать")
async def cmd_pay(m: Message, args: list, u: sqlite3.Row):
    usage = "Ответьте на сообщение игрока: /pay [сумма]"
    target = m.reply_to_message.from_user if m.reply_to_message else None
    if target is None or target.is_bot or target.id == u["id"]:
        await m.reply(usage)
        return
    bet = await get_bet(m, args, u, usage)
    if bet is None:
        return
    t = get_user(target.id, target.full_name)
    if not charge(u["id"], bet):
        await m.reply("Не хватает денег.")
        return
    change_balance(t["id"], bet)
    await m.reply(f"💸 {mention(u['id'], u['name'])} перевёл {mention(t['id'], t['name'])} <b>{fmt(bet)}</b>")


@command("give", "выдать")
async def cmd_give(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS or not args:
        return
    amount = parse_amount(args[0], 0)
    if amount is None:
        return
    target = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    t = get_user(target.id, target.full_name)
    change_balance(t["id"], amount)
    await m.reply(f"✅ Выдано {fmt(amount)} игроку {mention(t['id'], t['name'])}")


# ───────────────────────── Работа ─────────────────────────


def make_task(job_idx: int):
    if job_idx == 0:
        a, b = random.randint(10, 99), random.randint(10, 99)
        question, answer = f"{a} + {b}", a + b
    elif job_idx == 1:
        a, b = random.randint(11, 40), random.randint(3, 12)
        question, answer = f"{a} × {b}", a * b
    elif job_idx == 2:
        a, b, c = random.randint(6, 25), random.randint(3, 15), random.randint(10, 99)
        question, answer = f"{a} × {b} + {c}", a * b + c
    else:
        a, b, c, d = random.randint(5, 30), random.randint(5, 30), random.randint(2, 9), random.randint(1, 50)
        question, answer = f"({a} + {b}) × {c} − {d}", (a + b) * c - d
    options = {answer}
    while len(options) < 4:
        options.add(answer + random.choice([-1, 1]) * random.randint(1, 10))
    opts = list(options)
    random.shuffle(opts)
    return question, answer, opts


tasks = {}  # uid -> {"job": idx, "answer": int, "opts": list, "ts": float}


def work_menu(u: sqlite3.Row):
    lvl = level_of(u["xp"])
    left = u["last_work"] + WORK_COOLDOWN - int(time.time())
    if left > 0:
        return f"⏳ Вы устали. Следующая смена через {fmt_time(left)}.", None
    lines = [f"💼 <b>Выберите работу</b> (ваш уровень: {lvl})\n"]
    kb = InlineKeyboardBuilder()
    for idx, (_, title, min_lvl, (lo, hi)) in enumerate(JOBS):
        if lvl >= min_lvl:
            lines.append(f"{title} — {fmt(lo)}–{fmt(hi)}")
            kb.button(text=f"{title} · {fmt(lo)}–{fmt(hi)}", callback_data=f"work:{u['id']}:{idx}")
        else:
            lines.append(f"🔒 {title} — с {min_lvl} уровня")
    kb.adjust(1)
    lines.append("\nЗа каждую смену нужно решить задание. Верный ответ — оплата и опыт.")
    return "\n".join(lines), kb.as_markup()


@command("work", "работа", "работать", "работы")
async def cmd_work(m: Message, args: list, u: sqlite3.Row):
    text, markup = work_menu(u)
    await m.reply(text, reply_markup=markup)


# ───────────────────────── Казино ─────────────────────────


@command("casino", "казино", "слоты", "slots")
async def cmd_casino(m: Message, args: list, u: sqlite3.Row):
    bet = await get_bet(m, args, u, "Использование: /casino [ставка]")
    if bet is None:
        return
    if not charge(u["id"], bet):
        await m.reply("Не хватает денег.")
        return
    dice = await m.answer_dice(emoji="🎰")
    await asyncio.sleep(2.6)
    v = dice.dice.value - 1
    reels = (v % 4, (v // 4) % 4, (v // 16) % 4)
    line = " ".join(SLOT_SYMBOLS[i] for i in reels)
    if reels[0] == reels[1] == reels[2]:
        mult = 20 if reels[0] == 3 else 8
        win = bet * mult
        title = f"🎉 ДЖЕКПОТ! x{mult}" if mult == 20 else f"✨ Три в ряд! x{mult}"
    elif len(set(reels)) == 2:
        win = bet // 2
        title = "Пара — возврат половины ставки"
    else:
        win = 0
        title = "Мимо"
    if win:
        change_balance(u["id"], win)
    net = win - bet
    sign = "+" if net >= 0 else "−"
    await dice.reply(
        f"{line}\n{title}\n{sign}{fmt(abs(net))} · баланс: <b>{fmt(balance_of(u['id']))}</b>"
    )


@command("roulette", "рулетка", "рул")
async def cmd_roulette(m: Message, args: list, u: sqlite3.Row):
    usage = "Использование: /roulette [ставка] [красное|чёрное|число 0-36]"
    if len(args) < 2:
        await m.reply(usage)
        return
    choice = args[1].lower().replace("ё", "е")
    if choice in ("красное", "красный", "красн", "к", "red"):
        kind, number = "red", None
    elif choice in ("черное", "черный", "черн", "ч", "black"):
        kind, number = "black", None
    elif choice in ("зеро", "зеленое", "green", "zero"):
        kind, number = "number", 0
    elif choice.isdigit() and 0 <= int(choice) <= 36:
        kind, number = "number", int(choice)
    else:
        await m.reply(usage)
        return
    bet = await get_bet(m, args[:1], u, usage)
    if bet is None:
        return
    if not charge(u["id"], bet):
        await m.reply("Не хватает денег.")
        return
    spin = random.randint(0, 36)
    color = "🟢" if spin == 0 else ("🔴" if spin in RED_NUMBERS else "⚫")
    if kind == "number":
        win = bet * 36 if spin == number else 0
    elif kind == "red":
        win = bet * 2 if color == "🔴" else 0
    else:
        win = bet * 2 if color == "⚫" else 0
    if win:
        change_balance(u["id"], win)
    net = win - bet
    result = f"🎯 Выпало: {color} <b>{spin}</b>\n"
    result += f"🎉 Выигрыш: +{fmt(net)}" if win else f"😢 Проигрыш: −{fmt(bet)}"
    await m.reply(f"{result}\nБаланс: <b>{fmt(balance_of(u['id']))}</b>")


# ───────────────────────── Все или ничего ─────────────────────────

allin_pending = {}  # "chat:msg" -> (uid, ts)


@command("allin", "вабанк", "ва-банк", "ва_банк", "все_или_ничего")
async def cmd_allin(m: Message, args: list, u: sqlite3.Row):
    if u["balance"] < ALLIN_MIN_BALANCE:
        await m.reply(f"Для игры нужно минимум {ALLIN_MIN_BALANCE} 💰")
        return
    kb = InlineKeyboardBuilder()
    kb.button(text="🔥 Рискнуть", callback_data=f"allin:{u['id']}:y")
    kb.button(text="Отмена", callback_data=f"allin:{u['id']}:n")
    sent = await m.reply(
        f"💥 <b>Все или ничего!</b>\nСтавка: весь баланс — <b>{fmt(u['balance'])}</b>\n"
        f"Шанс выиграть: {int(ALLIN_WIN_CHANCE * 100)}%, выигрыш x2.",
        reply_markup=kb.as_markup(),
    )
    allin_pending[f"{sent.chat.id}:{sent.message_id}"] = (u["id"], time.time())


# ───────────────────────── Дуэли ─────────────────────────

duels = {}  # id -> dict


@command("duel", "дуэль")
async def cmd_duel(m: Message, args: list, u: sqlite3.Row):
    usage = "Ответьте на сообщение соперника: /duel [ставка]"
    if m.chat.type == "private":
        await m.reply("Дуэли доступны только в группах.")
        return
    target = m.reply_to_message.from_user if m.reply_to_message else None
    if target is None or target.is_bot or target.id == u["id"]:
        await m.reply(usage)
        return
    bet = await get_bet(m, args, u, usage)
    if bet is None:
        return
    t = get_user(target.id, target.full_name)
    if t["balance"] < bet:
        await m.reply(f"У {html.escape(t['name'])} не хватает денег для такой ставки.")
        return
    now = time.time()
    for k in [k for k, d in duels.items() if now - d["ts"] > DUEL_TTL]:
        duels.pop(k, None)
    duel_id = secrets.token_hex(4)
    duels[duel_id] = {"a": u["id"], "b": t["id"], "bet": bet, "ts": now}
    kb = InlineKeyboardBuilder()
    kb.button(text="⚔️ Принять", callback_data=f"duel:{duel_id}:y")
    kb.button(text="Отказаться", callback_data=f"duel:{duel_id}:n")
    await m.answer(
        f"⚔️ {mention(u['id'], u['name'])} вызывает {mention(t['id'], t['name'])} на дуэль!\n"
        f"Ставка: <b>{fmt(bet)}</b> каждый. На ответ — {DUEL_TTL // 60} мин.",
        reply_markup=kb.as_markup(),
    )


# ───────────────────────── Бизнесы ─────────────────────────


def pending_income(row: sqlite3.Row, now: int) -> int:
    base = BIZ_BY_ID[row["biz_id"]][3]
    hours = min(max(now - row["last_collect"], 0) / 3600, BIZ_MAX_HOURS)
    return int(base * row["level"] * hours)


def collect_all(uid: int) -> int:
    now = int(time.time())
    rows = db.execute("SELECT * FROM biz WHERE user_id=?", (uid,)).fetchall()
    total = sum(pending_income(r, now) for r in rows)
    if rows:
        db.execute("UPDATE biz SET last_collect=? WHERE user_id=?", (now, uid))
        db.commit()
    if total:
        change_balance(uid, total)
    return total


def biz_view(uid: int):
    now = int(time.time())
    owned = {r["biz_id"]: r for r in db.execute("SELECT * FROM biz WHERE user_id=?", (uid,))}
    total = sum(pending_income(r, now) for r in owned.values())
    lines = [f"🏢 <b>Бизнесы</b>\n💰 Баланс: {fmt(balance_of(uid))}\n"]
    kb = InlineKeyboardBuilder()
    if total > 0:
        kb.button(text=f"💰 Собрать {fmt(total)}", callback_data=f"biz:{uid}:col:0")
    for bid, title, price, income in BUSINESSES:
        row = owned.get(bid)
        if row:
            lvl = row["level"]
            lines.append(
                f"{title} · ур. {lvl} · {fmt(income * lvl)}/ч · накоплено {fmt(pending_income(row, now))}"
            )
            if lvl < MAX_BIZ_LEVEL:
                kb.button(
                    text=f"⬆️ {title} → ур. {lvl + 1} · {fmt(price * lvl)}",
                    callback_data=f"biz:{uid}:up:{bid}",
                )
        else:
            lines.append(f"{title} · цена {fmt(price)} · {fmt(income)}/ч")
            kb.button(text=f"🛒 {title} · {fmt(price)}", callback_data=f"biz:{uid}:buy:{bid}")
    lines.append(f"\nДоход копится до {BIZ_MAX_HOURS} ч — не забывайте собирать.")
    kb.adjust(1)
    return "\n".join(lines), kb.as_markup()


@command("business", "бизнес", "бизнесы", "биз")
async def cmd_business(m: Message, args: list, u: sqlite3.Row):
    text, markup = biz_view(u["id"])
    await m.reply(text, reply_markup=markup)


@command("collect", "собрать")
async def cmd_collect(m: Message, args: list, u: sqlite3.Row):
    total = collect_all(u["id"])
    if total:
        await m.reply(f"💰 Собрано с бизнесов: <b>+{fmt(total)}</b>")
    else:
        await m.reply("Пока нечего собирать. Купите бизнес: /business")


# ───────────────────────── Обработка сообщений ─────────────────────────

dp = Dispatcher()


@dp.message(F.text)
async def on_text(m: Message):
    if m.from_user is None or m.from_user.is_bot:
        return
    parts = m.text.split()
    if not parts:
        return
    first = parts[0].lower()
    if not first.startswith("/") and not PLAIN_COMMANDS:
        return
    name, _, target_bot = first.partition("@")
    if target_bot and BOT_USERNAME and target_bot != BOT_USERNAME.lower():
        return  # команда адресована другому боту
    cmd = name.lstrip("/")
    args = parts[1:]
    if cmd in ("все", "всё") and len(args) >= 2 and args[0].lower() == "или" and args[1].lower().startswith("ничего"):
        cmd, args = "allin", args[2:]
    fn = COMMANDS.get(cmd)
    if fn is None:
        return
    u = get_user(m.from_user.id, m.from_user.full_name)
    await fn(m, args, u)


# ───────────────────────── Кнопки ─────────────────────────


async def cb_work(c: CallbackQuery, p: list):
    uid, idx = int(p[0]), int(p[1])
    if c.from_user.id != uid:
        await c.answer("Это не ваше меню", show_alert=True)
        return
    u = get_user(uid, c.from_user.full_name)
    left = u["last_work"] + WORK_COOLDOWN - int(time.time())
    if left > 0:
        await c.answer(f"Отдых ещё {fmt_time(left)}", show_alert=True)
        return
    job = JOBS[idx]
    if level_of(u["xp"]) < job[2]:
        await c.answer("Эта работа вам пока недоступна", show_alert=True)
        return
    db.execute("UPDATE users SET last_work=? WHERE id=?", (int(time.time()), uid))
    db.commit()
    question, answer, opts = make_task(idx)
    tasks[uid] = {"job": idx, "answer": answer, "opts": opts, "ts": time.time()}
    kb = InlineKeyboardBuilder()
    for i, o in enumerate(opts):
        kb.button(text=str(o), callback_data=f"ans:{uid}:{i}")
    kb.adjust(2)
    await safe_edit(
        c.message,
        f"{job[1]}\n\n📝 Задание: сколько будет <b>{question}</b>?\n⏱ У вас {TASK_TIME_LIMIT} секунд.",
        kb.as_markup(),
    )
    await c.answer()


async def cb_answer(c: CallbackQuery, p: list):
    uid, i = int(p[0]), int(p[1])
    if c.from_user.id != uid:
        await c.answer("Это не ваше задание", show_alert=True)
        return
    task = tasks.pop(uid, None)
    if task is None:
        await c.answer("Задание уже закрыто", show_alert=True)
        return
    u = get_user(uid, c.from_user.full_name)
    if time.time() - task["ts"] > TASK_TIME_LIMIT:
        await safe_edit(c.message, "⌛ Время вышло — смена потеряна.")
        await c.answer()
        return
    job = JOBS[task["job"]]
    if task["opts"][i] == task["answer"]:
        lo, hi = job[3]
        lvl = level_of(u["xp"])
        pay = int(random.randint(lo, hi) * (1 + 0.05 * (lvl - 1)))
        xp = 25
        text = f"✅ Верно! Вы заработали <b>+{fmt(pay)}</b> 💰 и {xp} XP."
    else:
        pay, xp = 0, 5
        text = f"❌ Неверно. Правильный ответ: {task['answer']}. Оплаты нет, +{xp} XP за старание."
    old_level = level_of(u["xp"])
    db.execute("UPDATE users SET balance=balance+?, xp=xp+? WHERE id=?", (pay, xp, uid))
    db.commit()
    if level_of(u["xp"] + xp) > old_level:
        text += f"\n🎉 Новый уровень: {level_of(u['xp'] + xp)}!"
    await safe_edit(c.message, f"{job[1]}\n\n{text}")
    await c.answer()


async def cb_allin(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if c.from_user.id != uid:
        await c.answer("Это не ваша ставка", show_alert=True)
        return
    key = f"{c.message.chat.id}:{c.message.message_id}"
    entry = allin_pending.pop(key, None)
    if entry is None or time.time() - entry[1] > 120:
        await safe_edit(c.message, "Ставка устарела.")
        await c.answer()
        return
    if action == "n":
        await safe_edit(c.message, "Вы передумали. Благоразумно 😉")
        await c.answer()
        return
    bal = balance_of(uid)
    if bal < ALLIN_MIN_BALANCE or not charge(uid, bal):
        await safe_edit(c.message, "Недостаточно денег для игры.")
        await c.answer()
        return
    if random.random() < ALLIN_WIN_CHANCE:
        change_balance(uid, bal * 2)
        text = f"🎉 <b>ПОБЕДА!</b> Баланс удвоен: +{fmt(bal)}\nТеперь у вас {fmt(bal * 2)} 💰"
    else:
        text = f"💀 <b>Проигрыш.</b> Вы потеряли {fmt(bal)}.\nНо завтра будет новый бонус!"
    await safe_edit(c.message, text)
    await c.answer()


async def cb_duel(c: CallbackQuery, p: list):
    duel_id, action = p[0], p[1]
    d = duels.get(duel_id)
    if d is None:
        await safe_edit(c.message, "Вызов устарел.")
        await c.answer()
        return
    who = c.from_user.id
    if time.time() - d["ts"] > DUEL_TTL:
        duels.pop(duel_id, None)
        await safe_edit(c.message, "⌛ Вызов на дуэль истёк.")
        await c.answer()
        return
    if action == "n":
        if who not in (d["a"], d["b"]):
            await c.answer("Это не ваша дуэль", show_alert=True)
            return
        duels.pop(duel_id, None)
        await safe_edit(c.message, "🚫 Дуэль отменена.")
        await c.answer()
        return
    if who != d["b"]:
        await c.answer("Принять вызов может только соперник", show_alert=True)
        return
    duels.pop(duel_id, None)
    bet = d["bet"]
    if not charge(d["a"], bet):
        await safe_edit(c.message, "У вызвавшего не хватает денег. Дуэль отменена.")
        await c.answer()
        return
    if not charge(d["b"], bet):
        change_balance(d["a"], bet)
        await safe_edit(c.message, "У соперника не хватает денег. Дуэль отменена.")
        await c.answer()
        return
    winner, loser = random.sample([d["a"], d["b"]], 2)
    pot = bet * 2
    payout = pot - int(pot * DUEL_FEE)
    change_balance(winner, payout)
    names = {
        r["id"]: r["name"]
        for r in db.execute("SELECT id, name FROM users WHERE id IN (?,?)", (d["a"], d["b"]))
    }
    await safe_edit(
        c.message,
        f"⚔️ <b>Дуэль завершена!</b>\n🏆 Победитель: {mention(winner, names.get(winner, '?'))} "
        f"<b>+{fmt(payout - bet)}</b>\n💀 Проигравший: {mention(loser, names.get(loser, '?'))} "
        f"−{fmt(bet)}\n(комиссия {int(DUEL_FEE * 100)}%)",
    )
    await c.answer()


async def cb_biz(c: CallbackQuery, p: list):
    uid, action, bid = int(p[0]), p[1], p[2]
    if c.from_user.id != uid:
        await c.answer("Это не ваше меню", show_alert=True)
        return
    get_user(uid, c.from_user.full_name)
    now = int(time.time())
    if action == "buy":
        biz = BIZ_BY_ID.get(bid)
        owned = db.execute("SELECT 1 FROM biz WHERE user_id=? AND biz_id=?", (uid, bid)).fetchone()
        if biz is None or owned:
            await c.answer("Уже куплено", show_alert=True)
            return
        if not charge(uid, biz[2]):
            await c.answer("Не хватает денег", show_alert=True)
            return
        db.execute("INSERT INTO biz(user_id, biz_id, level, last_collect) VALUES(?,?,1,?)", (uid, bid, now))
        db.commit()
        await c.answer(f"Куплено: {biz[1]}")
    elif action == "up":
        biz = BIZ_BY_ID.get(bid)
        row = db.execute("SELECT * FROM biz WHERE user_id=? AND biz_id=?", (uid, bid)).fetchone()
        if biz is None or row is None or row["level"] >= MAX_BIZ_LEVEL:
            await c.answer("Улучшение недоступно", show_alert=True)
            return
        cost = biz[2] * row["level"]
        pend = pending_income(row, now)
        if not charge(uid, cost):
            await c.answer("Не хватает денег", show_alert=True)
            return
        db.execute(
            "UPDATE biz SET level=level+1, last_collect=? WHERE user_id=? AND biz_id=?", (now, uid, bid)
        )
        db.commit()
        if pend:
            change_balance(uid, pend)
        await c.answer(f"Улучшено до уровня {row['level'] + 1}")
    elif action == "col":
        total = collect_all(uid)
        await c.answer(f"Собрано: +{fmt(total)}" if total else "Пока нечего собирать")
    text, markup = biz_view(uid)
    await safe_edit(c.message, text, markup)


CALLBACKS = {
    "work": cb_work,
    "ans": cb_answer,
    "allin": cb_allin,
    "duel": cb_duel,
    "biz": cb_biz,
}


@dp.callback_query()
async def on_callback(c: CallbackQuery):
    if not isinstance(c.message, Message):
        await c.answer()
        return
    parts = (c.data or "").split(":")
    handler = CALLBACKS.get(parts[0])
    if handler is None:
        await c.answer()
        return
    try:
        await handler(c, parts[1:])
    except (ValueError, IndexError, KeyError):
        await c.answer("Что-то пошло не так, попробуйте ещё раз", show_alert=True)


# ───────────────────────── Запуск ─────────────────────────


async def start_web() -> None:
    """Мини-сервер для хостингов, которым нужен открытый порт (PORT)."""
    port = os.getenv("PORT")
    if not port:
        return

    async def ok(_request):
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_get("/", ok)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(port)).start()


async def main() -> None:
    global BOT_USERNAME
    logging.basicConfig(level=logging.INFO)
    if not TOKEN:
        raise SystemExit("Укажите токен: переменная окружения BOT_TOKEN (получить у @BotFather)")
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    BOT_USERNAME = (await bot.get_me()).username or ""
    await bot.set_my_commands(
        [
            BotCommand(command="balance", description="Профиль и баланс"),
            BotCommand(command="bonus", description="Ежедневный бонус"),
            BotCommand(command="work", description="Работа с заданиями"),
            BotCommand(command="casino", description="Слоты: /casino [ставка]"),
            BotCommand(command="roulette", description="Рулетка"),
            BotCommand(command="allin", description="Все или ничего"),
            BotCommand(command="duel", description="Дуэль (ответом на сообщение)"),
            BotCommand(command="business", description="Бизнесы"),
            BotCommand(command="collect", description="Собрать доход"),
            BotCommand(command="pay", description="Перевод игроку"),
            BotCommand(command="top", description="Топ игроков"),
            BotCommand(command="help", description="Список команд"),
        ]
    )
    await start_web()
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
