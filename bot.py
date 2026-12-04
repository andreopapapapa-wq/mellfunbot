"""Игровой Telegram-бот в стиле БФГ (версия 2).

Работа с заданиями, слоты, рулетка, «все или ничего», дуэли, бизнесы с карточками,
промокоды, пособие, ежедневный бонус с серией, переводы, топ, кнопочные меню.

Запуск:  BOT_TOKEN=... python bot.py   (или python main.py)
"""
import asyncio
import html
import json
import logging
import os
import random
import re
import secrets
import sqlite3
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    Update,
)
from aiohttp import web

# ───────────────────────── Настройки ─────────────────────────


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


TOKEN = os.getenv("BOT_TOKEN", "")
DB_PATH = os.getenv("DB_PATH", "bot.db")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
# 1 — команды работают и словами ("баланс"), 0 — только через "/"
PLAIN_COMMANDS = os.getenv("PLAIN_COMMANDS", "1") != "0"

START_BALANCE = 1000
MIN_BET = 10
BONUS_COOLDOWN = 24 * 3600
WORK_COOLDOWN = _env_int("WORK_COOLDOWN_MIN", 5) * 60   # пауза между сменами
TASK_TIME_LIMIT = 60          # секунд на решение задания
AID_THRESHOLD = 100           # пособие положено, если денег меньше
AID_AMOUNT = 300
AID_COOLDOWN = 30 * 60
ALLIN_MIN_BALANCE = 100
ALLIN_WIN_CHANCE = 0.48       # выигрыш x2
DUEL_FEE = 0.05               # комиссия с банка дуэли
DUEL_TTL = 120                # секунд на принятие вызова
MAX_BIZ_LEVEL = 5
BIZ_BASE_HOURS = 8            # сколько часов копится доход без менеджера
BIZ_MANAGER_HOURS = 24        # ... и с менеджером
MAX_MONEY = 10 ** 12          # защита от переполнения для админ-команд
BET_PRESETS = [100, 500, 1_000, 5_000, 10_000, 50_000]

# Шахта: добыча без ожидания и без расходуемой энергии.
MINE_INTERVAL = 0
MARKET_REFRESH = 5 * 60
ORES = [
    ("stone", "🪨 Камень", 12, 1, 0.43),
    ("coal", "⚫ Уголь", 24, 1, 0.30),
    ("copper", "🟠 Медь", 55, 2, 0.16),
    ("iron", "⚙️ Железо", 95, 3, 0.10),
    ("silver", "🥈 Серебро", 220, 5, 0.055),
    ("gold", "🥇 Золото", 500, 8, 0.025),
    ("ruby", "💎 Рубин", 1_200, 12, 0.012),
    ("diamond", "💠 Алмаз", 3_000, 16, 0.004),
]
ORE_BY_ID = {o[0]: o for o in ORES}
PICKAXE_COSTS = {2: 1_500, 3: 4_000, 4: 9_000, 5: 18_000, 6: 35_000, 7: 65_000, 8: 110_000}

# (id, название, мин. уровень, (мин. оплата, макс. оплата))
JOBS = [
    ("courier", "🚴 Курьер", 1, (60, 110)),
    ("cook", "🍳 Повар", 2, (120, 220)),
    ("programmer", "💻 Программист", 4, (300, 550)),
    ("trader", "📈 Трейдер", 7, (700, 1300)),
]

# (id, название, цена, доход в час на 1 уровне)
BUSINESSES = [
    ("kiosk", "🏪 Ларёк", 5_000, 110),
    ("cafe", "☕ Кафе", 25_000, 600),
    ("shop", "🛒 Магазин", 80_000, 2_000),
    ("farm", "🌾 Ферма", 200_000, 5_200),
    ("factory", "🏭 Завод", 600_000, 16_500),
    ("hotel", "🏨 Отель", 1_500_000, 42_000),
    ("bank", "🏦 Банк", 4_000_000, 115_000),
]
BIZ_BY_ID = {b[0]: b for b in BUSINESSES}
BIZ_ORDER = {b[0]: i for i, b in enumerate(BUSINESSES)}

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
        created INTEGER NOT NULL,
        streak INTEGER NOT NULL DEFAULT 0,
        last_aid INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS biz(
        user_id INTEGER NOT NULL,
        biz_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        last_collect INTEGER NOT NULL,
        manager INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, biz_id)
    );
    CREATE TABLE IF NOT EXISTS promos(
        code TEXT PRIMARY KEY,
        reward INTEGER NOT NULL,
        max_uses INTEGER NOT NULL DEFAULT 1,
        uses INTEGER NOT NULL DEFAULT 0,
        expires INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS promo_uses(
        code TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        ts INTEGER NOT NULL,
        PRIMARY KEY(code, user_id)
    );
    CREATE TABLE IF NOT EXISTS mining(
        user_id INTEGER PRIMARY KEY,
        xp INTEGER NOT NULL DEFAULT 0,
        pickaxe INTEGER NOT NULL DEFAULT 1,
        last_mine INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS ore_inventory(
        user_id INTEGER NOT NULL,
        ore_id TEXT NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, ore_id)
    );
    CREATE TABLE IF NOT EXISTS ore_market(
        ore_id TEXT PRIMARY KEY,
        price INTEGER NOT NULL,
        updated INTEGER NOT NULL
    );
    """
)


def _ensure_column(table: str, column: str, ddl: str) -> None:
    """Миграция для баз, созданных старой версией бота."""
    cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


_ensure_column("users", "streak", "INTEGER NOT NULL DEFAULT 0")
_ensure_column("users", "last_aid", "INTEGER NOT NULL DEFAULT 0")
_ensure_column("biz", "manager", "INTEGER NOT NULL DEFAULT 0")
# Пять стартовых промокодов: по 1 000 каждому игроку, каждый код — один раз на аккаунт.
for _code in ("АНДРЕЙ", "ДМИТРИЙ", "МАРИАН", "БАЛАНЬЕЗЕ", "КАБАН"):
    db.execute(
        "INSERT OR IGNORE INTO promos(code, reward, max_uses, uses, expires, created) VALUES(?,1000,0,0,0,?)",
        (_code, int(time.time())),
    )
for _ore in ORES:
    db.execute(
        "INSERT OR IGNORE INTO ore_market(ore_id, price, updated) VALUES(?,?,?)",
        (_ore[0], _ore[2], int(time.time())),
    )
db.execute("PRAGMA busy_timeout=5000")
db.execute("PRAGMA journal_mode=WAL")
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


def cash_receipt(uid: int, received: int, title: str = "💰 Начисление") -> str:
    """Единый формат любого получения денег: сумма и актуальный баланс."""
    return (
        f"{title}\n"
        f"Получено: <b>+{fmt(max(0, received))}</b> 💰\n"
        f"Текущий баланс: <b>{fmt(balance_of(uid))}</b> 💰"
    )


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


def bar(frac: float, width: int = 10) -> str:
    frac = min(max(frac, 0.0), 1.0)
    full = int(round(frac * width))
    return "▓" * full + "░" * (width - full)


def mention(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={uid}">{html.escape(name)}</a>'


def chunk(items: list, n: int) -> list:
    return [items[i:i + n] for i in range(0, len(items), n)]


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


def kbd(rows: list) -> InlineKeyboardMarkup:
    """rows: список рядов, ряд — список пар (текст, callback_data)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
        ]
    )


def nav_rows(uid: int) -> list:
    return [
        [("👤 Профиль", f"nav:{uid}:profile"), ("💼 Работа", f"nav:{uid}:work"), ("🏢 Бизнес", f"nav:{uid}:biz")],
        [("🎰 Игры", f"nav:{uid}:games"), ("🏆 Топ", f"nav:{uid}:top"), ("🎁 Бонус", f"nav:{uid}:bonus")],
    ]


async def safe_edit(msg: Message, text: str, markup=None) -> None:
    try:
        await msg.edit_text(text, reply_markup=markup)
    except TelegramBadRequest:
        pass


async def safe_answer(c: CallbackQuery, text=None, alert: bool = False) -> None:
    try:
        await c.answer(text, show_alert=alert)
    except TelegramBadRequest:
        pass


async def owner_check(c: CallbackQuery, uid: int) -> bool:
    if c.from_user.id != uid:
        await safe_answer(c, "Это не ваше меню", True)
        return False
    return True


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


def broke_hint(uid: int) -> str:
    if balance_of(uid) < MIN_BET:
        return "\n\n💸 Вы на нуле! Возьмите пособие /aid или заработайте: /work"
    return ""


# ───────────────────────── Бонус и пособие ─────────────────────────


def claim_bonus(u: sqlite3.Row):
    """→ (получен ли, текст)."""
    now = int(time.time())
    left = u["last_bonus"] + BONUS_COOLDOWN - now
    if left > 0:
        return False, f"🎁 Бонус уже получен. Следующий через {fmt_time(left)}."
    cont = u["last_bonus"] and now - u["last_bonus"] <= 2 * BONUS_COOLDOWN
    streak = u["streak"] + 1 if cont else 1
    amount = random.randint(300, 700) + (level_of(u["xp"]) - 1) * 50 + (min(streak, 7) - 1) * 100
    db.execute(
        "UPDATE users SET balance=balance+?, last_bonus=?, streak=? WHERE id=?",
        (amount, now, streak, u["id"]),
    )
    db.commit()
    tail = " (максимум серии — 7 дней)" if streak >= 7 else " Заходите каждый день — бонус растёт!"
    return True, f"🎁 Бонус: +{fmt(amount)} 💰\n🔥 Серия: {streak} дн.{tail}"


def claim_aid(u: sqlite3.Row):
    now = int(time.time())
    if u["balance"] >= AID_THRESHOLD:
        return False, f"Пособие положено тем, у кого меньше {AID_THRESHOLD} 💰."
    left = u["last_aid"] + AID_COOLDOWN - now
    if left > 0:
        return False, f"⏳ Следующее пособие через {fmt_time(left)}. А пока можно поработать: /work"
    db.execute("UPDATE users SET balance=balance+?, last_aid=? WHERE id=?", (AID_AMOUNT, now, u["id"]))
    db.commit()
    return True, cash_receipt(u["id"], AID_AMOUNT, "🤝 <b>Пособие начислено</b>") + "\nВставайте на ноги — работа доступна кнопкой «Работа»."


# ───────────────────────── Промокоды ─────────────────────────

PROMO_RE = re.compile(r"[\w-]{3,32}")
PROMO_MAX_FAILS = 5
PROMO_FAIL_WINDOW = 600
promo_fails = {}  # uid -> [timestamps]


def promo_blocked(uid: int) -> int:
    """Сколько секунд осталось до разблокировки (0 — не заблокирован)."""
    now = time.time()
    lst = [t for t in promo_fails.get(uid, []) if now - t < PROMO_FAIL_WINDOW]
    promo_fails[uid] = lst
    if len(lst) >= PROMO_MAX_FAILS:
        return int(PROMO_FAIL_WINDOW - (now - lst[0]))
    return 0


def redeem_promo(uid: int, raw: str):
    """→ (статус, награда). Статусы: ok, invalid, notfound, expired, full, used."""
    code = raw.strip().upper()
    if not PROMO_RE.fullmatch(code):
        return "invalid", 0
    row = db.execute("SELECT * FROM promos WHERE code=?", (code,)).fetchone()
    if row is None:
        return "notfound", 0
    if row["expires"] and row["expires"] < time.time():
        return "expired", 0
    if row["max_uses"] and row["uses"] >= row["max_uses"]:
        return "full", 0
    if db.execute("SELECT 1 FROM promo_uses WHERE code=? AND user_id=?", (code, uid)).fetchone():
        return "used", 0
    try:
        db.execute("INSERT INTO promo_uses(code, user_id, ts) VALUES(?,?,?)", (code, uid, int(time.time())))
        cur = db.execute(
            "UPDATE promos SET uses=uses+1 WHERE code=? AND (max_uses=0 OR uses<max_uses)", (code,)
        )
        if cur.rowcount != 1:
            db.rollback()
            return "full", 0
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (row["reward"], uid))
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return "used", 0
    return "ok", row["reward"]


def create_promo(code: str, reward: int, max_uses: int, hours: float):
    """→ None при успехе или текст ошибки."""
    code = code.strip().upper()
    if not PROMO_RE.fullmatch(code):
        return "Код: 3–32 символа — буквы, цифры, «_» или «-»."
    if not 0 < reward <= MAX_MONEY:
        return "Сумма награды должна быть больше нуля."
    if max_uses < 0 or max_uses > 10 ** 9:
        return "Число активаций: от 0 (без лимита) до 1 000 000 000."
    expires = int(time.time() + hours * 3600) if hours > 0 else 0
    try:
        db.execute(
            "INSERT INTO promos(code, reward, max_uses, uses, expires, created) VALUES(?,?,?,0,?,?)",
            (code, reward, max_uses, expires, int(time.time())),
        )
        db.commit()
    except sqlite3.IntegrityError:
        return f"Промокод {code} уже существует."
    return None


# ───────────────────────── Команды ─────────────────────────

COMMANDS = {}
MENU_BUTTONS = {
    "👤 профиль": "balance",
    "💼 работа": "work",
    "🏢 бизнесы": "business",
    "🎰 игры": "games",
    "🎁 бонус": "bonus",
    "🏆 топ": "top",
    "❓ помощь": "help",
    "🎟 промокоды": "promo_menu",
    "⛏ шахта": "mine",
    "слоты": "casino",
    "рулетка": "roulette",
    "собрать": "collect",
    "копать": "mine",
    "мой профиль": "balance",
    "мой бизнес": "business",
}


def command(*names):
    def deco(fn):
        for n in names:
            COMMANDS[n] = fn
        return fn

    return deco


def main_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="💼 Работа")],
            [KeyboardButton(text="🏢 Бизнесы"), KeyboardButton(text="🎰 Игры")],
            [KeyboardButton(text="🎁 Бонус"), KeyboardButton(text="🏆 Топ")],
            [KeyboardButton(text="🎟 Промокоды"), KeyboardButton(text="⛏ Шахта")],
            [KeyboardButton(text="❓ Помощь")],
        ],
        resize_keyboard=True,
    )


HELP = """🎮 <b>Игровой бот</b>

💰 <b>Экономика</b>
/balance — профиль и баланс
/bonus — ежедневный бонус (чем длиннее серия, тем больше)
/work — работа с заданиями
/mine — шахта, улучшение кирки и рынок руды
/business — бизнесы, /collect — собрать доход
/aid — пособие, если вы на нуле
/promo [код] — активировать промокод
/pay [сумма] — перевод (ответом на сообщение)
/top — богатейшие игроки

🎲 <b>Игры</b>
/games — меню игр с кнопками
/casino [ставка] — слоты
/roulette [ставка] [красное|чёрное|0-36]
/allin — всё или ничего (шанс 48%, выигрыш x2)
/duel [ставка] — дуэль (ответом на сообщение соперника)

/menu — кнопки быстрого доступа
/id — ваш Telegram ID

Ставку можно писать так: 500, 2к, 1.5к, 1кк, все.
Команды можно писать без /: «баланс», «работа», «казино 500», «рулетка 100», «шахта», «бизнесы», «собрать»."""

ADMIN_HELP = """

🛠 <b>Админ</b>
/promo_add КОД СУММА [АКТИВАЦИЙ=1, 0 — без лимита] [ЧАСОВ]
/promo_del КОД
/promo_list
/give [сумма] — выдать себе или ответом на сообщение"""


@command("start")
async def cmd_start(m: Message, args: list, u: sqlite3.Row):
    if m.chat.type == "private":
        await m.reply(HELP + "\n\nКнопки внизу — быстрый доступ 👇", reply_markup=main_keyboard())
    else:
        await m.reply(HELP)


@command("help", "помощь", "команды")
async def cmd_help(m: Message, args: list, u: sqlite3.Row):
    await m.reply(HELP + (ADMIN_HELP if u["id"] in ADMIN_IDS else ""))


@command("menu", "меню")
async def cmd_menu(m: Message, args: list, u: sqlite3.Row):
    await m.reply("Меню включено 👇", reply_markup=main_keyboard())


@command("id")
async def cmd_id(m: Message, args: list, u: sqlite3.Row):
    await m.reply(f"Ваш Telegram ID: <code>{u['id']}</code>")


def profile_view(u: sqlite3.Row):
    uid = u["id"]
    lvl = level_of(u["xp"])
    now = int(time.time())
    rank = db.execute("SELECT COUNT(*)+1 AS r FROM users WHERE balance>?", (u["balance"],)).fetchone()["r"]
    rows = biz_rows(uid)
    income = sum(hourly(r) for r in rows)
    stored = sum(pending_income(r, now) for r in rows)
    lines = [
        f"👤 {mention(uid, u['name'])}",
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>  ·  🏆 место #{rank}",
        f"⭐ Уровень {lvl}: {bar((u['xp'] % 100) / 100)} {u['xp'] % 100}/100 XP",
    ]
    if rows:
        lines.append(f"🏢 Бизнесов: {len(rows)} · {fmt(income)}/ч · накоплено {fmt(stored)}")
    if u["streak"]:
        lines.append(f"🔥 Серия бонусов: {u['streak']} дн.")
    return "\n".join(lines), kbd(nav_rows(uid))


@command("balance", "баланс", "б", "профиль", "profile")
async def cmd_balance(m: Message, args: list, u: sqlite3.Row):
    text, markup = profile_view(u)
    await m.reply(text, reply_markup=markup)


@command("bonus", "бонус")
async def cmd_bonus(m: Message, args: list, u: sqlite3.Row):
    _, text = claim_bonus(u)
    await m.reply(text)


@command("aid", "пособие", "помощь_бедным")
async def cmd_aid(m: Message, args: list, u: sqlite3.Row):
    _, text = claim_aid(u)
    await m.reply(text)


def top_view(u: sqlite3.Row):
    rows = db.execute("SELECT id, name, balance FROM users ORDER BY balance DESC LIMIT 10").fetchall()
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Топ игроков</b>\n"]
    for i, r in enumerate(rows):
        icon = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{icon} {html.escape(r['name'])} — {fmt(r['balance'])}")
    rank = db.execute("SELECT COUNT(*)+1 AS r FROM users WHERE balance>?", (u["balance"],)).fetchone()["r"]
    lines.append(f"\nВаше место: #{rank} · {fmt(u['balance'])}")
    return "\n".join(lines), kbd(nav_rows(u["id"]))


@command("top", "топ")
async def cmd_top(m: Message, args: list, u: sqlite3.Row):
    text, markup = top_view(u)
    await m.reply(text, reply_markup=markup)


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
    if amount is None or amount > MAX_MONEY:
        return
    target = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    t = get_user(target.id, target.full_name)
    change_balance(t["id"], amount)
    await m.reply(f"✅ Выдано {fmt(amount)} игроку {mention(t['id'], t['name'])}")


# ── меню промокодов ──

promo_waiting = set()  # uid, от которого ожидаем код


def promo_menu_markup(uid: int):
    return kbd([
        [("✍️ Ввести промокод", f"promo:{uid}:enter")],
        [("📜 История активаций", f"promo:{uid}:history")],
    ])


@command("promo_menu", "промокоды", "promocodes")
async def cmd_promo_menu(m: Message, args: list, u: sqlite3.Row):
    promo_waiting.discard(u["id"])
    await m.reply(
        "🎟 <b>Промокоды</b>\n\n"
        "Здесь можно активировать код и посмотреть историю полученных наград.",
        reply_markup=promo_menu_markup(u["id"]),
    )


async def cb_promo(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if action == "enter":
        promo_waiting.add(uid)
        await safe_edit(
            c.message,
            "✍️ <b>Введите промокод следующим сообщением.</b>\n"
            "Для отмены отправьте /cancel.",
            kbd([[("⬅️ Назад", f"promo:{uid}:back")]]),
        )
        await safe_answer(c)
        return
    if action == "history":
        rows = db.execute(
            "SELECT pu.code, pu.ts, p.reward FROM promo_uses pu "
            "LEFT JOIN promos p ON p.code=pu.code "
            "WHERE pu.user_id=? ORDER BY pu.ts DESC LIMIT 20",
            (uid,),
        ).fetchall()
        if rows:
            lines = ["📜 <b>История активаций</b>\n"]
            for row in rows:
                reward = f"+{fmt(row['reward'])} 💰" if row["reward"] is not None else "код удалён"
                lines.append(f"🎟 <code>{html.escape(row['code'])}</code> — {reward}")
            body = "\n".join(lines)
        else:
            body = "📜 <b>История активаций</b>\nПока вы не активировали ни одного промокода."
        await safe_edit(c.message, body, promo_menu_markup(uid))
        await safe_answer(c)
        return
    promo_waiting.discard(uid)
    await safe_edit(
        c.message,
        "🎟 <b>Промокоды</b>\nВыберите действие.",
        promo_menu_markup(uid),
    )
    await safe_answer(c)


# ── промокоды: игрок ──


@command("promo", "промо", "промокод")
async def cmd_promo(m: Message, args: list, u: sqlite3.Row):
    if not args:
        await m.reply("Использование: /promo [код]")
        return
    wait = promo_blocked(u["id"])
    if wait:
        await m.reply(f"🚫 Слишком много неверных попыток. Подождите {fmt_time(wait)}.")
        return
    status, reward = redeem_promo(u["id"], args[0])
    if status == "ok":
        await m.reply(cash_receipt(u["id"], reward, "🎟 <b>Промокод активирован!</b>"))
        return
    if status in ("invalid", "notfound"):
        promo_fails.setdefault(u["id"], []).append(time.time())
    texts = {
        "invalid": "❌ Неверный формат кода.",
        "notfound": "❌ Такого промокода нет.",
        "expired": "⌛ Срок действия промокода истёк.",
        "full": "😕 Промокод уже использовали максимальное число раз.",
        "used": "Вы уже активировали этот промокод.",
    }
    await m.reply(texts[status])


# ── промокоды: админ ──


@command("promo_add", "промо_добавить")
async def cmd_promo_add(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    usage = "Использование: /promo_add КОД СУММА [АКТИВАЦИЙ=1, 0 — без лимита] [ЧАСОВ действия]"
    if len(args) < 2:
        await m.reply(usage)
        return
    reward = parse_amount(args[1], 0)
    try:
        max_uses = int(args[2]) if len(args) > 2 else 1
        hours = float(args[3].replace(",", ".")) if len(args) > 3 else 0.0
    except ValueError:
        await m.reply(usage)
        return
    if reward is None:
        await m.reply(usage)
        return
    err = create_promo(args[0], reward, max_uses, hours)
    if err:
        await m.reply(f"❌ {html.escape(err)}")
        return
    lim = "без лимита" if max_uses == 0 else f"{max_uses} акт."
    exp = f", действует {hours:g} ч" if hours > 0 else ", без срока"
    await m.reply(f"✅ Промокод <code>{html.escape(args[0].upper())}</code>: {fmt(reward)} 💰, {lim}{exp}")


@command("promo_del", "промо_удалить")
async def cmd_promo_del(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    if not args:
        await m.reply("Использование: /promo_del КОД")
        return
    code = args[0].strip().upper()
    cur = db.execute("DELETE FROM promos WHERE code=?", (code,))
    db.execute("DELETE FROM promo_uses WHERE code=?", (code,))
    db.commit()
    await m.reply("🗑 Удалён." if cur.rowcount else "Такого кода нет.")


@command("promo_list", "промо_список")
async def cmd_promo_list(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    rows = db.execute("SELECT * FROM promos ORDER BY created DESC LIMIT 30").fetchall()
    if not rows:
        await m.reply("Промокодов пока нет. Создать: /promo_add КОД СУММА")
        return
    now = time.time()
    lines = ["🎟 <b>Промокоды</b>\n"]
    for r in rows:
        used = f"{r['uses']}/{r['max_uses']}" if r["max_uses"] else f"{r['uses']}/∞"
        if r["expires"]:
            exp = "истёк" if r["expires"] < now else f"ещё {fmt_time(r['expires'] - now)}"
        else:
            exp = "без срока"
        lines.append(f"<code>{html.escape(r['code'])}</code> — {fmt(r['reward'])} · {used} · {exp}")
    await m.reply("\n".join(lines))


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


def work_view(u: sqlite3.Row):
    uid = u["id"]
    lvl = level_of(u["xp"])
    left = u["last_work"] + WORK_COOLDOWN - int(time.time())
    if left > 0:
        return f"⏳ Вы устали. Следующая смена через {fmt_time(left)}.", kbd(nav_rows(uid))
    lines = [f"💼 <b>Выберите работу</b> (ваш уровень: {lvl})\n"]
    rows = []
    for idx, (_, title, min_lvl, (lo, hi)) in enumerate(JOBS):
        if lvl >= min_lvl:
            lines.append(f"{title} — {fmt(lo)}–{fmt(hi)}")
            rows.append([(f"{title} · {fmt(lo)}–{fmt(hi)}", f"work:{uid}:{idx}")])
        else:
            lines.append(f"🔒 {title} — с {min_lvl} уровня")
    lines.append("\nЗа смену нужно решить задание. Верный ответ — оплата и опыт.")
    return "\n".join(lines), kbd(rows + nav_rows(uid))


@command("work", "работа", "работать", "работы")
async def cmd_work(m: Message, args: list, u: sqlite3.Row):
    text, markup = work_view(u)
    await m.reply(text, reply_markup=markup)


# ───────────────────────── Шахта и рынок руды ─────────────────────────

def mining_row(uid: int):
    row = db.execute("SELECT * FROM mining WHERE user_id=?", (uid,)).fetchone()
    if row is None:
        db.execute("INSERT INTO mining(user_id) VALUES(?)", (uid,))
        db.commit()
        row = db.execute("SELECT * FROM mining WHERE user_id=?", (uid,)).fetchone()
    return row

def mine_level(xp: int) -> int:
    return xp // 100 + 1

def refresh_market() -> None:
    now = int(time.time())
    latest = db.execute("SELECT MAX(updated) AS t FROM ore_market").fetchone()["t"] or 0
    if now - latest < MARKET_REFRESH:
        return
    for ore in ORES:
        old = db.execute("SELECT price FROM ore_market WHERE ore_id=?", (ore[0],)).fetchone()
        base = old["price"] if old else ore[2]
        # Колебания умеренные: цена за обновление меняется на 8–15%, без обнуления.
        factor = random.uniform(0.92, 1.08)
        price = max(int(ore[2] * 0.60), min(int(ore[2] * 1.60), int(base * factor)))
        db.execute("INSERT INTO ore_market(ore_id,price,updated) VALUES(?,?,?) ON CONFLICT(ore_id) DO UPDATE SET price=excluded.price, updated=excluded.updated", (ore[0], price, now))
    db.commit()

def market_price(ore_id: str) -> int:
    refresh_market()
    row = db.execute("SELECT price FROM ore_market WHERE ore_id=?", (ore_id,)).fetchone()
    return row["price"] if row else ORE_BY_ID[ore_id][2]

def mine_view(uid: int, notice: str = ""):
    m = mining_row(uid)
    lvl = mine_level(m["xp"])
    xp_in_level = m["xp"] % 100
    inv = db.execute(
        "SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0 ORDER BY amount DESC",
        (uid,),
    ).fetchall()
    total_value = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
    next_cost = PICKAXE_COSTS.get(m["pickaxe"] + 1)

    lines = [
        "⛏ <b>ШАХТА</b>",
        f"⛏ Шахтёр: <b>ур. {lvl}</b>  ·  ⭐ {xp_in_level}/100 XP",
        f"🪓 Кирка: <b>ур. {m['pickaxe']}</b>",
        "",
        "Нажимай «Добыть» — без ожидания, энергии и лимита попыток.",
    ]
    if notice:
        lines.extend(["", notice])
    lines.extend(["", "🎒 <b>Рюкзак</b>"])
    if inv:
        for r in inv:
            ore = ORE_BY_ID.get(r["ore_id"])
            if ore:
                lines.append(f"{ore[1]} × <b>{r['amount']}</b>  ·  {fmt(market_price(r['ore_id']))} 💰/шт")
        lines.append(f"\n💵 Оценка руды: <b>{fmt(total_value)} 💰</b>")
    else:
        lines.append("Пока пусто. Первая добыча уже ждёт тебя!")
    if next_cost:
        lines.append(f"\n🛠 Следующая кирка: ур. {m['pickaxe'] + 1} за <b>{fmt(next_cost)} 💰</b>")
    else:
        lines.append("\n🛠 Кирка максимального уровня")

    rows = [
        [("⛏ Добыть руду", f"mine:{uid}:dig"), ("📊 Рынок", f"mine:{uid}:market")],
        [("💰 Продать руду", f"mine:{uid}:sell"), ("🪓 Улучшить кирку", f"mine:{uid}:upgrade")],
        [("👤 Профиль", f"nav:{uid}:profile"), ("🎮 Игры", f"nav:{uid}:games")],
    ]
    return "\n".join(lines), kbd(rows)

@command("mine", "шахта", "копать", "добыча")
async def cmd_mine(m: Message, args: list, u: sqlite3.Row):
    text, markup = mine_view(u["id"])
    await m.reply(text, reply_markup=markup)

async def cb_mine(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    m = mining_row(uid)
    note = None
    alert = False
    if action == "dig":
        now = int(time.time())
        lvl = mine_level(m["xp"])
        eligible = [o for o in ORES if o[3] <= lvl and o[3] <= m["pickaxe"] * 2]
        weights = [o[4] for o in eligible]
        ore = random.choices(eligible, weights=weights, k=1)[0]
        qty = random.randint(1, 2 + min(m["pickaxe"] // 2, 4))
        xp_gain = random.randint(12, 20)
        db.execute("UPDATE mining SET xp=xp+?, last_mine=0 WHERE user_id=?", (xp_gain, uid))
        db.execute("INSERT INTO ore_inventory(user_id,ore_id,amount) VALUES(?,?,?) ON CONFLICT(user_id,ore_id) DO UPDATE SET amount=amount+excluded.amount", (uid, ore[0], qty))
        db.commit()
        new_lvl = mine_level(m["xp"] + xp_gain)
        note = f"🎉 <b>ДОБЫЧА УДАЛАСЬ!</b>\n{ore[1]} × <b>{qty}</b>\n⭐ Опыт: +{xp_gain}"
        if new_lvl > lvl:
            note += f"\n🏆 <b>Новый уровень шахтёра: {new_lvl}!</b>"
    elif action == "sell":
        refresh_market()
        inv = db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0", (uid,)).fetchall()
        total = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
        if total <= 0:
            note = f"🧺 <b>Продажа не состоялась</b>\nВ рюкзаке пока нет руды.\n💰 Получено: <b>+0</b>\n👛 Баланс: <b>{fmt(balance_of(uid))}</b>"
        else:
            db.execute("DELETE FROM ore_inventory WHERE user_id=?", (uid,))
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (total, uid))
            db.commit()
            note = f"💰 <b>РУДА ПРОДАНА!</b>\nВыручка: <b>+{fmt(total)}</b> 💰\n👛 Новый баланс: <b>{fmt(balance_of(uid))}</b> 💰"
    elif action == "upgrade":
        next_level = m["pickaxe"] + 1
        cost = PICKAXE_COSTS.get(next_level)
        if cost is None:
            note, alert = "Кирка уже максимального уровня", True
        elif not charge(uid, cost):
            note, alert = f"Не хватает денег. Нужно {fmt(cost)} 💰", True
        else:
            db.execute("UPDATE mining SET pickaxe=? WHERE user_id=?", (next_level, uid))
            db.commit()
            note = f"🪓 <b>КИРКА УЛУЧШЕНА!</b>\nНовый уровень: <b>{next_level}</b>\n👛 Остаток баланса: <b>{fmt(balance_of(uid))}</b> 💰"
    elif action == "market":
        refresh_market()
        lines = ["📈 <b>РЫНОК РУДЫ</b>", "Текущие цены за 1 штуку:", ""]
        for ore in ORES:
            price = market_price(ore[0])
            lines.append(f"{ore[1]} — <b>{fmt(price)} 💰</b> за штуку · доступна с ур. {ore[3]}")
        lines.append("\nПродавайте руду, когда цена вас устраивает.")
        await safe_edit(c.message, "\n".join(lines), kbd([[ ("⬅️ В шахту", f"mine:{uid}:menu") ]]))
        await safe_answer(c)
        return
    text, markup = mine_view(uid, notice=note or "")
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ───────────────────────── Игры: меню ─────────────────────────


def games_view(u: sqlite3.Row):
    uid = u["id"]
    text = (
        f"🎮 <b>Игры</b>\n💰 Баланс: <b>{fmt(u['balance'])}</b>\n\n"
        "🎰 Слоты — три семёрки x20\n🎡 Рулетка — красное/чёрное x2, зеро x36\n"
        f"💥 Все или ничего — шанс {int(ALLIN_WIN_CHANCE * 100)}%, выигрыш x2\n"
        "⚔️ Дуэль — на ставку против другого игрока"
    )
    rows = [
        [("🎰 Слоты", f"g:{uid}:slots"), ("🎡 Рулетка", f"g:{uid}:roul")],
        [("💥 Все или ничего", f"g:{uid}:allin"), ("⚔️ Дуэль", f"g:{uid}:duel")],
    ]
    return text, kbd(rows + nav_rows(uid))


@command("games", "игры", "игра")
async def cmd_games(m: Message, args: list, u: sqlite3.Row):
    text, markup = games_view(u)
    await m.reply(text, reply_markup=markup)


# ───────────────────────── Казино: слоты ─────────────────────────


async def run_slots(msg: Message, uid: int, bet: int) -> None:
    if not charge(uid, bet):
        await msg.answer("Не хватает денег.")
        return
    dice = await msg.answer_dice(emoji="🎰")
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
        change_balance(uid, win)
    net = win - bet
    sign = "+" if net >= 0 else "−"
    text = f"{line}\n{title}\n{sign}{fmt(abs(net))} · баланс: <b>{fmt(balance_of(uid))}</b>{broke_hint(uid)}"
    markup = kbd([[(f"🔁 Ещё раз · {fmt(bet)}", f"sl:{uid}:{bet}")], [("🎮 Игры", f"g:{uid}:menu")]])
    await dice.reply(text, reply_markup=markup)


@command("casino", "казино", "слоты", "slots")
async def cmd_casino(m: Message, args: list, u: sqlite3.Row):
    bet = await get_bet(m, args, u, "Использование: /casino [ставка] — или откройте /games")
    if bet is None:
        return
    await run_slots(m, u["id"], bet)


# ───────────────────────── Казино: рулетка ─────────────────────────


def roulette_play(uid: int, bet: int, kind: str, number):
    """→ текст результата или None, если не хватило денег."""
    if not charge(uid, bet):
        return None
    spin = random.randint(0, 36)
    color = "🟢" if spin == 0 else ("🔴" if spin in RED_NUMBERS else "⚫")
    if kind == "number":
        win = bet * 36 if spin == number else 0
    elif kind == "red":
        win = bet * 2 if color == "🔴" else 0
    else:
        win = bet * 2 if color == "⚫" else 0
    if win:
        change_balance(uid, win)
    net = win - bet
    text = f"🎯 Выпало: {color} <b>{spin}</b>\n"
    text += f"🎉 Выигрыш: +{fmt(net)}" if win else f"😢 Проигрыш: −{fmt(bet)}"
    return f"{text}\nБаланс: <b>{fmt(balance_of(uid))}</b>{broke_hint(uid)}"


@command("roulette", "рулетка", "рул")
async def cmd_roulette(m: Message, args: list, u: sqlite3.Row):
    usage = "Использование: /roulette [ставка] [красное|чёрное|число 0-36] — или откройте /games"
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
    text = roulette_play(u["id"], bet, kind, number)
    await m.reply(text or "Не хватает денег.")


# ───────────────────────── Все или ничего ─────────────────────────

allin_pending = {}  # "chat:msg" -> (uid, ts)


def allin_prompt(u: sqlite3.Row):
    uid = u["id"]
    text = (
        f"💥 <b>Все или ничего!</b>\nСтавка: весь баланс — <b>{fmt(u['balance'])}</b>\n"
        f"Шанс выиграть: {int(ALLIN_WIN_CHANCE * 100)}%, выигрыш x2."
    )
    markup = kbd([[("🔥 Рискнуть", f"allin:{uid}:y"), ("Отмена", f"allin:{uid}:n")]])
    return text, markup


def allin_register(msg: Message, uid: int) -> None:
    now = time.time()
    for k in [k for k, v in allin_pending.items() if now - v[1] > 300]:
        allin_pending.pop(k, None)
    allin_pending[f"{msg.chat.id}:{msg.message_id}"] = (uid, now)


@command("allin", "вабанк", "ва-банк", "ва_банк", "все_или_ничего")
async def cmd_allin(m: Message, args: list, u: sqlite3.Row):
    if u["balance"] < ALLIN_MIN_BALANCE:
        await m.reply(f"Для игры нужно минимум {ALLIN_MIN_BALANCE} 💰")
        return
    text, markup = allin_prompt(u)
    sent = await m.reply(text, reply_markup=markup)
    allin_register(sent, u["id"])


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
    markup = kbd([[("⚔️ Принять", f"duel:{duel_id}:y"), ("Отказаться", f"duel:{duel_id}:n")]])
    await m.answer(
        f"⚔️ {mention(u['id'], u['name'])} вызывает {mention(t['id'], t['name'])} на дуэль!\n"
        f"Ставка: <b>{fmt(bet)}</b> каждый. На ответ — {DUEL_TTL // 60} мин.",
        reply_markup=markup,
    )


# ───────────────────────── Бизнесы ─────────────────────────


def biz_rows(uid: int) -> list:
    rows = db.execute("SELECT * FROM biz WHERE user_id=?", (uid,)).fetchall()
    return sorted(rows, key=lambda r: BIZ_ORDER.get(r["biz_id"], 99))


def get_biz(uid: int, bid: str):
    return db.execute("SELECT * FROM biz WHERE user_id=? AND biz_id=?", (uid, bid)).fetchone()


def hourly(row: sqlite3.Row) -> int:
    return BIZ_BY_ID[row["biz_id"]][3] * row["level"]


def cap_hours(row: sqlite3.Row) -> int:
    return BIZ_MANAGER_HOURS if row["manager"] else BIZ_BASE_HOURS


def pending_income(row: sqlite3.Row, now: int) -> int:
    hours = min(max(now - row["last_collect"], 0) / 3600, cap_hours(row))
    return int(hourly(row) * hours)


def storage_bar(row: sqlite3.Row, now: int) -> str:
    cap = cap_hours(row)
    hours = min(max(now - row["last_collect"], 0) / 3600, cap)
    return f"{bar(hours / cap)} {hours:.1f}/{cap} ч"


def upgrade_cost(price: int, level: int) -> int:
    return price * level


def invested(price: int, level: int) -> int:
    """Сколько вложено в бизнес: покупка + все улучшения (без менеджера)."""
    return price * (1 + level * (level - 1) // 2)


def sell_value(row: sqlite3.Row) -> int:
    return invested(BIZ_BY_ID[row["biz_id"]][2], row["level"]) // 2


def collect_rows(uid: int, bid: str = None) -> int:
    now = int(time.time())
    rows = [get_biz(uid, bid)] if bid else biz_rows(uid)
    rows = [r for r in rows if r is not None]
    total = sum(pending_income(r, now) for r in rows)
    for r in rows:
        db.execute(
            "UPDATE biz SET last_collect=? WHERE user_id=? AND biz_id=?", (now, uid, r["biz_id"])
        )
    db.commit()
    if total:
        change_balance(uid, total)
    return total


def biz_main_view(u: sqlite3.Row):
    uid = u["id"]
    now = int(time.time())
    rows = biz_rows(uid)
    total = sum(pending_income(r, now) for r in rows)
    income = sum(hourly(r) for r in rows)
    lines = [
        "🏢 <b>Мои бизнесы</b>",
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>",
        f"📊 Владение: <b>{len(rows)}/{len(BUSINESSES)}</b>",
    ]
    if rows:
        lines.append(f"📈 Доход: {fmt(income)}/ч · 📦 накоплено: {fmt(total)}\n")
        for r in rows:
            title = BIZ_BY_ID[r["biz_id"]][1]
            mgr = " 🧑‍💼" if r["manager"] else ""
            lines.append(f"{title} · ур. {r['level']}{mgr} · {fmt(hourly(r))}/ч\n   {storage_bar(r, now)}")
    else:
        lines.append("\nУ вас пока нет бизнесов. Загляните в магазин и купите первый 👇")
    keys = []
    if total > 0:
        keys.append([(f"💰 Собрать всё · {fmt(total)}", f"biz:{uid}:colall:0")])
    keys.append([("🛒 Магазин бизнесов", f"biz:{uid}:shop:0")])
    owned = [(f"{BIZ_BY_ID[r['biz_id']][1]} · ур.{r['level']}", f"biz:{uid}:card:{r['biz_id']}") for r in rows]
    keys += chunk(owned, 2)
    return "\n".join(lines), kbd(keys + nav_rows(uid))


def biz_shop_view(u: sqlite3.Row):
    uid = u["id"]
    owned_ids = {r["biz_id"] for r in biz_rows(uid)}
    avail = [b for b in BUSINESSES if b[0] not in owned_ids]
    lines = ["🛒 <b>Магазин бизнесов</b>", f"💰 Баланс: <b>{fmt(u['balance'])}</b>"]
    keys = []
    for bid, title, price, inc in avail:
        lines.append(f"\n{title}\n   💵 {fmt(price)} · 📈 {fmt(inc)}/ч · окупается за ~{price / inc:.0f} ч")
        keys.append([(f"🛒 {title} · {fmt(price)}", f"biz:{uid}:buy:{bid}")])
    if not avail:
        lines.append("\nВы владеете всеми бизнесами! 🏆")
    keys.append([("⬅️ Мои бизнесы", f"biz:{uid}:main:0")])
    return "\n".join(lines), kbd(keys)


def biz_card_view(u: sqlite3.Row, bid: str):
    uid = u["id"]
    row = get_biz(uid, bid)
    if row is None:
        return biz_main_view(u)
    _, title, price, inc = BIZ_BY_ID[bid]
    now = int(time.time())
    lvl = row["level"]
    pend = pending_income(row, now)
    lines = [
        f"{title} · уровень {lvl}/{MAX_BIZ_LEVEL}",
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>\n",
        f"📈 Доход: {fmt(hourly(row))}/ч",
        f"📦 Накоплено: {fmt(pend)}\n   {storage_bar(row, now)}",
        f"🧑‍💼 Менеджер: {'нанят — копит до ' + str(BIZ_MANAGER_HOURS) + ' ч' if row['manager'] else 'нет — копит до ' + str(BIZ_BASE_HOURS) + ' ч'}",
    ]
    keys = []
    if pend > 0:
        keys.append([(f"💰 Собрать · {fmt(pend)}", f"biz:{uid}:col:{bid}")])
    if lvl < MAX_BIZ_LEVEL:
        cost = upgrade_cost(price, lvl)
        lines.append(f"⬆️ Улучшение до {lvl + 1} ур.: {fmt(cost)} (доход +{fmt(inc)}/ч)")
        keys.append([(f"⬆️ Улучшить до {lvl + 1} ур. · {fmt(cost)}", f"biz:{uid}:up:{bid}")])
    else:
        lines.append("⭐ Максимальный уровень")
    if not row["manager"]:
        keys.append([(f"🧑‍💼 Нанять менеджера · {fmt(price)}", f"biz:{uid}:mgr:{bid}")])
    lines.append(f"💸 Цена продажи: {fmt(sell_value(row))}")
    keys.append([("💸 Продать", f"biz:{uid}:sell:{bid}"), ("⬅️ Назад", f"biz:{uid}:main:0")])
    return "\n".join(lines), kbd(keys)


def biz_sell_view(u: sqlite3.Row, bid: str):
    uid = u["id"]
    row = get_biz(uid, bid)
    if row is None:
        return biz_main_view(u)
    now = int(time.time())
    title = BIZ_BY_ID[bid][1]
    text = (
        f"💸 <b>Продать {title}?</b>\n"
        f"Вы получите: {fmt(sell_value(row))} (половина вложений) + накопленное {fmt(pending_income(row, now))}.\n"
        "Менеджер не возвращается. Действие нельзя отменить."
    )
    return text, kbd([[("✅ Да, продать", f"biz:{uid}:sellok:{bid}"), ("❌ Отмена", f"biz:{uid}:card:{bid}")]])


@command("business", "бизнес", "бизнесы", "биз")
async def cmd_business(m: Message, args: list, u: sqlite3.Row):
    text, markup = biz_main_view(u)
    await m.reply(text, reply_markup=markup)


@command("collect", "собрать")
async def cmd_collect(m: Message, args: list, u: sqlite3.Row):
    total = collect_rows(u["id"])
    if total:
        await m.reply(cash_receipt(u["id"], total, "🏢 <b>Доход бизнесов собран</b>"))
    else:
        await m.reply(f"🏢 Пока нечего собирать.\nПолучено: <b>+0</b> 💰\nТекущий баланс: <b>{fmt(balance_of(u['id']))}</b> 💰\nОткройте меню «Бизнесы».")


# ───────────────────────── Обработка сообщений ─────────────────────────

dp = Dispatcher()


@dp.message(F.text)
async def on_text(m: Message):
    if m.from_user is None or m.from_user.is_bot:
        return
    text = m.text.strip()
    uid = m.from_user.id
    if text.lower() == "/cancel" and uid in promo_waiting:
        promo_waiting.discard(uid)
        await m.reply("Ввод промокода отменён.", reply_markup=main_keyboard())
        return
    if uid in promo_waiting and not text.startswith("/"):
        promo_waiting.discard(uid)
        u = get_user(uid, m.from_user.full_name)
        wait = promo_blocked(uid)
        if wait:
            await m.reply(f"🚫 Слишком много неверных попыток. Подождите {fmt_time(wait)}.")
            return
        status, reward = redeem_promo(uid, text)
        if status == "ok":
            await m.reply(cash_receipt(uid, reward, "🎟 <b>Промокод активирован!</b>"), reply_markup=main_keyboard())
            return
        if status in ("invalid", "notfound"):
            promo_fails.setdefault(uid, []).append(time.time())
        promo_texts = {
            "invalid": "❌ Неверный формат кода.",
            "notfound": "❌ Такого промокода нет.",
            "expired": "⌛ Срок действия промокода истёк.",
            "full": "😕 Промокод уже использовали максимальное число раз.",
            "used": "Вы уже активировали этот промокод.",
        }
        await m.reply(promo_texts[status], reply_markup=promo_menu_markup(uid))
        return
    cmd = MENU_BUTTONS.get(text.lower())
    args = []
    if cmd is None:
        parts = text.split()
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
    try:
        await fn(m, args, u)
    except Exception:
        logging.exception("Ошибка в команде %s", cmd)
        try:
            await m.reply("⚠️ Что-то пошло не так, попробуйте ещё раз.")
        except Exception:
            pass


# ───────────────────────── Кнопки ─────────────────────────

VIEWS = {
    "profile": profile_view,
    "work": work_view,
    "biz": biz_main_view,
    "games": games_view,
    "top": top_view,
}


async def cb_nav(c: CallbackQuery, p: list):
    uid, where = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    note = None
    if where == "bonus":
        _, note = claim_bonus(u)
        where = "profile"
    view = VIEWS.get(where)
    if view is None:
        await safe_answer(c)
        return
    text, markup = view(get_user(uid, c.from_user.full_name))
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note, bool(note))


async def cb_work(c: CallbackQuery, p: list):
    uid, idx = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    left = u["last_work"] + WORK_COOLDOWN - int(time.time())
    if left > 0:
        await safe_answer(c, f"Отдых ещё {fmt_time(left)}", True)
        return
    if not 0 <= idx < len(JOBS):
        await safe_answer(c)
        return
    job = JOBS[idx]
    if level_of(u["xp"]) < job[2]:
        await safe_answer(c, "Эта работа вам пока недоступна", True)
        return
    db.execute("UPDATE users SET last_work=? WHERE id=?", (int(time.time()), uid))
    db.commit()
    question, answer, opts = make_task(idx)
    tasks[uid] = {"job": idx, "answer": answer, "opts": opts, "ts": time.time()}
    rows = chunk([(str(o), f"ans:{uid}:{i}") for i, o in enumerate(opts)], 2)
    await safe_edit(
        c.message,
        f"{job[1]}\n\n📝 Задание: сколько будет <b>{question}</b>?\n⏱ У вас {TASK_TIME_LIMIT} секунд.",
        kbd(rows),
    )
    await safe_answer(c)


async def cb_answer(c: CallbackQuery, p: list):
    uid, i = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    task = tasks.pop(uid, None)
    if task is None:
        await safe_answer(c, "Задание уже закрыто", True)
        return
    u = get_user(uid, c.from_user.full_name)
    markup = kbd(nav_rows(uid))
    if time.time() - task["ts"] > TASK_TIME_LIMIT:
        await safe_edit(c.message, "⌛ Время вышло — смена потеряна.", markup)
        await safe_answer(c)
        return
    job = JOBS[task["job"]]
    if task["opts"][i] == task["answer"]:
        lo, hi = job[3]
        lvl = level_of(u["xp"])
        pay = int(random.randint(lo, hi) * (1 + 0.05 * (lvl - 1)))
        xp = 25
        text = f"✅ Верно!\n{cash_receipt(uid, pay, '💼 <b>Оплата за смену</b>')}\n⭐ Опыт: +{xp} XP."
    else:
        pay, xp = 0, 5
        text = f"❌ Неверно. Правильный ответ: {task['answer']}.\nПолучено: <b>+0</b> 💰\nТекущий баланс: <b>{fmt(balance_of(uid))}</b> 💰\n⭐ +{xp} XP за старание."
    old_level = level_of(u["xp"])
    db.execute("UPDATE users SET balance=balance+?, xp=xp+? WHERE id=?", (pay, xp, uid))
    db.commit()
    if level_of(u["xp"] + xp) > old_level:
        text += f"\n🎉 Новый уровень: {level_of(u['xp'] + xp)}!"
    text += f"\n⏳ Следующая смена через {fmt_time(WORK_COOLDOWN)}."
    await safe_edit(c.message, f"{job[1]}\n\n{text}", markup)
    await safe_answer(c)


async def cb_games(c: CallbackQuery, p: list):
    uid, where = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    back = [("⬅️ Игры", f"g:{uid}:menu")]
    if where == "menu":
        text, markup = games_view(u)
    elif where == "slots":
        text = (
            f"🎰 <b>Слоты</b> · баланс {fmt(u['balance'])}\nВыберите ставку.\n"
            "Три семёрки x20 · три одинаковых x8 · пара — возврат 50%.\n"
            "Своя ставка: /casino 777"
        )
        markup = kbd(chunk([(fmt(b), f"sl:{uid}:{b}") for b in BET_PRESETS], 3) + [back])
    elif where == "roul":
        text = (
            f"🎡 <b>Рулетка</b> · баланс {fmt(u['balance'])}\nВыберите ставку, затем цвет.\n"
            "Своя ставка или число: /roulette 500 17"
        )
        markup = kbd(chunk([(fmt(b), f"rb:{uid}:{b}") for b in BET_PRESETS], 3) + [back])
    elif where == "allin":
        if u["balance"] < ALLIN_MIN_BALANCE:
            await safe_answer(c, f"Для игры нужно минимум {ALLIN_MIN_BALANCE} 💰", True)
            return
        text, markup = allin_prompt(u)
        allin_register(c.message, uid)
    elif where == "duel":
        text = (
            "⚔️ <b>Дуэль</b>\nВ группе ответьте на сообщение соперника командой "
            f"/duel [ставка]. Победитель забирает банк (комиссия {int(DUEL_FEE * 100)}%)."
        )
        markup = kbd([back])
    else:
        await safe_answer(c)
        return
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


async def cb_slots(c: CallbackQuery, p: list):
    uid, bet = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    if bet < MIN_BET or u["balance"] < bet:
        await safe_answer(c, f"Не хватает денег. Баланс: {fmt(u['balance'])}", True)
        return
    await safe_answer(c)
    await run_slots(c.message, uid, bet)


async def cb_roul_bet(c: CallbackQuery, p: list):
    uid, bet = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    if bet < MIN_BET or u["balance"] < bet:
        await safe_answer(c, f"Не хватает денег. Баланс: {fmt(u['balance'])}", True)
        return
    rows = [
        [("🔴 Красное x2", f"rl:{uid}:{bet}:r"), ("⚫ Чёрное x2", f"rl:{uid}:{bet}:b")],
        [("🟢 Зеро x36", f"rl:{uid}:{bet}:z")],
        [("⬅️ Другая ставка", f"g:{uid}:roul")],
    ]
    await safe_edit(c.message, f"🎡 <b>Рулетка</b> · ставка {fmt(bet)}\nНа что ставите?", kbd(rows))
    await safe_answer(c)


async def cb_roul(c: CallbackQuery, p: list):
    uid, bet, ch = int(p[0]), int(p[1]), p[2]
    if not await owner_check(c, uid):
        return
    spec = {"r": ("red", None), "b": ("black", None), "z": ("number", 0)}.get(ch)
    if spec is None or bet < MIN_BET:
        await safe_answer(c)
        return
    text = roulette_play(uid, bet, spec[0], spec[1])
    if text is None:
        await safe_answer(c, f"Не хватает денег. Баланс: {fmt(balance_of(uid))}", True)
        return
    rows = [
        [(f"🔁 Ещё раз · {fmt(bet)}", f"rl:{uid}:{bet}:{ch}")],
        [("🎡 Другая ставка", f"g:{uid}:roul"), ("🎮 Игры", f"g:{uid}:menu")],
    ]
    await safe_edit(c.message, text, kbd(rows))
    await safe_answer(c)


async def cb_allin(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    markup = kbd([[("🎮 Игры", f"g:{uid}:menu")]])
    key = f"{c.message.chat.id}:{c.message.message_id}"
    entry = allin_pending.pop(key, None)
    if entry is None or time.time() - entry[1] > 120:
        await safe_edit(c.message, "Ставка устарела.", markup)
        await safe_answer(c)
        return
    if action == "n":
        await safe_edit(c.message, "Вы передумали. Благоразумно 😉", markup)
        await safe_answer(c)
        return
    bal = balance_of(uid)
    if bal < ALLIN_MIN_BALANCE or not charge(uid, bal):
        await safe_edit(c.message, "Недостаточно денег для игры.", markup)
        await safe_answer(c)
        return
    if random.random() < ALLIN_WIN_CHANCE:
        change_balance(uid, bal * 2)
        text = f"🎉 <b>ПОБЕДА!</b> Баланс удвоен: +{fmt(bal)}\nТеперь у вас {fmt(bal * 2)} 💰"
    else:
        text = f"💀 <b>Проигрыш.</b> Вы потеряли {fmt(bal)}.{broke_hint(uid)}"
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


async def cb_duel(c: CallbackQuery, p: list):
    duel_id, action = p[0], p[1]
    d = duels.get(duel_id)
    if d is None:
        await safe_edit(c.message, "Вызов устарел.")
        await safe_answer(c)
        return
    who = c.from_user.id
    if time.time() - d["ts"] > DUEL_TTL:
        duels.pop(duel_id, None)
        await safe_edit(c.message, "⌛ Вызов на дуэль истёк.")
        await safe_answer(c)
        return
    if action == "n":
        if who not in (d["a"], d["b"]):
            await safe_answer(c, "Это не ваша дуэль", True)
            return
        duels.pop(duel_id, None)
        await safe_edit(c.message, "🚫 Дуэль отменена.")
        await safe_answer(c)
        return
    if who != d["b"]:
        await safe_answer(c, "Принять вызов может только соперник", True)
        return
    duels.pop(duel_id, None)
    bet = d["bet"]
    if not charge(d["a"], bet):
        await safe_edit(c.message, "У вызвавшего не хватает денег. Дуэль отменена.")
        await safe_answer(c)
        return
    if not charge(d["b"], bet):
        change_balance(d["a"], bet)
        await safe_edit(c.message, "У соперника не хватает денег. Дуэль отменена.")
        await safe_answer(c)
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
    await safe_answer(c)


async def cb_biz(c: CallbackQuery, p: list):
    uid, action, bid = int(p[0]), p[1], p[2]
    if not await owner_check(c, uid):
        return
    get_user(uid, c.from_user.full_name)
    now = int(time.time())
    biz = BIZ_BY_ID.get(bid)
    row = get_biz(uid, bid) if biz else None
    note, alert, view = None, False, "main"

    if action == "main":
        view = "main"
    elif action == "shop":
        view = "shop"
    elif action == "card":
        if row is None:
            note, alert = "Этот бизнес вам не принадлежит", True
        else:
            view = "card"
    elif action == "colall":
        total = collect_rows(uid)
        note = cash_receipt(uid, total, "🏢 <b>Доход бизнесов собран</b>") if total else f"Получено: +0 💰\nТекущий баланс: {fmt(balance_of(uid))} 💰\nПока нечего собирать."
    elif action == "col":
        if row is None:
            note, alert = "Этот бизнес вам не принадлежит", True
        else:
            total = collect_rows(uid, bid)
            note = cash_receipt(uid, total, "🏢 <b>Доход бизнесов собран</b>") if total else f"Получено: +0 💰\nТекущий баланс: {fmt(balance_of(uid))} 💰\nПока нечего собирать."
            view = "card"
    elif action == "buy":
        view = "shop"
        if biz is None or row is not None:
            note, alert = "Этот бизнес уже куплен", True
        elif not charge(uid, biz[2]):
            note, alert = "Не хватает денег", True
        else:
            db.execute(
                "INSERT INTO biz(user_id, biz_id, level, last_collect) VALUES(?,?,1,?)", (uid, bid, now)
            )
            db.commit()
            note, view = f"Куплено: {biz[1]} 🎉", "card"
    elif action == "up":
        if row is None:
            note, alert = "Этот бизнес вам не принадлежит", True
        else:
            view = "card"
            if row["level"] >= MAX_BIZ_LEVEL:
                note, alert = "Максимальный уровень", True
            else:
                cost = upgrade_cost(biz[2], row["level"])
                pend = pending_income(row, now)
                if not charge(uid, cost):
                    note, alert = "Не хватает денег", True
                else:
                    db.execute(
                        "UPDATE biz SET level=level+1, last_collect=? WHERE user_id=? AND biz_id=?",
                        (now, uid, bid),
                    )
                    db.commit()
                    if pend:
                        change_balance(uid, pend)
                    note = f"⬆️ Уровень {row['level'] + 1}!" + (f" Накопленное +{fmt(pend)} зачислено." if pend else "")
    elif action == "mgr":
        if row is None:
            note, alert = "Этот бизнес вам не принадлежит", True
        else:
            view = "card"
            if row["manager"]:
                note, alert = "Менеджер уже нанят", True
            elif not charge(uid, biz[2]):
                note, alert = "Не хватает денег", True
            else:
                db.execute("UPDATE biz SET manager=1 WHERE user_id=? AND biz_id=?", (uid, bid))
                db.commit()
                note = f"🧑‍💼 Менеджер нанят! Копится до {BIZ_MANAGER_HOURS} ч."
    elif action == "sell":
        view = "sell" if row else "main"
    elif action == "sellok":
        if row is None:
            note, alert = "Этот бизнес вам не принадлежит", True
        else:
            value = sell_value(row)
            pend = pending_income(row, now)
            db.execute("DELETE FROM biz WHERE user_id=? AND biz_id=?", (uid, bid))
            db.commit()
            change_balance(uid, value + pend)
            note = cash_receipt(uid, value + pend, "💸 <b>Бизнес продан</b>")
    else:
        await safe_answer(c)
        return

    u = get_user(uid, c.from_user.full_name)
    if view == "shop":
        text, markup = biz_shop_view(u)
    elif view == "card":
        text, markup = biz_card_view(u, bid)
    elif view == "sell":
        text, markup = biz_sell_view(u, bid)
    else:
        text, markup = biz_main_view(u)
    if note and "Получено:" in note and not alert:
        text = note + "\n\n" + text
        note = None
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note, alert)


CALLBACKS = {
    "nav": cb_nav,
    "work": cb_work,
    "ans": cb_answer,
    "g": cb_games,
    "sl": cb_slots,
    "rb": cb_roul_bet,
    "rl": cb_roul,
    "allin": cb_allin,
    "duel": cb_duel,
    "biz": cb_biz,
    "promo": cb_promo,
    "mine": cb_mine,
}


@dp.callback_query()
async def on_callback(c: CallbackQuery):
    if not isinstance(c.message, Message):
        await safe_answer(c)
        return
    parts = (c.data or "").split(":")
    handler = CALLBACKS.get(parts[0])
    if handler is None:
        await safe_answer(c)
        return
    try:
        await handler(c, parts[1:])
    except Exception:
        logging.exception("Ошибка в кнопке %s", c.data)
        await safe_answer(c, "Что-то пошло не так, попробуйте ещё раз", True)


# ───────────────────────── Запуск ─────────────────────────


async def start_webhook(bot: Bot) -> None:
    """Запускает HTTP-сервер Render и принимает обновления Telegram через webhook."""
    port = _env_int("PORT", 10000)
    external_url = os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL", "")
    if not external_url:
        raise SystemExit(
            "Не задан RENDER_EXTERNAL_URL. Для локального запуска задайте WEBHOOK_URL "
            "или используйте отдельный режим polling."
        )

    # Секреты генерируются при старте, если их не задали в Environment Render.
    # Telegram получает актуальный адрес/секрет через setWebhook при каждом запуске.
    webhook_path = os.getenv("WEBHOOK_PATH") or secrets.token_urlsafe(32)
    webhook_secret = os.getenv("WEBHOOK_SECRET") or secrets.token_urlsafe(32)
    webhook_url = f"{external_url.rstrip('/')}/{webhook_path}"

    async def health(_request: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def telegram_update(request: web.Request) -> web.Response:
        supplied_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not secrets.compare_digest(supplied_secret, webhook_secret):
            return web.Response(status=403, text="forbidden")

        try:
            body = await request.text()
            update = Update.model_validate_json(body, context={"bot": bot})
            await dp.feed_update(bot, update)
        except Exception:
            logging.exception("Не удалось обработать входящее обновление Telegram")
            return web.Response(status=500, text="update processing failed")
        return web.Response(text="ok")

    app = web.Application(client_max_size=2 * 1024 * 1024)
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    app.router.add_post(f"/{webhook_path}", telegram_update)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    try:
        await bot.set_webhook(
            url=webhook_url,
            secret_token=webhook_secret,
            drop_pending_updates=False,
            allowed_updates=dp.resolve_used_update_types(),
        )
        logging.info("Webhook установлен: %s", external_url.rstrip("/"))
        logging.info("HTTP-сервер запущен на порту %s", port)
        # Web Service должен оставаться запущенным и принимать HTTP-запросы.
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        await bot.session.close()


async def main() -> None:
    global BOT_USERNAME
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not TOKEN:
        raise SystemExit("Укажите токен: переменная окружения BOT_TOKEN (получить у @BotFather)")
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        BOT_USERNAME = (await bot.get_me()).username or ""
        await bot.set_my_commands(
            [
                BotCommand(command="balance", description="Профиль и баланс"),
                BotCommand(command="bonus", description="Ежедневный бонус"),
                BotCommand(command="work", description="Работа с заданиями"),
                BotCommand(command="mine", description="Шахта и рынок руды"),
                BotCommand(command="games", description="Меню игр"),
                BotCommand(command="business", description="Бизнесы"),
                BotCommand(command="collect", description="Собрать доход с бизнесов"),
                BotCommand(command="aid", description="Пособие, если вы на нуле"),
                BotCommand(command="promo", description="Активировать промокод"),
                BotCommand(command="promocodes", description="Меню промокодов"),
                BotCommand(command="casino", description="Слоты: /casino [ставка]"),
                BotCommand(command="roulette", description="Рулетка"),
                BotCommand(command="allin", description="Все или ничего"),
                BotCommand(command="duel", description="Дуэль (ответом на сообщение)"),
                BotCommand(command="pay", description="Перевод игроку"),
                BotCommand(command="top", description="Топ игроков"),
                BotCommand(command="menu", description="Кнопки быстрого доступа"),
                BotCommand(command="help", description="Список команд"),
            ]
        )
        await start_webhook(bot)
    finally:
        if not bot.session.closed:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
