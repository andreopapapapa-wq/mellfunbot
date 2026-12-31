"""Игровой Telegram-бот в стиле БФГ (версия 2).

Работа с заданиями, слоты, рулетка, «все или ничего», дуэли, бизнесы с карточками,
промокоды, пособие, ежедневный бонус с серией, переводы, топ, кнопочные меню.

Запуск:  BOT_TOKEN=... python bot.py   (или python main.py)
"""
import asyncio
import math
import html
import logging
import os
import random
import re
import secrets
import signal
import sqlite3
import tempfile
import time

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaDocument,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    Update,
)
import aiohttp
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
AI_UID = -777   # id игрока-бота «Фармила» (вне топов и Зала славы)
MIN_BET = 10
BONUS_COOLDOWN = 24 * 3600
WORK_XP = 100                # опыт за одну смену
POTION_DURATION = 15 * 60    # 15 минут
XP_POTION_COST = 50_000      # x2 опыта
MONEY_POTION_COST = 150_000  # x2 денег
XP4_POTION_COST = 1_000_000  # x4 опыта
XP4_POTION_DURATION = 25 * 60
LUCK_POTION_COST = 250_000   # удача рыбака
POTION_MAX_STACK = 12 * 3600  # больше 12 часов зелий «в запас» накопить нельзя
WORK_COOLDOWN = _env_int("WORK_COOLDOWN_SEC", 10)   # пауза между сменами, секунд
AID_THRESHOLD = 100           # пособие положено, если денег меньше
AID_AMOUNT = 300
AID_COOLDOWN = 30 * 60
ALLIN_MIN_BALANCE = 100
ALLIN_WIN_CHANCE = 0.44       # выигрыш x2 (было 0.48)
DUEL_FEE = 0.05               # комиссия с банка дуэли
DUEL_TTL = 120                # секунд на принятие вызова
MAX_BIZ_LEVEL = 5
BIZ_TAX_RATE = 0.10          # налог с дохода бизнеса
BIZ_BASE_HOURS = 8            # сколько часов копится доход без менеджера
BIZ_MANAGER_HOURS = 24        # ... и с менеджером
MAX_MONEY = 10 ** 12          # защита от переполнения для админ-команд
BET_PRESETS = [100, 500, 1_000, 5_000, 10_000, 50_000]
BIZ_INCOME_MULT = 5           # окупаемость бизнесов (было 6 — доход снижен на ~17%)
KEEPALIVE_SEC = _env_int("KEEPALIVE_SEC", 240)        # самопинг, чтобы Render не усыплял сервис (0 — выкл.)
BACKUP_INTERVAL = _env_int("BACKUP_INTERVAL_SEC", 120)  # как часто сохранять копию базы, если были изменения
# Куда отправлять резервные копии базы. По умолчанию — личный чат с админом (ADMIN_IDS).
BACKUP_CHAT_ID = (os.getenv("BACKUP_CHAT_ID") or (str(min(ADMIN_IDS)) if ADMIN_IDS else "")).strip()

# Шахта: добыча без ожидания и без расходуемой энергии.
MINE_INTERVAL = _env_int("MINE_COOLDOWN_SEC", 3)        # перезарядка кирки между копаниями, секунд (0 — без паузы)
MINE_ENERGY_MAX = 10                                     # максимум «палочек» энергии
MINE_ENERGY_REGEN_SEC = _env_int("MINE_ENERGY_REGEN_SEC", 300)  # 1 палочка восстанавливается за 5 минут
ENERGY_DRINK_COST = 500                                # энергетик: мгновенно восстанавливает всю энергию
MARKET_REFRESH = 5 * 60
ORES = [
    ("stone", "🪨 Камень", 30, 1, 0.43),
    ("coal", "⚫ Уголь", 55, 1, 0.30),
    ("copper", "🟠 Медь", 125, 2, 0.16),
    ("iron", "⚙️ Железо", 220, 3, 0.10),
    ("silver", "🥈 Серебро", 500, 5, 0.055),
    ("gold", "🥇 Золото", 1_100, 8, 0.025),
    ("ruby", "💎 Рубин", 2_700, 12, 0.012),
    ("tin", "🔩 Олово", 175, 3, 0.065),
    ("quartz", "🔮 Кварц", 380, 4, 0.04),
    ("nickel", "🧲 Никель", 790, 6, 0.025),
    ("platinum", "🪙 Платина", 1900, 10, 0.013),
    ("sapphire", "🔷 Сапфир", 4200, 14, 0.006),
    ("diamond", "💠 Алмаз", 6_500, 16, 0.004),
]
ORE_BY_ID = {o[0]: o for o in ORES}
PICKAXE_COSTS = {2: 1_500, 3: 4_000, 4: 9_000, 5: 18_000, 6: 35_000, 7: 65_000, 8: 110_000}

# (id, название, мин. уровень, (мин. оплата, макс. оплата))
JOBS = [
    ("courier", "🚴 Курьер", 1, (200, 340)),
    ("cook", "🍳 Повар", 2, (420, 720)),
    ("programmer", "💻 Программист", 4, (1_000, 1_800)),
    ("trader", "📈 Трейдер", 7, (2_400, 4_200)),
    ("engineer", "🛠 Инженер", 12, (4_500, 7_500)),
    ("doctor", "🩺 Врач", 18, (7_500, 12_000)),
    ("lawyer", "⚖️ Юрист", 25, (11_000, 18_000)),
    ("pilot", "✈️ Пилот", 35, (16_000, 26_000)),
    ("architect", "🏛 Архитектор", 45, (23_000, 37_000)),
    ("director", "🏢 Директор", 60, (33_000, 52_000)),
    ("banker", "🏦 Банкир", 75, (46_000, 72_000)),
    ("astronaut", "🚀 Астронавт", 90, (62_000, 95_000)),
    ("president", "👑 Космический магнат", 100, (130_000, 138_000)),   # на 100 ур. с множителем уровня ≈ 200 тыс.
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
    ("oil", "🛢 Нефтяная вышка", 25_000_000, 495_000),
    ("port", "🚢 Морской порт", 80_000_000, 1_390_000),
    ("space", "🛰 Космодром", 250_000_000, 3_860_000),
    ("clinic", "🏥 Частная клиника", 750_000_000, 10_100_000),
    ("university", "🎓 Университет", 780_000_000, 10_500_000),
    ("tower", "🏙 Небоскрёб", 800_000_000, 11_100_000),
    ("film", "🎬 Киностудия", 820_000_000, 11_100_000),
    ("stadium", "🏟 Стадион", 850_000_000, 11_500_000),
    ("resort", "🏝 Курортный комплекс", 880_000_000, 11_900_000),
    ("railway", "🚆 Железная дорога", 910_000_000, 12_300_000),
    ("brewery", "🍺 Пивоваренный завод", 930_000_000, 12_600_000),
    ("steel", "🏗 Металлургический комбинат", 950_000_000, 12_800_000),
    ("shipyard", "⚓ Судоверфь", 970_000_000, 13_100_000),
    ("gold", "🥇 Золотодобыча", 990_000_000, 13_400_000),
    ("corp", "🌍 Корпорация", 3_000_000_000, 37_900_000),
    ("mall", "🏬 Торговый центр", 10_000_000_000, 126_000_000),
    ("airline", "✈️ Авиакомпания", 30_000_000_000, 380_000_000),
    ("telecom", "📡 Телеком-оператор", 100_000_000_000, 1_260_000_000),
    ("pharma", "💊 Фармацевтика", 300_000_000_000, 3_800_000_000),
    ("media", "📺 Медиахолдинг", 1_000_000_000_000, 12_600_000_000),
]
BUSINESSES.extend([
    ("tree", "🎄 Ёлочный базар", 10_000, 245),
    ("pond", "🎣 Рыбный пруд", 45_000, 1100),
    ("rink", "⛸ Каток", 125_000, 3200),
    ("arcade", "🕹 Зал автоматов", 350_000, 9300),
    ("quarry", "⛏ Рудник", 950_000, 26000),
    ("resort", "🏂 Горный курорт", 2_500_000, 71000),
    ("ocean", "🐋 Океанариум", 12_000_000, 280000),
    ("park", "🎡 Парк аттракционов", 50_000_000, 930000),
])
BUSINESSES.sort(key=lambda item: item[2])
BIZ_BY_ID = {b[0]: b for b in BUSINESSES}
BIZ_ORDER = {b[0]: i for i, b in enumerate(BUSINESSES)}

ROULETTE_HOUSE = 0.07   # шанс принудительного зеро
RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}
SLOT_SYMBOLS = ["BAR", "🍇", "🍋", "7️⃣"]

BOT_USERNAME = ""

# ───────────────────────── База данных ─────────────────────────

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA busy_timeout=5000")
db.execute("PRAGMA journal_mode=WAL")

SCHEMA = """
    CREATE TABLE IF NOT EXISTS daily_tasks(
        user_id INTEGER NOT NULL, task TEXT NOT NULL, day TEXT NOT NULL,
        amount INTEGER NOT NULL, PRIMARY KEY(user_id,task)
    );
    CREATE TABLE IF NOT EXISTS quick_games(
        user_id INTEGER NOT NULL, mode TEXT NOT NULL, token TEXT NOT NULL, bet INTEGER NOT NULL,
        wins INTEGER NOT NULL DEFAULT 0, losses INTEGER NOT NULL DEFAULT 0,
        draws INTEGER NOT NULL DEFAULT 0, streak INTEGER NOT NULL DEFAULT 0,
        best INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(user_id,mode)
    );
    CREATE TABLE IF NOT EXISTS arcade(
        user_id INTEGER PRIMARY KEY, token TEXT NOT NULL, answer INTEGER NOT NULL,
        mode TEXT NOT NULL, streak INTEGER NOT NULL DEFAULT 0, best INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL,
        balance INTEGER NOT NULL DEFAULT 0,
        xp INTEGER NOT NULL DEFAULT 0,
        last_bonus INTEGER NOT NULL DEFAULT 0,
        last_work INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL,
        streak INTEGER NOT NULL DEFAULT 0,
        last_aid INTEGER NOT NULL DEFAULT 0,
        class_id TEXT NOT NULL DEFAULT 'nobody',
        class_chosen INTEGER NOT NULL DEFAULT 0,
        weapon INTEGER NOT NULL DEFAULT 0,
        last_rob INTEGER NOT NULL DEFAULT 0,
        rob_shield INTEGER NOT NULL DEFAULT 0,
        games INTEGER NOT NULL DEFAULT 0,
        xp_potion_until INTEGER NOT NULL DEFAULT 0,
        money_potion_until INTEGER NOT NULL DEFAULT 0,
        xp_potion_notified_until INTEGER NOT NULL DEFAULT 0,
        money_potion_notified_until INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS biz(
        user_id INTEGER NOT NULL,
        biz_id TEXT NOT NULL,
        level INTEGER NOT NULL DEFAULT 1,
        last_collect INTEGER NOT NULL,
        manager INTEGER NOT NULL DEFAULT 0,
        tax_debt INTEGER NOT NULL DEFAULT 0,
        frozen_income INTEGER NOT NULL DEFAULT 0,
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
        last_mine INTEGER NOT NULL DEFAULT 0,
        energy INTEGER NOT NULL DEFAULT 10,
        energy_ts INTEGER NOT NULL DEFAULT 0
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
    CREATE TABLE IF NOT EXISTS gpu_farms(
        user_id INTEGER PRIMARY KEY,
        gpus INTEGER NOT NULL DEFAULT 0,
        btc REAL NOT NULL DEFAULT 0,
        last_mine INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS btc_market(
        id INTEGER PRIMARY KEY CHECK(id=1),
        price INTEGER NOT NULL,
        prev INTEGER NOT NULL DEFAULT 0,
        updated INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS bank_deposits(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        amount INTEGER NOT NULL,
        rate REAL NOT NULL,
        created INTEGER NOT NULL,
        matures INTEGER NOT NULL,
        claimed INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS player_ratings(
        user_id INTEGER NOT NULL,
        rating INTEGER NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, rating)
    );
    CREATE TABLE IF NOT EXISTS luxury_assets(
        user_id INTEGER NOT NULL,
        item_id TEXT NOT NULL,
        bought_at INTEGER NOT NULL,
        PRIMARY KEY(user_id, item_id)
    );
    CREATE TABLE IF NOT EXISTS clans(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        founder_id INTEGER NOT NULL,
        treasury INTEGER NOT NULL DEFAULT 0,
        created INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS clan_members(
        clan_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL UNIQUE,
        role TEXT NOT NULL DEFAULT 'member',
        joined INTEGER NOT NULL,
        PRIMARY KEY(clan_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS clan_business(
        clan_id INTEGER PRIMARY KEY,
        level INTEGER NOT NULL DEFAULT 0,
        last_collect INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS clan_biz_donors(
        clan_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(clan_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS clan_invites(
        clan_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        inviter_id INTEGER NOT NULL,
        created INTEGER NOT NULL,
        PRIMARY KEY(clan_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS clan_treasury_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        clan_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        delta INTEGER NOT NULL,
        reason TEXT NOT NULL,
        created INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS clan_wars(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        clan_a INTEGER NOT NULL,
        clan_b INTEGER NOT NULL,
        challenged_by INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created INTEGER NOT NULL,
        started INTEGER NOT NULL DEFAULT 0,
        ends INTEGER NOT NULL DEFAULT 0,
        score_a INTEGER NOT NULL DEFAULT 0,
        score_b INTEGER NOT NULL DEFAULT 0,
        winner_id INTEGER
    );
    CREATE TABLE IF NOT EXISTS hall_records(
        key TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        value REAL NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        ts INTEGER NOT NULL
    );
    CREATE TABLE IF NOT EXISTS fish_baits(
        user_id INTEGER NOT NULL,
        bait_id INTEGER NOT NULL,
        qty INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, bait_id)
    );
    CREATE TABLE IF NOT EXISTS fish_catches(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        species TEXT NOT NULL,
        weight REAL NOT NULL,
        length REAL NOT NULL,
        value INTEGER NOT NULL,
        ts INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_fish_catches_user ON fish_catches(user_id);
    CREATE TABLE IF NOT EXISTS fish_dex(
        user_id INTEGER NOT NULL,
        species TEXT NOT NULL,
        best_kg REAL NOT NULL DEFAULT 0,
        best_cm REAL NOT NULL DEFAULT 0,
        caught INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, species)
    );
    CREATE TABLE IF NOT EXISTS lottery_rounds(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started INTEGER NOT NULL,
        ends INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        winner_id INTEGER,
        prize INTEGER NOT NULL DEFAULT 0,
        tickets INTEGER NOT NULL DEFAULT 0,
        notified INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS lottery_tickets(
        round_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        bought INTEGER NOT NULL,
        PRIMARY KEY(round_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS clan_war_contributions(
        war_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        clan_id INTEGER NOT NULL,
        points INTEGER NOT NULL DEFAULT 0,
        work_count INTEGER NOT NULL DEFAULT 0,
        mine_count INTEGER NOT NULL DEFAULT 0,
        robbery_count INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(war_id, user_id)
    );
    CREATE TABLE IF NOT EXISTS bar_stats(
        user_id INTEGER NOT NULL,
        drink TEXT NOT NULL,
        qty INTEGER NOT NULL DEFAULT 0,
        spent INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(user_id, drink)
    );
    CREATE TABLE IF NOT EXISTS bar_dialogue(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('user','assistant')),
        content TEXT NOT NULL,
        created INTEGER NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_bar_dialogue_user_id ON bar_dialogue(user_id, id);
    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS econ_flow(
        day TEXT NOT NULL,
        key TEXT NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(day, key)
    );
    CREATE TABLE IF NOT EXISTS money_ledger(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        delta INTEGER NOT NULL,
        balance_after INTEGER NOT NULL,
        created INTEGER NOT NULL
    );
"""

DEFAULT_PROMOS = ("АНДРЕЙ", "ДМИТРИЙ", "МАРИАН", "БАЛАНЬЕЗЕ", "КАБАН")  # по 1 000, один раз на аккаунт
# Одноразовые: каждый код может активировать только ОДИН игрок (максимум 1 активация на весь бот).
ONE_TIME_PROMOS = {"ДИМАС": 100_000, "МАРИК": 100_000, "АНДРЮХА": 110_000}


def _ensure_column(table: str, column: str, ddl: str) -> None:
    """Миграция для баз, созданных старой версией бота."""
    cols = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db() -> None:
    """Создаёт таблицы, делает миграции, добавляет стартовые данные. Безопасно вызывать повторно."""
    db.executescript(SCHEMA)
    db.execute("DELETE FROM hall_records WHERE user_id=?", (AI_UID,))   # старые рекорды фармилы убираем
    db.execute("DELETE FROM hall_records WHERE key IN ('fish_heavy','fish_long','fish_value','shark_heavy')")   # рыбалка в Зале славы больше не учитывается
    _ensure_column("users", "streak", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "last_aid", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "class_id", "TEXT NOT NULL DEFAULT 'nobody'")
    _ensure_column("users", "class_chosen", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "weapon", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "last_rob", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "rob_shield", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "games", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "xp4_potion_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "xp4_potion_notified_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "fish_luck_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "rod", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column("users", "bait", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column("users", "last_cast", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "fish_started", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "xp_potion_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "money_potion_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "xp_potion_notified_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "money_potion_notified_until", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "last_random_event", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("users", "rp_off", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("biz", "manager", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("biz", "tax_debt", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("biz", "frozen_income", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("btc_market", "prev", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("mining", "energy", "INTEGER NOT NULL DEFAULT 10")
    _ensure_column("mining", "energy_ts", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("mining", "auto_drink", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clan_wars", "loot", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clans", "level", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column("clans", "wins", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clans", "losses", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clan_wars", "notified", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clan_wars", "stake_a", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clan_wars", "stake_b", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column("clans", "bonus_on", "INTEGER NOT NULL DEFAULT 1")
    _ensure_column("clans", "bonus_paid", "INTEGER NOT NULL DEFAULT 0")
    now = int(time.time())
    for code in DEFAULT_PROMOS:
        db.execute(
            "INSERT OR IGNORE INTO promos(code, reward, max_uses, uses, expires, created) VALUES(?,1000,0,0,0,?)",
            (code, now),
        )
    for code, reward in ONE_TIME_PROMOS.items():
        db.execute(
            "INSERT OR IGNORE INTO promos(code, reward, max_uses, uses, expires, created) VALUES(?,?,1,0,0,?)",
            (code, reward, now),
        )
        # Обновляем награды уже существующих кодов, не сбрасывая счётчик использований.
        db.execute("UPDATE promos SET reward=?, max_uses=1 WHERE code=?", (reward, code))
    for ore in ORES:
        db.execute("INSERT OR IGNORE INTO ore_market(ore_id, price, updated) VALUES(?,?,?)", (ore[0], ore[2], now))
    db.execute("INSERT OR IGNORE INTO btc_market(id, price, prev, updated) VALUES(1, 65000, 65000, ?)", (now,))
    # Старая схема налогов (долг + замороженная прибыль) заменена автоматическим удержанием 10% при сборе:
    # замороженную прибыль зачисляем игрокам, налоговые долги прощаем.
    for r in db.execute("SELECT user_id, SUM(frozen_income) AS s FROM biz WHERE frozen_income>0 GROUP BY user_id").fetchall():
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (r["s"], r["user_id"]))
    db.execute("UPDATE biz SET frozen_income=0, tax_debt=0 WHERE frozen_income!=0 OR tax_debt!=0")
    # Журнал движения денег: триггеры не меняют баланс, только фиксируют факт изменения.
    db.executescript("""
        CREATE TRIGGER IF NOT EXISTS money_ledger_insert
        AFTER INSERT ON users
        WHEN NEW.balance != 0
        BEGIN
            INSERT INTO money_ledger(user_id,delta,balance_after,created)
            VALUES(NEW.id,NEW.balance,NEW.balance,CAST(strftime('%s','now') AS INTEGER));
        END;
        CREATE TRIGGER IF NOT EXISTS money_ledger_update
        AFTER UPDATE OF balance ON users
        WHEN NEW.balance != OLD.balance
        BEGIN
            INSERT INTO money_ledger(user_id,delta,balance_after,created)
            VALUES(NEW.id,NEW.balance-OLD.balance,NEW.balance,CAST(strftime('%s','now') AS INTEGER));
        END;
    """)
    db.commit()


init_db()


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


def cash_receipt(uid: int, received: int, title: str = "💰 Начисление", tag: str = "") -> str:
    """Единый формат любого получения денег: сумма и актуальный баланс."""
    return (
        f"{title}\n"
        f"Получено: <b>+{fmt(max(0, received))}</b> 💰{tag}\n"
        f"Текущий баланс: <b>{fmt(balance_of(uid))}</b> 💰"
    )


def bump_games(uid: int) -> None:
    """+1 к счётчику «всего сыграно игр»."""
    db.execute("UPDATE users SET games=games+1 WHERE id=?", (uid,))
    db.commit()


def fmt_short(n: int) -> str:
    """5 800 000 000 000 → «5.8 трлн», 2 800 → «2.8 тыс»."""
    n = int(n)
    for div, name in ((10**12, "трлн"), (10**9, "млрд"), (10**6, "млн"), (10**3, "тыс")):
        if abs(n) >= div:
            return f"{n / div:.1f}".rstrip("0").rstrip(".") + f" {name}"
    return str(n)


def fmt_money(n: int) -> str:
    """Деньги: до миллиона — полностью, дальше — сокращённо."""
    return fmt(n) if abs(int(n)) < 1_000_000 else fmt_short(n)


def fmt_date(ts: int) -> str:
    from datetime import datetime, timedelta, timezone
    if not ts:
        return "—"
    tz = timezone(timedelta(hours=_env_int("TZ_OFFSET_HOURS", 3)))
    return datetime.fromtimestamp(ts, tz).strftime("%d.%m.%Y в %H:%M:%S")


def charge(uid: int, amount: int, sink: str = None) -> bool:
    """Атомарно списать amount. False, если не хватает денег. sink — для учёта «стоков» в админ-статистике."""
    if not 0 < amount < 2**63:
        return False
    cur = db.execute(
        "UPDATE users SET balance=balance-? WHERE id=? AND balance>=?", (amount, uid, amount)
    )
    db.commit()
    if cur.rowcount == 1 and sink:
        econ_add("sink_" + sink, amount)
    return cur.rowcount == 1


# ───────────────────────── Налоги (задаёт админ) и учёт потоков денег ─────────────────────────
# Виды налогов: ключ → (название, процент по умолчанию)
TAX_KINDS = {
    "work": ("💼 Зарплата", 0),
    "ore": ("⛏ Продажа руды", 0),
    "biz": ("🏢 Доход бизнесов", int(BIZ_TAX_RATE * 100)),
    "bank": ("🏦 Прибыль по вкладам", 0),
    "transfer": ("💸 Переводы игрокам", 0),
    "luxury": ("💎 Роскошь (покупки)", 0),
    "fish": ("🎣 Продажа рыбы", 0),
}
TAX_MAX = 100  # потолок налога, %


def tax_pct(kind: str) -> int:
    row = db.execute("SELECT value FROM settings WHERE key=?", ("tax_" + kind,)).fetchone()
    if row is not None:
        try:
            return max(0, min(TAX_MAX, int(row["value"])))
        except ValueError:
            pass
    return TAX_KINDS[kind][1]


def tax_rate(kind: str) -> float:
    return tax_pct(kind) / 100


def set_tax(kind: str, pct: int) -> int:
    pct = max(0, min(TAX_MAX, int(pct)))
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("tax_" + kind, str(pct)))
    db.commit()
    return pct


def econ_add(key: str, amount: int) -> None:
    """Суточный учёт потоков: ключи без префикса — источники денег, sink_/tax_ — стоки."""
    amount = int(amount)
    if amount <= 0:
        return
    day = time.strftime("%Y-%m-%d", time.gmtime())
    db.execute(
        "INSERT INTO econ_flow(day,key,amount) VALUES(?,?,?) ON CONFLICT(day,key) DO UPDATE SET amount=amount+excluded.amount",
        (day, key, amount),
    )
    db.commit()


def lottery_pot() -> int:
    row = db.execute("SELECT value FROM settings WHERE key='lottery_pot'").fetchone()
    try:
        return max(0, int(row["value"])) if row else 0
    except ValueError:
        return 0


def lottery_pot_add(amount: int) -> None:
    """Налоги и деньги за билеты копятся в призовом фонде лотереи."""
    if amount <= 0:
        return
    db.execute(
        "INSERT INTO settings(key,value) VALUES('lottery_pot',?) ON CONFLICT(key) DO UPDATE SET value=CAST(CAST(value AS INTEGER)+? AS TEXT)",
        (str(int(amount)), int(amount)),
    )
    db.commit()


def lottery_pot_take(amount: int) -> int:
    """Админ убирает деньги из призового фонда. → сколько реально убрано."""
    amount = max(0, min(int(amount), lottery_pot()))
    if amount > 0:
        db.execute("UPDATE settings SET value=CAST(MAX(0, CAST(value AS INTEGER)-?) AS TEXT) WHERE key='lottery_pot'", (amount,))
        db.commit()
    return amount


def take_tax(kind: str, amount: int) -> int:
    """Считает налог с суммы и записывает его в учёт. Деньги изымаются из оборота (идут «в бюджет»)."""
    tax = amount * tax_pct(kind) // 100
    if tax > 0:
        econ_add("tax_" + kind, tax)
        lottery_pot_add(tax)
    return max(0, tax)


def tax_note(kind: str, tax: int) -> str:
    return f"\n🧾 Налог {tax_pct(kind)}%: −{fmt(tax)}" if tax > 0 else ""


POTION_COLS = {"xp": "xp_potion_until", "money": "money_potion_until", "xp4": "xp4_potion_until", "luck": "fish_luck_until"}


def potion_active(uid: int, kind: str, now: int = None) -> bool:
    now = int(time.time()) if now is None else now
    if kind == "xp":   # «опыт» активен, если действует x2 или x4
        return potion_active(uid, "xp4", now) or _potion_col_active(uid, "xp_potion_until", now)
    return _potion_col_active(uid, POTION_COLS[kind], now)


def _potion_col_active(uid: int, column: str, now: int) -> bool:
    row = db.execute(f"SELECT {column} AS until_ts FROM users WHERE id=?", (uid,)).fetchone()
    return bool(row and row["until_ts"] > now)


def potion_multiplier(uid: int, kind: str, now: int = None) -> int:
    """Опыт: x4 или x2 — берётся лучшее, множители не складываются (x4 + x2 ≠ x8). Деньги: x2."""
    now = int(time.time()) if now is None else now
    if kind == "xp":
        if _potion_col_active(uid, "xp4_potion_until", now):
            return 4
        return 2 if _potion_col_active(uid, "xp_potion_until", now) else 1
    return 2 if _potion_col_active(uid, "money_potion_until", now) else 1


def pot_tag(uid: int, kind: str, now: int = None) -> str:
    """« (x2)» — когда зелье реально удвоило эту выплату; пусто, если ничего не действует."""
    k = potion_multiplier(uid, kind, now)
    return f" (x{k})" if k > 1 else ""


def potion_status(uid: int, now: int = None) -> str:
    now = int(time.time()) if now is None else now
    row = db.execute("SELECT xp_potion_until, money_potion_until, xp4_potion_until, fish_luck_until FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        return ""
    parts = []
    for label, col in (("🔥 x4 опыта", "xp4_potion_until"), ("⭐ x2 опыта", "xp_potion_until"),
                       ("💰 x2 денег", "money_potion_until"), ("🍀 Удача рыбака", "fish_luck_until")):
        left = row[col] - now
        if left > 0:
            note = " (пока действует x4, x2 не суммируется)" if col == "xp_potion_until" and row["xp4_potion_until"] > now else ""
            parts.append(f"{label}: {fmt_time(left)}{note}")
    return "\n".join(parts) if parts else "Нет активных зелий"


POTION_INFO = {  # вид → (значок, что даёт)
    "xp4": ("🔥", "x4 к опыту (работа, шахта)"),
    "xp": ("⭐", "x2 к опыту (с x4 не суммируется)"),
    "money": ("💰", "x2 ко всем заработанным деньгам"),
    "luck": ("🍀", "редкая рыба и акулы ловятся чаще"),
}
POTION_ORDER = ("xp4", "xp", "money", "luck")
POTION_NAMES = {"xp4": "Зелье x4 опыта", "xp": "Зелье x2 опыта", "money": "Зелье x2 денег", "luck": "Зелье удачи рыбака"}

POTIONS = {  # вид → (название, цена, длительность, колонка)
    "xp": ("x2 опыта", XP_POTION_COST, POTION_DURATION, "xp_potion_until"),
    "money": ("x2 денег", MONEY_POTION_COST, POTION_DURATION, "money_potion_until"),
    "xp4": ("x4 опыта", XP4_POTION_COST, XP4_POTION_DURATION, "xp4_potion_until"),
    "luck": ("удачи рыбака", LUCK_POTION_COST, POTION_DURATION, "fish_luck_until"),
}


def buy_potion(uid: int, kind: str):
    """Повторная покупка ПРОДЛЕВАЕТ зелье: время суммируется (до POTION_MAX_STACK в запасе)."""
    now = int(time.time())
    if kind not in POTIONS:
        return False, "Такого зелья нет"
    label, cost, duration, column = POTIONS[kind]
    row = db.execute(f"SELECT {column} AS until_ts, xp4_potion_until AS x4 FROM users WHERE id=?", (uid,)).fetchone()
    cur = max(row["until_ts"], now) if row else now
    if kind == "xp" and row and row["x4"] > now:
        return False, f"Действует зелье x4 опыта ещё {fmt_time(row['x4'] - now)}: x2 с ним не суммируется. Купите x2 после окончания."
    if cur - now + duration > POTION_MAX_STACK:
        return False, f"Столько зелий не нужно: в запасе можно держать максимум {POTION_MAX_STACK // 3600} ч (сейчас {fmt_time(cur - now)})."
    if not charge(uid, cost, "shop"):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    db.execute(f"UPDATE users SET {column}=? WHERE id=?", (cur + duration, uid))
    db.commit()
    extra = ""
    if kind == "xp4" and _potion_col_active(uid, "xp_potion_until", now):
        extra = "\nℹ️ Зелье x2 опыта пока не действует (множители не суммируются), его время идёт."
    return True, (f"🧪 Зелье {label}: +{duration // 60} мин. Осталось: {fmt_time(cur + duration - now)}\n"
                  f"Потрачено: −{fmt(cost)} 💰{extra}")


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


MAX_LEVEL = 100
LEVEL_XP_K, LEVEL_XP_P = 150, 1.8      # опыт игрока: до 2 ур. — 150, до 10 ур. — ≈7 800, до 100 ур. — ≈585 000
MINE_XP_K, MINE_XP_P = 100, 1.6        # опыт шахтёра: до 16 ур. (алмаз) — ≈7 600


def _level(xp: int, k: float, p: float) -> int:
    xp = max(0, int(xp))
    lvl = int((xp / k) ** (1 / p)) + 1
    while int(k * lvl ** p) <= xp:
        lvl += 1
    while lvl > 1 and int(k * (lvl - 1) ** p) > xp:
        lvl -= 1
    return min(lvl, MAX_LEVEL)


def _progress(xp: int, k: float, p: float):
    """→ (уровень, опыта в этом уровне, сколько нужно до следующего; 0 — максимум)."""
    lvl = _level(xp, k, p)
    if lvl >= MAX_LEVEL:
        return lvl, 0, 0
    base = int(k * (lvl - 1) ** p)
    return lvl, xp - base, int(k * lvl ** p) - base


def level_of(xp: int) -> int:
    return _level(xp, LEVEL_XP_K, LEVEL_XP_P)


def level_progress(xp: int):
    return _progress(xp, LEVEL_XP_K, LEVEL_XP_P)


def bar(frac: float, width: int = 10) -> str:
    frac = min(max(frac, 0.0), 1.0)
    full = int(round(frac * width))
    return "▓" * full + "░" * (width - full)


def mention(uid: int, name: str) -> str:
    return f'<a href="tg://user?id={uid}">{html.escape(name)}</a>'


def chunk(items: list, n: int) -> list:
    return [items[i:i + n] for i in range(0, len(items), n)]


def parse_amount(text: str, balance: int):
    """Каждая к/k сдвигает запятую на три знака. Не округляем дробные монеты."""
    s = text.lower().replace(",", ".").replace(" ", "").replace("к", "k")
    if s in ("все", "всё", "all"):
        return balance if 0 <= balance < 2**63 else None
    match = re.fullmatch(r"([0-9]{1,24})(?:\.([0-9]{1,18}))?(k{0,6})", s)
    if not match:
        return None
    whole, fraction, suffix = match.groups("")
    value, rest = divmod(int(whole + fraction) * 1000**len(suffix), 10**len(fraction))
    return value if not rest and value < 2**63 else None


def kbd(rows: list) -> InlineKeyboardMarkup:
    """rows: список рядов, ряд — список пар (текст, callback_data)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
        ]
    )


SECTIONS = [
    ("profile", "👤 Профиль"),
    ("work", "💼 Работа"),
    ("mine", "⛏ Шахта"),
    ("factory", "🏭 Фабрика"),
    ("biz", "🏢 Бизнес"),
    ("games", "🎰 Игры"),
    ("cases", "📦 Кейсы"),
    ("shop", "🛒 Магазин"),
    ("bank", "🏦 Банк"),
    ("clans", "🏰 Кланы"),
    ("crypto", "₿ Майнинг"),
    ("weapons", "🔫 Оружие"),
    ("top", "🏆 Топ"),
    ("bonus", "🎁 Бонус"),
    ("promo", "🎟 Промокоды"),
    ("classes", "🎭 Классы"),
    ("about", "ℹ️ О проекте"),
]


def daily_label():
    return "🎄 Ёлка желаний" if winter() else "📋 Задания"


def menu_grid(uid: int) -> list:
    return [
        [(daily_label(), f"nav:{uid}:daily"), ("🎁 Бонус", f"nav:{uid}:bonus")],
        [("💰 Заработок", f"nav:{uid}:earn"), ("🏢 Бизнес", f"nav:{uid}:biz")],
        [("🎣 Рыбалка", f"nav:{uid}:fish"), ("⛏ Шахта", f"nav:{uid}:mine")],
        [("🛍 Магазин", f"nav:{uid}:store"), ("📦 Кейсы", f"nav:{uid}:cases")],
        [("🎮 Игры", f"nav:{uid}:games"), ("🕹 Аркада", f"nav:{uid}:arcade")],
        [("🏦 Банк", f"nav:{uid}:bank"), ("🏰 Кланы", f"nav:{uid}:clans"), ("🏆 Топ", f"nav:{uid}:top")],
        [("🎟 Промокоды", f"nav:{uid}:promo"), ("🎭 Классы", f"nav:{uid}:classes")],
        [("ℹ️ О проекте", f"nav:{uid}:about"), ("❓ Помощь", f"help:{uid}:start")],
    ]


def earn_view(u: sqlite3.Row):
    uid = u["id"]
    return "💰 <b>ЗАРАБОТОК</b>\n\nВыберите способ заработка:", kbd([
        [("💼 Работа", f"nav:{uid}:work"), ("⛏ Шахта", f"nav:{uid}:mine")],
        [("🏭 Фабрика", f"nav:{uid}:factory"), ("₿ Майнинг", f"nav:{uid}:crypto")],
        [("🎣 Рыбалка", f"nav:{uid}:fish")],
        [("⬅️ Назад", f"nav:{uid}:profile")],
    ])


def store_view(u: sqlite3.Row):
    uid = u["id"]
    return "🛍 <b>МАГАЗИН</b>\n\nВыберите раздел:", kbd([
        [("🛒 Магазин", f"nav:{uid}:shop"), ("🔫 Оружие", f"nav:{uid}:weapons")],
        [("💎 Роскошь", f"lux:{uid}:menu"), ("📦 Кейсы", f"nav:{uid}:cases")],
        [("🎟 Лотерея", f"lt:{uid}:menu"), ("🍸 Бар", f"nav:{uid}:bar")],
        [("🧪 Зелья", f"nav:{uid}:potions")],
        [("⬅️ Назад", f"nav:{uid}:profile")],
    ])


def nav_rows(uid: int) -> list:
    """Подэкраны: одна кнопка возврата в главное меню вместо двух рядов дублирующих кнопок."""
    return [[("🏠 Меню", f"nav:{uid}:profile")]]


async def safe_edit(msg: Message, text: str, markup=None) -> None:
    try:
        await msg.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc).lower():
            logging.warning("Не удалось обновить меню: %s", exc)
            await msg.answer(text, reply_markup=markup)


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



COMMANDS = {}


def command(*names):
    def deco(fn):
        for n in names:
            COMMANDS[n] = fn
        return fn

    return deco


# ───────────────────────── Кланы и клубные войны ─────────────────────────
CLAN_CREATE_COST = 1_000_000
CLAN_WAR_SECONDS = 24 * 3600
CLAN_POINTS = {"work": 100, "mine": 50, "robbery": 150}
CLAN_MAX_LEVEL = 5
CLAN_UPGRADE_COST = {2: 500_000, 3: 1_500_000, 4: 4_000_000, 5: 10_000_000}   # платится из казны
CLAN_MEMBER_LIMIT = {1: 10, 2: 15, 3: 25, 4: 40, 5: 60}
CLAN_WORK_BONUS = {1: 0.0, 2: 0.02, 3: 0.04, 4: 0.07, 5: 0.10}                # бонус к оплате за смену
CLAN_WAR_STAKE = 200_000           # ставка каждого клана из казны; победитель забирает банк (деньги не печатаются)
CLAN_WAR_FEE = 0.10                # комиссия с банка ставок — сгорает
CLAN_WITHDRAW_FEE = 0.05           # комиссия при выводе из казны — сгорает
CLAN_INVITE_TTL = 24 * 3600
CLAN_PENDING_TTL = 24 * 3600       # вызов без ответа сгорает через сутки


CLAN_BIZ_MAX = 10
CLAN_BIZ_BASE = 500_000        # цена 1 уровня; дальше ×2.2
CLAN_BIZ_PAYBACK_H = 120       # окупаемость вложений, часов
CLAN_BIZ_STORE_H = 72          # сколько часов дохода копится, если за кланом не следят


def clan_biz_cost(level: int) -> int:
    """Цена перехода на уровень level (1..CLAN_BIZ_MAX)."""
    return int(CLAN_BIZ_BASE * 2.2 ** (level - 1))


def clan_biz_income(level: int) -> int:
    """Доход в час: все вложения уровня / срок окупаемости."""
    return sum(clan_biz_cost(i) for i in range(1, level + 1)) // CLAN_BIZ_PAYBACK_H


def clan_biz_tick(clan_id: int) -> int:
    """Начисляет накопленный доход предприятия сразу в казну. → начислено."""
    row = db.execute("SELECT * FROM clan_business WHERE clan_id=?", (clan_id,)).fetchone()
    if not row or row["level"] <= 0:
        return 0
    now = int(time.time())
    hours = min((now - row["last_collect"]) / 3600, CLAN_BIZ_STORE_H)
    amount = int(hours * clan_biz_income(row["level"]))
    if amount <= 0:
        return 0
    cur = db.execute("UPDATE clan_business SET last_collect=? WHERE clan_id=? AND last_collect=?", (now, clan_id, row["last_collect"]))
    if cur.rowcount != 1:
        return 0
    db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (amount, clan_id))
    db.commit()
    econ_add("clan_biz", amount)
    return amount


def clan_of(uid: int):
    row = db.execute(
        "SELECT c.*, cm.role FROM clan_members cm JOIN clans c ON c.id=cm.clan_id WHERE cm.user_id=?",
        (uid,),
    ).fetchone()
    if row is not None and clan_biz_tick(row["id"]):
        row = db.execute(
            "SELECT c.*, cm.role FROM clan_members cm JOIN clans c ON c.id=cm.clan_id WHERE cm.user_id=?",
            (uid,),
        ).fetchone()
    return row


def clan_biz_upgrade(uid: int):
    clan = clan_of(uid)
    if not clan:
        return False, "Вы не состоите в клане."
    row = db.execute("SELECT level FROM clan_business WHERE clan_id=?", (clan["id"],)).fetchone()
    level = row["level"] if row else 0
    if level >= CLAN_BIZ_MAX:
        return False, "Предприятие уже на максимальном уровне."
    cost = clan_biz_cost(level + 1)
    if not charge(uid, cost, "clan_biz"):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    now = int(time.time())
    if row is None:
        db.execute("INSERT INTO clan_business(clan_id,level,last_collect) VALUES(?,1,?)", (clan["id"], now))
    else:
        db.execute("UPDATE clan_business SET level=level+1 WHERE clan_id=?", (clan["id"],))
    db.execute("INSERT INTO clan_biz_donors(clan_id,user_id,amount) VALUES(?,?,?) ON CONFLICT(clan_id,user_id) DO UPDATE SET amount=amount+excluded.amount",
               (clan["id"], uid, cost))
    db.commit()
    return True, f"🏛 Предприятие клана теперь на {level + 1} уровне! Доход: +{fmt(clan_biz_income(level + 1))}/ч в казну."


def clan_biz_view(uid: int, notice: str = ""):
    clan = clan_of(uid)
    if not clan:
        return clan_view(uid)
    row = db.execute("SELECT level FROM clan_business WHERE clan_id=?", (clan["id"],)).fetchone()
    level = row["level"] if row else 0
    lines = ["🏛 <b>ПРЕДПРИЯТИЕ КЛАНА</b>"]
    if notice:
        lines += ["", notice]
    lines += ["", f"Уровень: <b>{level}/{CLAN_BIZ_MAX}</b>",
              f"📈 Доход: <b>{fmt(clan_biz_income(level)) if level else 0}</b>/ч — сразу в казну клана",
              f"🏦 Казна: <b>{fmt(clan['treasury'])}</b> 💰"]
    keys = []
    if level < CLAN_BIZ_MAX:
        cost = clan_biz_cost(level + 1)
        lines.append(f"⬆️ Следующий уровень: <b>{fmt(cost)}</b> → +{fmt(clan_biz_income(level + 1))}/ч")
        keys.append([(f"⬆️ Улучшить за {fmt_short(cost)} (из ваших денег)", f"cl:{uid}:bzup")])
    lines += ["", "Улучшать может любой участник за свои деньги, а доход получает вся казна клана. "
                  f"Накопление идёт до {CLAN_BIZ_STORE_H} ч."]
    donors = db.execute("SELECT u.name, d.amount FROM clan_biz_donors d JOIN users u ON u.id=d.user_id WHERE d.clan_id=? ORDER BY d.amount DESC LIMIT 5",
                        (clan["id"],)).fetchall()
    if donors:
        lines += ["", "<b>Вложили больше всех:</b>"] + [f"{i}. {html.escape(d['name'])} — {fmt_short(d['amount'])}" for i, d in enumerate(donors, 1)]
    keys.append([("⬅️ Клан", f"cl:{uid}:menu"), ("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(keys)


def clan_log(clan_id: int, uid: int, delta: int, reason: str) -> None:
    db.execute(
        "INSERT INTO clan_treasury_log(clan_id,user_id,delta,reason,created) VALUES(?,?,?,?,?)",
        (clan_id, uid, delta, reason, int(time.time())),
    )


def clan_bonus(uid: int) -> float:
    c = clan_of(uid)
    if not c or not c["bonus_on"]:
        return 0.0
    return CLAN_WORK_BONUS.get(c["level"], 0.0)


def clan_pay_bonus(uid: int, pay: int) -> int:
    """Доплата к зарплате ПЕРЕВОДОМ из казны клана (деньги не печатаются). Нет денег в казне — нет доплаты."""
    rate = clan_bonus(uid)
    if rate <= 0:
        return 0
    clan = clan_of(uid)
    want = int(pay * rate)
    if want <= 0:
        return 0
    cur = db.execute("UPDATE clans SET treasury=treasury-?, bonus_paid=bonus_paid+? WHERE id=? AND treasury>=?",
                     (want, want, clan["id"], want))
    if cur.rowcount != 1:
        db.rollback()
        return 0
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (want, uid))
    db.commit()
    return want


def clan_toggle_bonus(uid: int):
    clan = clan_of(uid)
    if not clan or clan["role"] != "founder":
        return False, "Переключать доплату может только основатель."
    new = 0 if clan["bonus_on"] else 1
    db.execute("UPDATE clans SET bonus_on=? WHERE id=?", (new, clan["id"]))
    db.commit()
    return True, "💼 Доплата участникам из казны " + ("включена." if new else "выключена — казна копится.")


def finish_expired_wars(now: int = None):
    """Закрывает истёкшие войны. Победитель получает банк ставок минус комиссия; ничья — возврат ставок."""
    now = int(time.time()) if now is None else now
    stale = db.execute("SELECT * FROM clan_wars WHERE status='pending' AND created<=?", (now - CLAN_PENDING_TTL,)).fetchall()
    for w in stale:
        if w["stake_a"]:
            db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (w["stake_a"], w["clan_a"]))
            clan_log(w["clan_a"], 0, w["stake_a"], "war_refund")
        db.execute("DELETE FROM clan_wars WHERE id=?", (w["id"],))
    rows = db.execute("SELECT * FROM clan_wars WHERE status='active' AND ends<=?", (now,)).fetchall()
    for w in rows:
        cur = db.execute("UPDATE clan_wars SET status='finished' WHERE id=? AND status='active'", (w["id"],))
        if cur.rowcount != 1:
            continue
        if w["score_a"] == w["score_b"]:
            winner = None
            for cid, st in ((w["clan_a"], w["stake_a"]), (w["clan_b"], w["stake_b"])):
                if st:
                    db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (st, cid))
                    clan_log(cid, 0, st, "war_refund")
        else:
            winner = w["clan_a"] if w["score_a"] > w["score_b"] else w["clan_b"]
            loser = w["clan_b"] if winner == w["clan_a"] else w["clan_a"]
            prize = war_prize_of(w)
            db.execute("UPDATE clans SET treasury=treasury+?, wins=wins+1 WHERE id=?", (prize, winner))
            db.execute("UPDATE clans SET losses=losses+1 WHERE id=?", (loser,))
            clan_log(winner, 0, prize, "war_win")
            lt = db.execute("SELECT treasury FROM clans WHERE id=?", (loser,)).fetchone()
            loot = lt["treasury"] if lt else 0
            if loot > 0:
                db.execute("UPDATE clans SET treasury=0 WHERE id=?", (loser,))
                db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (loot, winner))
                db.execute("UPDATE clan_wars SET loot=? WHERE id=?", (loot, w["id"]))
                clan_log(winner, 0, loot, "war_loot")
                _wn = db.execute("SELECT name FROM clans WHERE id=?", (winner,)).fetchone()
                record_try("war_loot", 0, loot, name=_wn["name"] if _wn else "?")
                clan_log(loser, 0, -loot, "war_lost")
        db.execute("UPDATE clan_wars SET winner_id=? WHERE id=?", (winner, w["id"]))
    db.commit()


def war_prize_of(w) -> int:
    return int((w["stake_a"] + w["stake_b"]) * (1 - CLAN_WAR_FEE))


def clan_cancel_war(war_id: int, clan_id: int) -> bool:
    """Отмена/отклонение вызова: ставка вызвавшего клана возвращается в его казну."""
    w = db.execute("SELECT * FROM clan_wars WHERE id=? AND status='pending' AND (clan_a=? OR clan_b=?)",
                   (war_id, clan_id, clan_id)).fetchone()
    if not w:
        return False
    if w["stake_a"]:
        db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (w["stake_a"], w["clan_a"]))
        clan_log(w["clan_a"], 0, w["stake_a"], "war_refund")
    db.execute("DELETE FROM clan_wars WHERE id=?", (war_id,))
    db.commit()
    return True


def clan_invite_markup(target_id: int, clan_id: int):
    return kbd([[("✅ Да, вступить", f"cl:{target_id}:inv:{clan_id}:y"), ("❌ Нет", f"cl:{target_id}:inv:{clan_id}:n")]])


def clan_make_invite(inviter_id: int, target_id: int, target_name: str):
    """→ (ok, текст ошибки или None, строка клана, текст приглашения)."""
    clan = clan_of(inviter_id)
    if not clan or clan["role"] not in ("founder", "deputy"):
        return False, "Приглашать игроков может основатель или заместитель клана.", None, ""
    if target_id == inviter_id:
        return False, "Себя приглашать не нужно 🙂", None, ""
    if clan_of(target_id):
        return False, "Этот игрок уже состоит в клане.", None, ""
    count = db.execute("SELECT COUNT(*) n FROM clan_members WHERE clan_id=?", (clan["id"],)).fetchone()["n"]
    if count >= CLAN_MEMBER_LIMIT[clan["level"]]:
        return False, "В клане нет свободных мест. Улучшите клан за счёт казны: /clan upgrade", None, ""
    get_user(target_id, target_name)
    db.execute("INSERT OR REPLACE INTO clan_invites(clan_id,user_id,inviter_id,created) VALUES(?,?,?,?)",
               (clan["id"], target_id, inviter_id, int(time.time())))
    db.commit()
    inviter = db.execute("SELECT name FROM users WHERE id=?", (inviter_id,)).fetchone()
    text = (f"🏰 {mention(target_id, target_name)}, вас приглашают в клан <b>{html.escape(clan['name'])}</b>\n"
            f"Пригласил: {mention(inviter_id, inviter['name'] if inviter else 'игрок')}\n"
            f"👥 {count}/{CLAN_MEMBER_LIMIT[clan['level']]} · ур. {clan['level']} · 🏆 побед: {clan['wins']}\n\n"
            "Хотите вступить?")
    return True, None, clan, text


def clan_deposit_money(uid: int, amount: int):
    clan = clan_of(uid)
    if not clan:
        return False, "Вы не состоите в клане."
    if not amount or amount <= 0:
        return False, "Укажите сумму."
    if not charge(uid, amount):
        return False, "Не хватает денег."
    db.execute("UPDATE clans SET treasury=treasury+? WHERE id=?", (amount, clan["id"]))
    clan_log(clan["id"], uid, amount, "deposit")
    db.commit()
    return True, f"🏦 В казну внесено {fmt(amount)} 💰. Казна: {fmt(clan['treasury'] + amount)}."


def clan_upgrade(uid: int):
    clan = clan_of(uid)
    if not clan or clan["role"] not in ("founder", "deputy"):
        return False, "Улучшать клан может основатель или заместитель."
    nxt = clan["level"] + 1
    if nxt > CLAN_MAX_LEVEL:
        return False, "Клан уже максимального уровня."
    cost = CLAN_UPGRADE_COST[nxt]
    cur = db.execute("UPDATE clans SET treasury=treasury-?, level=? WHERE id=? AND treasury>=? AND level=?",
                     (cost, nxt, clan["id"], cost, clan["level"]))
    if cur.rowcount != 1:
        db.rollback()
        return False, f"В казне не хватает денег. Нужно {fmt(cost)} 💰 (сейчас {fmt(clan['treasury'])})."
    clan_log(clan["id"], uid, -cost, "upgrade")
    db.commit()
    return True, (f"⬆️ Клан улучшен до уровня <b>{nxt}</b>!\n"
                  f"👥 Лимит участников: {CLAN_MEMBER_LIMIT[nxt]} · 💼 доплата к зарплате из казны: +{int(CLAN_WORK_BONUS[nxt]*100)}%")


REASON_TITLES = {"deposit": "взнос", "withdraw": "вывод", "upgrade": "улучшение клана",
                 "war_prize": "приз за победу", "war_draw": "приз за ничью",
                 "war_stake": "ставка на войну", "war_win": "банк ставок за победу", "war_refund": "возврат ставки",
                 "war_loot": "казна побеждённого клана", "war_lost": "казна забрана победителем", "auto": "автовзнос"}


def clan_log_view(uid: int):
    clan = clan_of(uid)
    if not clan:
        return "Вы не состоите в клане.", kbd([[("🏰 Кланы", f"nav:{uid}:clans")]])
    rows = db.execute(
        """SELECT l.*, u.name FROM clan_treasury_log l LEFT JOIN users u ON u.id=l.user_id
           WHERE l.clan_id=? ORDER BY l.id DESC LIMIT 12""", (clan["id"],)).fetchall()
    lines = [f"📒 <b>Журнал казны</b> · 🏦 {fmt(clan['treasury'])} 💰", ""]
    if not rows:
        lines.append("Операций пока нет.")
    for r in rows:
        who = html.escape(r["name"]) if r["name"] else "клан"
        sign = "+" if r["delta"] > 0 else "−"
        lines.append(f"{sign}{fmt(abs(r['delta']))} · {REASON_TITLES.get(r['reason'], r['reason'])} · {who}")
    return "\n".join(lines), kbd([[("⬅️ К клану", f"cl:{uid}:info")]])


async def clan_war_loop(bot: Bot) -> None:
    """Раз в минуту закрывает войны и сообщает основателям результат."""
    while True:
        await asyncio.sleep(60)
        try:
            finish_expired_wars()
            rows = db.execute(
                """SELECT w.*, a.name an, b.name bn, a.founder_id fa, b.founder_id fb
                   FROM clan_wars w JOIN clans a ON a.id=w.clan_a JOIN clans b ON b.id=w.clan_b
                   WHERE w.status='finished' AND w.notified=0 LIMIT 20""").fetchall()
            for w in rows:
                db.execute("UPDATE clan_wars SET notified=1 WHERE id=?", (w["id"],))
                db.commit()
                if w["winner_id"] is None:
                    verdict = "🤝 Ничья! Ставки вернулись в казны кланов."
                else:
                    win = w["an"] if w["winner_id"] == w["clan_a"] else w["bn"]
                    verdict = f"🏆 Победил клан <b>{html.escape(win)}</b>! Банк ставок: +{fmt(war_prize_of(w))} 💰" + (f"\n💰 И казна проигравшего: +{fmt(w['loot'])} 💰" if w["loot"] else "")
                text = (f"🏁 Клубная война #{w['id']} окончена\n"
                        f"{html.escape(w['an'])} <b>{w['score_a']}</b> : <b>{w['score_b']}</b> {html.escape(w['bn'])}\n{verdict}")
                for fid in {w["fa"], w["fb"]}:
                    try:
                        await bot.send_message(fid, text)
                    except Exception:
                        pass
        except Exception:
            logging.exception("clan_war_loop")


def add_clan_war_points(uid: int, kind: str):
    """Начисляет очки только участнику клана, участвующего в активной войне."""
    points = CLAN_POINTS.get(kind, 0)
    if not points:
        return
    member = clan_of(uid)
    if not member:
        return
    now = int(time.time())
    finish_expired_wars(now)
    wars = db.execute(
        "SELECT * FROM clan_wars WHERE status='active' AND ends>? AND (clan_a=? OR clan_b=?)",
        (now, member["id"], member["id"]),
    ).fetchall()
    for war in wars:
        side = "score_a" if war["clan_a"] == member["id"] else "score_b"
        counter = {"work": "work_count", "mine": "mine_count", "robbery": "robbery_count"}[kind]
        db.execute(f"UPDATE clan_wars SET {side}={side}+? WHERE id=?", (points, war["id"]))
        db.execute(
            f"""INSERT INTO clan_war_contributions(war_id,user_id,clan_id,points,{counter})
                VALUES(?,?,?,?,1)
                ON CONFLICT(war_id,user_id) DO UPDATE SET
                points=points+excluded.points, {counter}={counter}+1""",
            (war["id"], uid, member["id"], points),
        )
    if wars:
        db.commit()


ROLE_TITLES = {"founder": "Основатель", "deputy": "Заместитель", "member": "Участник"}


def clan_view(uid: int, notice: str = ""):
    finish_expired_wars()
    clan = clan_of(uid)
    if not clan:
        text = (
            "🏰 <b>КЛАНЫ</b>\n\n"
            f"Создание клана стоит <b>{fmt(CLAN_CREATE_COST)}</b> 💰.\n"
            "Приглашайте игроков, копите казну, улучшайте клан и сражайтесь в 24-часовых войнах "
            "(очки за работу, шахту и ограбления).\n\n"
            "Создать: <code>/clan create Название</code>"
        )
        if notice:
            text = notice + "\n\n" + text
        return text, kbd([[("📋 Список кланов", f"cl:{uid}:list"), ("➕ Создать клан", f"cl:{uid}:create")],
                          [("🏠 Меню", f"nav:{uid}:profile")]])
    members = db.execute(
        """SELECT u.id,u.name,cm.role FROM clan_members cm JOIN users u ON u.id=cm.user_id
           WHERE cm.clan_id=? ORDER BY CASE cm.role WHEN 'founder' THEN 0 WHEN 'deputy' THEN 1 ELSE 2 END,cm.joined""",
        (clan["id"],),
    ).fetchall()
    active = db.execute(
        "SELECT * FROM clan_wars WHERE status IN ('pending','active') AND (clan_a=? OR clan_b=?) ORDER BY id DESC LIMIT 1",
        (clan["id"], clan["id"]),
    ).fetchone()
    lvl = clan["level"]
    _b = db.execute("SELECT level FROM clan_business WHERE clan_id=?", (clan["id"],)).fetchone()
    _bl = _b["level"] if _b else 0
    lines = [f"🏰 <b>{html.escape(clan['name'])}</b> · №{clan['id']} · ур. {lvl}"]
    if notice:
        lines += ["", notice]
    lines += [
        "",
        f"🎖 Ваша роль: <b>{ROLE_TITLES.get(clan['role'], 'Участник')}</b>",
        f"👥 Участников: <b>{len(members)}/{CLAN_MEMBER_LIMIT[lvl]}</b>",
        f"🏦 Казна: <b>{fmt(clan['treasury'])}</b> 💰",
        f"💼 Доплата участникам из казны: +{int(CLAN_WORK_BONUS[lvl] * 100)}% к смене ({'вкл' if clan['bonus_on'] else 'выкл'}) · выплачено {fmt_short(clan['bonus_paid'])}",
        f"🏛 Предприятие: ур. {_bl}/{CLAN_BIZ_MAX} · +{fmt_short(clan_biz_income(_bl))}/ч в казну",
        f"🏆 Победы/поражения: {clan['wins']}/{clan['losses']}",
        "",
        "<b>Состав:</b>",
    ]
    for m in members[:15]:
        mark = {"founder": "👑", "deputy": "⭐", "member": "▫️"}.get(m["role"], "▫️")
        lines.append(f"{mark} {html.escape(m['name'])}")
    if len(members) > 15:
        lines.append(f"… и ещё {len(members) - 15}")
    if active:
        enemy_id = active["clan_b"] if active["clan_a"] == clan["id"] else active["clan_a"]
        enemy = db.execute("SELECT name FROM clans WHERE id=?", (enemy_id,)).fetchone()
        ename = html.escape(enemy["name"] if enemy else "клан")
        if active["status"] == "active":
            mine_s = active["score_a"] if active["clan_a"] == clan["id"] else active["score_b"]
            their_s = active["score_b"] if active["clan_a"] == clan["id"] else active["score_a"]
            lines += ["", f"⚔️ Война с <b>{ename}</b>",
                      f"⏳ Осталось: {fmt_time(max(0, active['ends'] - int(time.time())))}",
                      f"📊 Счёт: <b>{mine_s}</b> : <b>{their_s}</b>"]
        elif active["clan_b"] == clan["id"]:
            lines += ["", f"📨 Вас вызвал клан <b>{ename}</b> — примите вызов в разделе «Войны»."]
        else:
            lines += ["", f"📨 Ждём ответа клана <b>{ename}</b>."]
    if clan["role"] in ("founder", "deputy"):
        lines += ["", "➕ Пригласить: ответьте на сообщение игрока словами «пригласить в клан»"]
    keys = [[("💰 +10к", f"cl:{uid}:dep:10000"), ("💰 +100к", f"cl:{uid}:dep:100000"), ("💰 +1кк", f"cl:{uid}:dep:1000000")],
            [("⚔️ Войны", f"cl:{uid}:war"), ("📒 Журнал казны", f"cl:{uid}:log")],
            [("🏛 Предприятие клана", f"cl:{uid}:bz"), ("📋 Список кланов", f"cl:{uid}:list")]]
    if clan["role"] in ("founder", "deputy") and lvl < CLAN_MAX_LEVEL:
        keys.insert(2, [(f"⬆️ Улучшить до {lvl + 1} ур. · {fmt_short(CLAN_UPGRADE_COST[lvl + 1])}", f"cl:{uid}:up")])
    if clan["role"] == "founder":
        keys.append([("💼 Доплата из казны: вкл/выкл", f"cl:{uid}:bon")])
    keys.append([("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(keys)


def clan_list_view(uid: int):
    clan = clan_of(uid)
    rows = db.execute(
        """SELECT c.id,c.name,c.treasury,c.level,c.wins,COUNT(cm.user_id) members FROM clans c
           LEFT JOIN clan_members cm ON cm.clan_id=c.id GROUP BY c.id ORDER BY c.wins DESC,members DESC,c.id LIMIT 15"""
    ).fetchall()
    if not rows:
        text = "🏰 <b>СПИСОК КЛАНОВ</b>\n\nПока никто не создал клан.\nСоздать: <code>/clan create Название</code>"
    else:
        text = "🏰 <b>СПИСОК КЛАНОВ</b>\n\n" + "\n".join(
            f"№{r['id']} · <b>{html.escape(r['name'])}</b> · ур.{r['level']} · 👥 {r['members']} · 🏆 {r['wins']} · 🏦 {fmt_short(r['treasury'])}"
            for r in rows)
    keys = []
    if clan and clan["role"] == "founder":
        text += "\n\nНажмите на клан, чтобы бросить ему вызов:"
        others = [r for r in rows if r["id"] != clan["id"]]
        keys += chunk([(f"⚔️ {r['name'][:14]}", f"cl:{uid}:ch:{r['id']}") for r in others], 2)
    keys.append([("⬅️ К клану", f"cl:{uid}:info")])
    return text, kbd(keys)


def clan_wars_view(uid: int):
    clan = clan_of(uid)
    if not clan:
        return "Сначала создайте клан или вступите в существующий.", kbd([[("🏰 Кланы", f"nav:{uid}:clans")]])
    finish_expired_wars()
    rows = db.execute(
        """SELECT w.*,a.name an,b.name bn FROM clan_wars w
           JOIN clans a ON a.id=w.clan_a JOIN clans b ON b.id=w.clan_b
           WHERE (w.clan_a=? OR w.clan_b=?) ORDER BY w.id DESC LIMIT 6""",
        (clan["id"], clan["id"]),
    ).fetchall()
    keys = []
    out = ["⚔️ <b>КЛУБНЫЕ ВОЙНЫ</b>",
           f"За 24 часа: 💼 работа +{CLAN_POINTS['work']} · ⛏ шахта +{CLAN_POINTS['mine']} · 🥷 ограбление +{CLAN_POINTS['robbery']}",
           f"💰 Ставка {fmt(CLAN_WAR_STAKE)} из казны каждого клана. Победитель забирает банк (−{int(CLAN_WAR_FEE * 100)}% комиссия) и ВСЮ казну проигравшего, при ничьей ставки возвращаются"]
    if not rows:
        out.append("\nВойн пока нет. Откройте «Список кланов» и бросьте вызов.")
    for w in rows:
        if w["status"] == "pending":
            state = "📨 ожидает принятия"
            if w["clan_b"] == clan["id"] and clan["role"] == "founder":
                keys.append([(f"✅ Принять #{w['id']}", f"cl:{uid}:acc:{w['id']}"), ("❌ Отклонить", f"cl:{uid}:dec:{w['id']}")])
            if w["clan_a"] == clan["id"] and clan["role"] == "founder":
                keys.append([(f"↩️ Отозвать #{w['id']}", f"cl:{uid}:dec:{w['id']}")])
        elif w["status"] == "active":
            state = "🟢 идёт · осталось " + fmt_time(max(0, w["ends"] - int(time.time())))
        else:
            state = "🏁 завершена"
        out.append(f"\n#{w['id']} · <b>{html.escape(w['an'])}</b> {w['score_a']} : {w['score_b']} <b>{html.escape(w['bn'])}</b>\n{state}")
        if w["status"] == "finished":
            win = w["an"] if w["winner_id"] == w["clan_a"] else w["bn"] if w["winner_id"] == w["clan_b"] else None
            out.append("🏆 " + (html.escape(win) if win else "ничья"))
    if clan["role"] == "founder":
        keys.append([("📋 Выбрать соперника", f"cl:{uid}:list")])
    keys.append([("⬅️ К клану", f"cl:{uid}:info")])
    return "\n".join(out), kbd(keys)


def clan_challenge(uid: int, enemy_id: int):
    """→ (ok, текст, id войны, основатель врага)."""
    clan = clan_of(uid)
    if not clan or clan["role"] != "founder":
        return False, "Вызвать другой клан может только основатель.", 0, 0
    enemy = db.execute("SELECT * FROM clans WHERE id=?", (enemy_id,)).fetchone()
    if not enemy or enemy_id == clan["id"]:
        return False, "Клан не найден или нельзя вызвать самих себя.", 0, 0
    busy = db.execute("SELECT 1 FROM clan_wars WHERE status IN ('pending','active') AND (clan_a IN (?,?) OR clan_b IN (?,?))",
                      (clan["id"], enemy_id, clan["id"], enemy_id)).fetchone()
    if busy:
        return False, "Один из кланов уже участвует в вызове или войне.", 0, 0
    taken = db.execute("UPDATE clans SET treasury=treasury-? WHERE id=? AND treasury>=?",
                       (CLAN_WAR_STAKE, clan["id"], CLAN_WAR_STAKE))
    if taken.rowcount != 1:
        db.rollback()
        return False, f"Для войны в казне нужно минимум {fmt(CLAN_WAR_STAKE)} 💰 — это ставка клана. Пополните казну.", 0, 0
    cur = db.execute("INSERT INTO clan_wars(clan_a,clan_b,challenged_by,status,created,stake_a) VALUES(?,?,?,'pending',?,?)",
                     (clan["id"], enemy_id, uid, int(time.time()), CLAN_WAR_STAKE))
    clan_log(clan["id"], uid, -CLAN_WAR_STAKE, "war_stake")
    db.commit()
    return True, (f"📨 Вызов отправлен клану <b>{html.escape(enemy['name'])}</b>. Ставка {fmt(CLAN_WAR_STAKE)} 💰 внесена из казны. "
                  "Ждём ответа (до 24 ч)."), cur.lastrowid, enemy["founder_id"]


def clan_accept(uid: int, war_id: int):
    clan = clan_of(uid)
    if not clan or clan["role"] != "founder":
        return False, "Принять вызов может основатель клана."
    war = db.execute("SELECT * FROM clan_wars WHERE id=? AND status='pending'", (war_id,)).fetchone()
    if not war or war["clan_b"] != clan["id"]:
        return False, "Вызов не найден или адресован другому клану."
    now = int(time.time())
    taken = db.execute("UPDATE clans SET treasury=treasury-? WHERE id=? AND treasury>=?",
                       (CLAN_WAR_STAKE, clan["id"], CLAN_WAR_STAKE))
    if taken.rowcount != 1:
        db.rollback()
        return False, f"Для принятия вызова в казне нужно {fmt(CLAN_WAR_STAKE)} 💰 (ставка клана). Пополните казну."
    cur = db.execute("UPDATE clan_wars SET status='active',started=?,ends=?,stake_b=? WHERE id=? AND status='pending'",
                     (now, now + CLAN_WAR_SECONDS, CLAN_WAR_STAKE, war_id))
    if cur.rowcount != 1:
        db.rollback()
        return False, "Вызов уже недоступен."
    clan_log(clan["id"], uid, -CLAN_WAR_STAKE, "war_stake")
    db.commit()
    return True, (f"⚔️ <b>КЛУБНАЯ ВОЙНА НАЧАЛАСЬ!</b> 24 часа на набор очков.\n"
                  f"💼 Работа +{CLAN_POINTS['work']} · ⛏ шахта +{CLAN_POINTS['mine']} · 🥷 ограбление +{CLAN_POINTS['robbery']}")


async def cb_clan(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    arg = p[2] if len(p) > 2 else ""
    note = ""
    alert = False
    if action == "inv":
        answer = p[3] if len(p) > 3 else "n"
        inv = db.execute("SELECT * FROM clan_invites WHERE clan_id=? AND user_id=?", (int(arg or 0), uid)).fetchone() if arg.isdigit() else None
        target_clan = db.execute("SELECT * FROM clans WHERE id=?", (inv["clan_id"],)).fetchone() if inv else None
        if not inv or not target_clan or int(time.time()) - inv["created"] > CLAN_INVITE_TTL:
            out = "⌛ Приглашение устарело или отменено."
        elif answer != "y":
            db.execute("DELETE FROM clan_invites WHERE clan_id=? AND user_id=?", (inv["clan_id"], uid))
            db.commit()
            out = f"❌ Вы отказались от вступления в клан «{html.escape(target_clan['name'])}»."
            try:
                await c.bot.send_message(inv["inviter_id"], f"❌ {mention(uid, c.from_user.full_name)} отказался вступать в клан «{html.escape(target_clan['name'])}».")
            except Exception:
                pass
        elif clan_of(uid):
            out = "Вы уже состоите в клане."
        else:
            count = db.execute("SELECT COUNT(*) n FROM clan_members WHERE clan_id=?", (inv["clan_id"],)).fetchone()["n"]
            if count >= CLAN_MEMBER_LIMIT.get(target_clan["level"], 10):
                out = "В клане уже нет мест."
            else:
                db.execute("INSERT INTO clan_members(clan_id,user_id,role,joined) VALUES(?,?,'member',?)",
                           (inv["clan_id"], uid, int(time.time())))
                db.execute("DELETE FROM clan_invites WHERE user_id=?", (uid,))
                db.commit()
                out = f"✅ Вы вступили в клан <b>{html.escape(target_clan['name'])}</b>! Меню клана: /clan"
                try:
                    await c.bot.send_message(inv["inviter_id"], f"✅ {mention(uid, c.from_user.full_name)} вступил в клан «{html.escape(target_clan['name'])}».")
                except Exception:
                    pass
        await safe_edit(c.message, out, None)
        await safe_answer(c)
        return
    if action == "bon":
        _, note = clan_toggle_bonus(uid)
        alert = True
        text, markup = clan_view(uid, note)
    elif action == "list":
        text, markup = clan_list_view(uid)
    elif action == "war":
        text, markup = clan_wars_view(uid)
    elif action == "log":
        text, markup = clan_log_view(uid)
    elif action == "create":
        text = (f"➕ <b>СОЗДАНИЕ КЛАНА</b>\n\nСтоимость: <b>{fmt(CLAN_CREATE_COST)} 💰</b>. Отправьте команду:\n"
                "<code>/clan create Название</code>\n\nНазвание: от 3 до 24 символов.")
        markup = kbd([[("⬅️ Назад", f"cl:{uid}:info")]])
    elif action == "dep" and arg.isdigit():
        _, note = clan_deposit_money(uid, int(arg))
        alert = True
        text, markup = clan_view(uid)
    elif action == "bz":
        text, markup = clan_biz_view(uid)
    elif action == "bzup":
        ok, msg = clan_biz_upgrade(uid)
        text, markup = clan_biz_view(uid, msg)
        note, alert = re.sub(r"<[^>]+>", "", msg), not ok
    elif action == "up":
        _, msg = clan_upgrade(uid)
        alert = True
        text, markup = clan_view(uid, msg)
        note = re.sub(r"<[^>]+>", "", msg)
    elif action == "ch" and arg.isdigit():
        ok, msg, war_id, founder = clan_challenge(uid, int(arg))
        if ok:
            me = clan_of(uid)
            try:
                await c.bot.send_message(
                    founder,
                    f"⚔️ Клан <b>{html.escape(me['name'])}</b> вызывает ваш клан на войну!\nПринять: Кланы → Войны.",
                )
            except Exception:
                pass
        note = re.sub(r"<[^>]+>", "", msg)
        alert = True
        text, markup = clan_wars_view(uid)
    elif action == "acc" and arg.isdigit():
        _, msg = clan_accept(uid, int(arg))
        note = re.sub(r"<[^>]+>", "", msg)
        alert = True
        text, markup = clan_wars_view(uid)
    elif action == "dec" and arg.isdigit():
        clan = clan_of(uid)
        if clan and clan["role"] == "founder":
            clan_cancel_war(int(arg), clan["id"])
        text, markup = clan_wars_view(uid)
    else:
        text, markup = clan_view(uid)
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note[:190] if note else None, alert and bool(note))


@command("clans", "clan", "кланы", "клан")
async def cmd_clan(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    action = args[0].lower() if args else "menu"
    clan = clan_of(uid)
    if action in ("menu", "меню", "info"):
        text, markup = clan_view(uid)
        await m.reply(text, reply_markup=markup)
        return
    if action in ("biz", "business", "бизнес", "предприятие"):
        if not clan:
            await m.reply("Предприятие есть только у клана. Сначала вступите в клан.")
            return
        if len(args) > 1 and args[1].lower() in ("up", "улучшить", "купить"):
            ok, msg = clan_biz_upgrade(uid)
            await m.reply(msg)
            return
        text, markup = clan_biz_view(uid)
        await m.reply(text, reply_markup=markup)
        return
    if action in ("list", "список"):
        rows = db.execute(
            """SELECT c.id,c.name,c.treasury,COUNT(cm.user_id) members FROM clans c
               LEFT JOIN clan_members cm ON cm.clan_id=c.id GROUP BY c.id ORDER BY members DESC,c.id LIMIT 30"""
        ).fetchall()
        if not rows:
            await m.reply("Пока нет созданных кланов.")
            return
        text = "🏰 <b>КЛАНЫ</b>\n\n" + "\n".join(
            f"№{r['id']} · <b>{html.escape(r['name'])}</b> · 👥 {r['members']} · 🏦 {fmt(r['treasury'])}"
            for r in rows
        ) + "\n\nВызов: <code>/war challenge ID</code>"
        await m.reply(text)
        return
    if action in ("create", "создать"):
        if clan:
            await m.reply("Вы уже состоите в клане. Сначала выйдите из него.")
            return
        name = " ".join(args[1:]).strip()
        if not 3 <= len(name) <= 24 or any(ch in name for ch in "<>\n"):
            await m.reply("Название клана — от 3 до 24 символов. Пример: <code>/clan create Волки</code>")
            return
        if not charge(uid, CLAN_CREATE_COST, "clan_create"):
            await m.reply(f"Создание стоит {fmt(CLAN_CREATE_COST)} 💰. Не хватает денег.")
            return
        try:
            cur = db.execute("INSERT INTO clans(name,founder_id,created) VALUES(?,?,?)",
                             (name, uid, int(time.time())))
            clan_id = cur.lastrowid
            db.execute("INSERT INTO clan_members(clan_id,user_id,role,joined) VALUES(?,?,'founder',?)",
                       (clan_id, uid, int(time.time())))
            db.commit()
        except sqlite3.IntegrityError:
            db.rollback()
            change_balance(uid, CLAN_CREATE_COST)
            await m.reply("Такое название уже занято. Деньги возвращены.")
            return
        await m.reply(f"🏰 Клан <b>{html.escape(name)}</b> создан! №{clan_id}\nСписано: {fmt(CLAN_CREATE_COST)} 💰")
        return
    if action in ("invite", "пригласить"):
        target = m.reply_to_message.from_user if m.reply_to_message else None
        in_group = target is not None
        if target is None and len(args) > 1 and args[1].lstrip("-").isdigit():
            row = db.execute("SELECT id,name FROM users WHERE id=?", (int(args[1]),)).fetchone()
            if not row:
                await m.reply("Игрок с таким ID ещё не запускал бота.")
                return
            tid, tname = row["id"], row["name"]
        elif target is not None and not target.is_bot:
            tid, tname = target.id, target.full_name
        else:
            await m.reply("Ответьте на сообщение игрока словами <code>пригласить в клан</code> "
                          "или напишите <code>/clan invite ID</code>.")
            return
        ok, err, inv_clan, text = clan_make_invite(uid, tid, tname)
        if not ok:
            await m.reply(err)
            return
        markup = clan_invite_markup(tid, inv_clan["id"])
        if in_group:
            await m.reply_to_message.reply(text, reply_markup=markup)
            return
        try:
            await m.bot.send_message(tid, text, reply_markup=markup)
            await m.reply(f"📨 Приглашение отправлено игроку {mention(tid, tname)}.")
        except Exception:
            await m.reply("Не удалось написать игроку: он не запускал бота в личке. Пригласите его ответом на сообщение в чате.")
        return
    if action in ("bonus", "доплата"):
        ok, msg = clan_toggle_bonus(uid)
        await m.reply(msg)
        return
    if action in ("join", "вступить"):
        if clan:
            await m.reply("Вы уже состоите в клане.")
            return
        inv = db.execute("SELECT * FROM clan_invites WHERE user_id=? ORDER BY created DESC LIMIT 1", (uid,)).fetchone()
        if not inv:
            await m.reply("У вас нет приглашений в клан.")
            return
        target_clan = db.execute("SELECT level FROM clans WHERE id=?", (inv["clan_id"],)).fetchone()
        count = db.execute("SELECT COUNT(*) n FROM clan_members WHERE clan_id=?", (inv["clan_id"],)).fetchone()["n"]
        if not target_clan:
            db.execute("DELETE FROM clan_invites WHERE user_id=?", (uid,))
            db.commit()
            await m.reply("Этот клан уже распущен.")
            return
        if count >= CLAN_MEMBER_LIMIT.get(target_clan["level"], 10):
            await m.reply("В клане нет мест — пусть основатель улучшит клан.")
            return
        db.execute("INSERT INTO clan_members(clan_id,user_id,role,joined) VALUES(?,?,'member',?)",
                   (inv["clan_id"], uid, int(time.time())))
        db.execute("DELETE FROM clan_invites WHERE user_id=?", (uid,))
        db.commit()
        await m.reply("✅ Вы вступили в клан.")
        return
    if action in ("leave", "выйти"):
        if not clan:
            await m.reply("Вы не состоите в клане.")
        elif clan["role"] == "founder":
            await m.reply("Основатель не может выйти, пока не передаст роль. Используйте /clan disband для роспуска.")
        else:
            db.execute("DELETE FROM clan_members WHERE user_id=?", (uid,))
            db.execute("DELETE FROM clan_invites WHERE user_id=?", (uid,))
            db.commit()
            await m.reply("Вы вышли из клана.")
        return
    if action in ("disband", "распустить"):
        if not clan or clan["role"] != "founder":
            await m.reply("Распустить клан может только основатель.")
            return
        active = db.execute("SELECT 1 FROM clan_wars WHERE status IN ('pending','active') AND (clan_a=? OR clan_b=?)",
                            (clan["id"],clan["id"])).fetchone()
        if active:
            await m.reply("Нельзя распустить клан во время вызова или войны.")
            return
        if clan["treasury"]:
            await m.reply("Сначала выведите деньги из казны: <code>/clan withdraw сумма</code>.")
            return
        db.execute("DELETE FROM clan_invites WHERE clan_id=?", (clan["id"],))
        db.execute("DELETE FROM clan_members WHERE clan_id=?", (clan["id"],))
        db.execute("DELETE FROM clans WHERE id=?", (clan["id"],))
        db.commit()
        await m.reply("Клан распущен.")
        return
    if action in ("deposit", "положить", "внести"):
        if not clan or len(args) < 2:
            await m.reply("Формат: <code>/clan deposit сумма</code>")
            return
        amount = parse_amount(args[1], balance_of(uid))
        ok, msg = clan_deposit_money(uid, amount)
        await m.reply(msg)
        return
    if action in ("upgrade", "улучшить", "уровень"):
        ok, msg = clan_upgrade(uid)
        await m.reply(msg)
        return
    if action in ("log", "журнал", "казна"):
        text, markup = clan_log_view(uid)
        await m.reply(text, reply_markup=markup)
        return
    if action in ("withdraw", "снять"):
        if not clan or clan["role"] != "founder" or len(args) < 2:
            await m.reply("Выводить деньги из казны может только основатель: /clan withdraw сумма")
            return
        amount = parse_amount(args[1], clan["treasury"])
        if not amount or amount > clan["treasury"]:
            await m.reply("В казне недостаточно денег.")
            return
        db.execute("UPDATE clans SET treasury=treasury-? WHERE id=?", (amount,clan["id"]))
        db.execute("INSERT INTO clan_treasury_log(clan_id,user_id,delta,reason,created) VALUES(?,?,?,'withdraw',?)",
                   (clan["id"],uid,-amount,int(time.time())))
        fee = int(amount * CLAN_WITHDRAW_FEE)
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount - fee, uid))
        db.commit()
        await m.reply(f"💸 Из казны списано {fmt(amount)} 💰, вам на руки {fmt(amount - fee)} "
                      f"(комиссия {int(CLAN_WITHDRAW_FEE * 100)}%). Остаток: {fmt(clan['treasury'] - amount)}.")
        return
    if action in ("kick", "исключить"):
        if not clan or clan["role"] != "founder":
            await m.reply("Исключать участников может только основатель.")
            return
        target = m.reply_to_message.from_user if m.reply_to_message else None
        member = db.execute("SELECT role FROM clan_members WHERE clan_id=? AND user_id=?",
                            (clan["id"],target.id if target else 0)).fetchone()
        if not member or member["role"] == "founder":
            await m.reply("Ответьте на сообщение участника своего клана.")
            return
        db.execute("DELETE FROM clan_members WHERE clan_id=? AND user_id=?", (clan["id"],target.id))
        db.commit()
        await m.reply("Игрок исключён из клана.")
        return
    if action in ("promote", "заместитель"):
        if not clan or clan["role"] != "founder":
            await m.reply("Назначать заместителя может только основатель.")
            return
        target = m.reply_to_message.from_user if m.reply_to_message else None
        if not target or not db.execute("SELECT 1 FROM clan_members WHERE clan_id=? AND user_id=?",(clan["id"],target.id)).fetchone():
            await m.reply("Ответьте на сообщение участника своего клана.")
            return
        db.execute("UPDATE clan_members SET role='member' WHERE clan_id=? AND role='deputy'",(clan["id"],))
        db.execute("UPDATE clan_members SET role='deputy' WHERE clan_id=? AND user_id=?",(clan["id"],target.id))
        db.commit()
        await m.reply("⭐ Заместитель назначен.")
        return
    await m.reply("Команды клана: create, list, invite, join, leave, deposit, withdraw, upgrade, log, kick, promote, disband.")


@command("war", "война", "войны", "клубнаявойна")
async def cmd_war(m: Message, args: list, u: sqlite3.Row):
    finish_expired_wars()
    uid = u["id"]
    clan = clan_of(uid)
    action = args[0].lower() if args else "status"
    if action in ("status", "статус", "menu"):
        if not clan:
            await m.reply("Сначала вступите в клан: /clans")
            return
        rows = db.execute(
            """SELECT w.*,a.name an,b.name bn FROM clan_wars w
               JOIN clans a ON a.id=w.clan_a JOIN clans b ON b.id=w.clan_b
               WHERE (w.clan_a=? OR w.clan_b=?) ORDER BY w.id DESC LIMIT 5""",
            (clan["id"],clan["id"]),
        ).fetchall()
        if not rows:
            await m.reply("⚔️ У клана пока нет клубных войн. Вызов: /war challenge ID_КЛАНА")
            return
        out=["⚔️ <b>КЛУБНЫЕ ВОЙНЫ</b>"]
        for w in rows:
            if w["status"] == "pending":
                state = "ожидает принятия"
            elif w["status"] == "active":
                state = "идёт · осталось " + fmt_time(max(0,w["ends"]-int(time.time())))
            else:
                state = "завершена"
            out.append(f"\n#{w['id']} · {html.escape(w['an'])} — {html.escape(w['bn'])}\n{state}\nСчёт: {w['score_a']} : {w['score_b']}")
            if w["status"] == "finished":
                out.append("🏆 Победитель: " + (html.escape(w["an"] if w["winner_id"]==w["clan_a"] else w["bn"]) if w["winner_id"] else "ничья"))
        await m.reply("\n".join(out))
        return
    if action in ("challenge", "вызов", "вызвать"):
        if not clan or clan["role"] != "founder":
            await m.reply("Вызвать другой клан может только основатель.")
            return
        if len(args) < 2 or not args[1].isdigit():
            await m.reply("Формат: <code>/war challenge ID_КЛАНА</code>. Список: /clan list")
            return
        enemy_id = int(args[1])
        ok, msg, war_id, founder = clan_challenge(uid, enemy_id)
        await m.reply(msg)
        if not ok:
            return
        enemy = db.execute("SELECT * FROM clans WHERE id=?", (enemy_id,)).fetchone()
        try:
            await m.bot.send_message(
                enemy["founder_id"],
                f"⚔️ Ваш клан «{html.escape(enemy['name'])}» вызвали на клубную войну!\n"
                f"Противник: «{html.escape(clan['name'])}» · война №{war_id}.\n"
                f"Принять вызов в течение времени ожидания: <code>/war accept {war_id}</code>.\n"
                f"Посмотреть кланы: <code>/clans list</code>.",
            )
        except Exception:
            logging.info("Не удалось отправить уведомление основателю клана %s", enemy_id)
        return
    if action in ("accept", "принять"):
        if not clan or clan["role"] != "founder" or len(args)<2 or not args[1].isdigit():
            await m.reply("Принять вызов может основатель клана: /war accept ID_ВОЙНЫ")
            return
        ok, msg = clan_accept(uid, int(args[1]))
        await m.reply(msg)
        return
    if action in ("cancel", "отмена"):
        if not clan or clan["role"] != "founder" or len(args)<2 or not args[1].isdigit():
            await m.reply("Отменить вызов может основатель: /war cancel ID")
            return
        done = clan_cancel_war(int(args[1]), clan["id"])
        await m.reply("Вызов отменён, ставка вернулась в казну." if done else "Нельзя отменить этот вызов.")
        return
    await m.reply("Команды: /war status, /war challenge ID, /war accept ID, /war cancel ID.")


@command("money_stats", "деньги_стата", "экономика_админ")
async def cmd_money_stats(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    now = int(time.time())
    users = db.execute("SELECT COUNT(*) n, COALESCE(SUM(balance),0) cash, COALESCE(AVG(balance),0) avg FROM users").fetchone()
    median = db.execute("SELECT balance FROM users ORDER BY balance LIMIT 1 OFFSET (SELECT COUNT(*)/2 FROM users)").fetchone()
    new_24 = db.execute("SELECT COUNT(*) n FROM users WHERE created>=?", (now - 86400,)).fetchone()["n"]
    active_24 = db.execute("SELECT COUNT(DISTINCT user_id) n FROM money_ledger WHERE created>=?", (now - 86400,)).fetchone()["n"]
    dep = db.execute("SELECT COALESCE(SUM(amount),0) n, COUNT(*) c, COALESCE(SUM(amount*rate),0) pr FROM bank_deposits WHERE claimed=0").fetchone()
    treasury = db.execute("SELECT COALESCE(SUM(treasury),0) n, COUNT(*) c FROM clans").fetchone()
    btc = db.execute("SELECT COALESCE(SUM(btc),0) n FROM gpu_farms").fetchone()["n"]
    btc_price = db.execute("SELECT price FROM btc_market WHERE id=1").fetchone()["price"]
    biz_total, biz_hour, biz_count = 0, 0, 0
    for r in db.execute("SELECT * FROM biz").fetchall():
        item = BIZ_BY_ID.get(r["biz_id"])
        if item:
            biz_count += 1
            biz_total += item[2]
            biz_hour += hourly(r)
    def led(since):
        return db.execute(
            """SELECT COALESCE(SUM(CASE WHEN delta>0 THEN delta ELSE 0 END),0) i,
                      COALESCE(-SUM(CASE WHEN delta<0 THEN delta ELSE 0 END),0) o, COUNT(*) n
               FROM money_ledger WHERE created>=?""", (since,)).fetchone()
    h1, d1, w1, all_t = led(now - 3600), led(now - 86400), led(now - 7 * 86400), led(0)
    def line(label, r):
        return f"{label}: +{fmt_short(r['i'])} / −{fmt_short(r['o'])} · чистый {'+' if r['i'] >= r['o'] else '−'}{fmt_short(abs(r['i'] - r['o']))} · {r['n']} оп."
    rich = db.execute("SELECT COUNT(*) n FROM users WHERE balance>=1000000").fetchone()["n"]
    poor = db.execute("SELECT COUNT(*) n FROM users WHERE balance<1000").fetchone()["n"]
    gainers = db.execute(
        """SELECT u.name, SUM(l.delta) d FROM money_ledger l JOIN users u ON u.id=l.user_id
           WHERE l.created>=? GROUP BY l.user_id ORDER BY d DESC LIMIT 5""", (now - 86400,)).fetchall()
    top = db.execute("SELECT name, balance FROM users ORDER BY balance DESC LIMIT 5").fetchall()
    top_clans = db.execute("SELECT name, treasury, level FROM clans ORDER BY treasury DESC LIMIT 3").fetchall()
    wars = db.execute("SELECT COUNT(*) n FROM clan_wars WHERE status='active'").fetchone()["n"]
    total_assets = users["cash"] + dep["n"] + treasury["n"] + int(btc * btc_price)
    L = [
        "📊 <b>АДМИН · ФИНАНСЫ</b>",
        "",
        "<b>👥 Игроки</b>",
        f"Всего: {users['n']} · новых за 24ч: {new_24} · с движением денег за 24ч: {active_24}",
        f"Среднее: {fmt_short(int(users['avg']))} · медиана: {fmt_short(median['balance'] if median else 0)}",
        f"Богачей (от 1 млн): {rich} · бедных (до 1 000): {poor}",
        "",
        "<b>💰 Где лежат деньги</b>",
        f"На руках: {fmt_short(users['cash'])}",
        f"Во вкладах: {fmt_short(dep['n'])} ({dep['c']} шт.) · банк должен выплатить прибыли: {fmt_short(int(dep['pr']))}",
        f"Казны кланов: {fmt_short(treasury['n'])} ({treasury['c']} кл., войн идёт: {wars})",
        f"BTC: {fmt_short(int(btc * btc_price))} (курс {fmt(btc_price)})",
        f"Бизнесы: {biz_count} шт. на {fmt_short(biz_total)} · приносят {fmt_short(biz_hour)}/ч до налога",
        f"🌐 Всего активов: <b>{fmt_short(total_assets)}</b>",
        "",
        "<b>🔁 Движение по балансам</b>",
        line("За час", h1), line("За 24ч", d1), line("За 7 дн.", w1), line("Всего", all_t),
        "<i>Переводы между игроками и ограбления входят и в «+», и в «−».</i>",
        "",
        "<b>📈 Больше всех заработали за 24ч</b>",
    ]
    L += [f"{i}. {html.escape(r['name'])} — +{fmt_short(r['d'])}" for i, r in enumerate(gainers, 1) if r["d"] > 0] or ["—"]
    L += ["", "<b>🏆 Топ-5 по наличным</b>"]
    L += [f"{i}. {html.escape(r['name'])} — {fmt_short(r['balance'])}" for i, r in enumerate(top, 1)]
    if top_clans:
        L += ["", "<b>🏰 Богатейшие кланы</b>"]
        L += [f"{i}. {html.escape(r['name'])} (ур.{r['level']}) — {fmt_short(r['treasury'])}" for i, r in enumerate(top_clans, 1)]
    L.append("\n<i>История берётся из журнала, который ведётся с момента его установки.</i>")
    await m.reply("\n".join(L))


# ───────────────────────── Админ: разбор экономики ─────────────────────────


def econ_snapshot():
    btc_price = db.execute("SELECT price FROM btc_market WHERE id=1").fetchone()["price"]
    people = {}
    for r in db.execute("SELECT id,name,balance FROM users").fetchall():
        people[r["id"]] = {"name": r["name"], "cash": r["balance"], "dep": 0, "btc": 0, "biz": 0}
    for r in db.execute("SELECT user_id, SUM(amount) n FROM bank_deposits WHERE claimed=0 GROUP BY user_id").fetchall():
        if r["user_id"] in people:
            people[r["user_id"]]["dep"] = r["n"]
    for r in db.execute("SELECT user_id, btc FROM gpu_farms").fetchall():
        if r["user_id"] in people:
            people[r["user_id"]]["btc"] = int(r["btc"] * btc_price)
    for r in db.execute("SELECT user_id, biz_id FROM biz").fetchall():
        item = BIZ_BY_ID.get(r["biz_id"])
        if item and r["user_id"] in people:
            people[r["user_id"]]["biz"] += item[2]
    for v in people.values():
        v["worth"] = v["cash"] + v["dep"] + v["btc"] + v["biz"]
    treasury = db.execute("SELECT COALESCE(SUM(treasury),0) n FROM clans").fetchone()["n"]
    return people, treasury


def gini_of(values: list) -> float:
    vals = sorted(max(0, v) for v in values)
    n, total = len(vals), sum(vals)
    if n < 2 or total == 0:
        return 0.0
    cum = sum((i + 1) * v for i, v in enumerate(vals))
    return (2 * cum) / (n * total) - (n + 1) / n


def econ_ledger(since: int):
    return db.execute(
        """SELECT COALESCE(SUM(CASE WHEN delta>0 THEN delta ELSE 0 END),0) i,
                  COALESCE(-SUM(CASE WHEN delta<0 THEN delta ELSE 0 END),0) o, COUNT(*) n
           FROM money_ledger WHERE created>=?""", (since,)).fetchone()


FLOW_LABELS = {
    "work": "💼 Работа", "ore": "⛏ Руда", "biz": "🏢 Бизнесы (до налога)", "bank_interest": "🏦 Проценты по вкладам",
    "promo": "🎟 Промокоды", "case_win": "📦 Выигрыши кейсов", "rating": "⭐ Продажа рейтинга", "admin_give": "🛠 Выдано админом", "fish": "🎣 Продажа рыбы", "lottery_win": "🎟 Выигрыши лотереи (из налогов)", "clan_biz": "🏛 Доход предприятий кланов",
}
SINK_LABELS = {
    "tax_work": "🧾 Налог на зарплату", "tax_ore": "🧾 Налог на руду", "tax_biz": "🧾 Налог на бизнес",
    "tax_bank": "🧾 Налог на вклады", "tax_transfer": "🧾 Налог на переводы", "tax_luxury": "🧾 Налог на роскошь", "tax_fish": "🧾 Налог на рыбу", "sink_bait": "🎣 Наживка", "sink_clan_biz": "🏛 Вложения в предприятия кланов",
    "sink_shop": "🛒 Магазины, кирки, GPU, зелья", "sink_luxury": "💎 Роскошь", "sink_biz_buy": "🏢 Покупка/улучшение бизнесов",
    "sink_case": "📦 Цена кейсов", "sink_lottery_cut": "🎟 Комиссия лотереи", "sink_duel_fee": "⚔️ Комиссия дуэлей", "sink_clan_create": "🏰 Создание кланов", "sink_admin_take": "🛠 Изъято админом",
}


def flow_sums(days: int) -> dict:
    since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - (days - 1) * 86400))
    return {r["key"]: r["amount"] for r in db.execute(
        "SELECT key, SUM(amount) amount FROM econ_flow WHERE day>=? GROUP BY key", (since,)).fetchall()}


def sources_page_text() -> str:
    now = int(time.time())
    L = ["💧 <b>ИСТОЧНИКИ И СТОКИ ДЕНЕГ</b>",
         "<i>Источник — деньги, которых раньше не было (печатаются). Сток — деньги, которые исчезают из игры.</i>"]
    totals = {}
    for days, title in ((1, "Сегодня (сутки UTC)"), (7, "7 дней")):
        f = flow_sums(days)
        src = {k: v for k, v in f.items() if k in FLOW_LABELS}
        snk = {k: v for k, v in f.items() if k in SINK_LABELS}
        ts, tk = sum(src.values()), sum(snk.values())
        totals[days] = (ts, tk)
        L += ["", f"<b>{title}</b>", f"➕ Печатается: <b>{fmt_short(ts)}</b> · ➖ Сгорает: <b>{fmt_short(tk)}</b> · итог "
              f"<b>{'+' if ts >= tk else '−'}{fmt_short(abs(ts - tk))}</b>"]
        for k, v in sorted(src.items(), key=lambda kv: -kv[1])[:6]:
            L.append(f"  ➕ {FLOW_LABELS[k]}: {fmt_short(v)} ({v / ts * 100:.0f}%)")
        for k, v in sorted(snk.items(), key=lambda kv: -kv[1])[:6]:
            L.append(f"  ➖ {SINK_LABELS[k]}: {fmt_short(v)} ({v / tk * 100:.0f}%)")
        if days == 7:
            led = econ_ledger(now - 7 * 86400)
            L.append(f"  ❓ По журналу чистое изменение: {'+' if led['i'] >= led['o'] else '−'}{fmt_short(abs(led['i'] - led['o']))} "
                     f"(казино, ограбления, переводы и бонусы здесь не раскладываются)")
    ts, tk = totals[7]
    L += ["", "<b>Вывод</b>"]
    if ts == 0:
        L.append("Данных пока мало — учёт ведётся с этого обновления.")
    else:
        ratio = tk / ts
        if ratio < 0.3:
            L.append(f"⚠️ Сгорает лишь {ratio * 100:.0f}% от напечатанного — деньги копятся, будет инфляция. Поднимите налоги (/tax) или добавьте стоки.")
        elif ratio < 0.6:
            L.append(f"🟡 Сгорает {ratio * 100:.0f}% напечатанного — экономика растёт, но умеренно.")
        else:
            L.append(f"✅ Сгорает {ratio * 100:.0f}% напечатанного — экономика сбалансирована.")
        top_k, top_v = max(((k, v) for k, v in flow_sums(7).items() if k in FLOW_LABELS), key=lambda kv: kv[1])
        L.append(f"Главный источник: {FLOW_LABELS[top_k]} — {top_v / ts * 100:.0f}% всей эмиссии.")
    return "\n".join(L)


def dist_page_text(people: dict, supply: int) -> str:
    worths = sorted((v["worth"] for v in people.values()), reverse=True)
    n = len(worths)
    if not n:
        return "📈 Игроков пока нет."
    asc = worths[::-1]
    pc = lambda q: asc[min(n - 1, int(n * q))]
    total = sum(worths) or 1
    share = lambda k: sum(worths[:max(1, k)]) / total * 100
    buckets = [("до 1 тыс", 0, 10**3), ("1–10 тыс", 10**3, 10**4), ("10–100 тыс", 10**4, 10**5), ("100 тыс–1 млн", 10**5, 10**6),
               ("1–10 млн", 10**6, 10**7), ("10–100 млн", 10**7, 10**8), ("100 млн+", 10**8, 10**30)]
    L = ["📈 <b>РАСПРЕДЕЛЕНИЕ КАПИТАЛА</b>", f"Игроков: {n} · Джини {gini_of(worths):.2f}", "",
         f"Нижние 10%: до {fmt_short(pc(0.10))} · медиана: {fmt_short(pc(0.50))}",
         f"Верхние 25%: от {fmt_short(pc(0.75))} · 10%: от {fmt_short(pc(0.90))} · 1%: от {fmt_short(pc(0.99))}",
         f"Доля топ-1: {share(1):.0f}% · топ-10%: {share(max(1, n // 10)):.0f}% · топ-50%: {share(max(1, n // 2)):.0f}%", "",
         "<b>Сколько игроков в каждой группе</b>"]
    for name, lo, hi in buckets:
        c = sum(1 for w in worths if lo <= w < hi)
        L.append(f"{name:<14} {'█' * round(c / n * 20):<20} {c} ({c / n * 100:.0f}%)".replace("  ", " \u00a0"))
    L.append("\n<i>Капитал = наличные + вклады + BTC + цена бизнесов.</i>")
    return "\n".join(L)


def tax_page_text() -> str:
    L = ["🧾 <b>НАЛОГИ</b>", "Налог удерживается автоматически и уходит в призовой фонд лотереи (/lottery). Кнопки меняют процент на лету; максимум "
         f"{TAX_MAX}%. Команда: <code>/tax вид процент</code> (виды: {', '.join(TAX_KINDS)}).", ""]
    f = flow_sums(7)
    for kind, (title, default) in TAX_KINDS.items():
        L.append(f"{title}: <b>{tax_pct(kind)}%</b> (по умолчанию {default}%) · собрано за 7 дн.: {fmt_short(f.get('tax_' + kind, 0))}")
    L += ["", smart_tax_text()]
    return "\n".join(L)


def econ_kbd(uid: int, page: str):
    pages = [("overview", "📊 Обзор"), ("rich", "💎 Богачи"), ("flow", "🔁 Потоки"),
             ("sources", "💧 Источники"), ("dist", "📈 Распределение"), ("tax", "🧾 Налоги"), ("clans", "🏰 Кланы")]
    row = [((f"• {t}" if k == page else t), f"ec:{uid}:{k}") for k, t in pages]
    rows = [row[:3], row[3:6], row[6:]]
    if page == "tax":
        rows.append([(f"🤖 Умные налоги: {'ВКЛ ✅' if smart_tax_on() else 'ВЫКЛ'}", f"tx:{uid}:smart:0"), ("🔄 Подстроить сейчас", f"tx:{uid}:smartnow:0")])
        for kind, (title, _) in TAX_KINDS.items():
            rows.append([(f"{title.split()[0]} {tax_pct(kind)}%", f"tx:{uid}:{kind}:0")] +
                        [(lbl, f"tx:{uid}:{kind}:{d}") for lbl, d in (("−5", -5), ("−1", -1), ("+1", 1), ("+5", 5))])
    return kbd(rows)


def econ_page(page: str):
    now = int(time.time())
    people, treasury = econ_snapshot()
    worths = [v["worth"] for v in people.values()]
    wealth = sum(worths)
    supply = wealth + treasury
    n = len(people)
    ranked = sorted(people.items(), key=lambda kv: kv[1]["worth"], reverse=True)
    pct = lambda x: f"{(x / supply * 100) if supply else 0:.1f}%"
    if page == "rich":
        L = [f"💎 <b>БОГАЧИ · топ по капиталу</b> (всего {fmt_short(supply)})", "<i>капитал = наличные + вклады + BTC + стоимость бизнесов</i>", ""]
        for i, (uid_, v) in enumerate(ranked[:20], 1):
            share = (v["worth"] / supply * 100) if supply else 0
            flag = " ⚠️" if share >= 25 else ""
            L.append(f"{i}. {html.escape(v['name'])} — <b>{fmt_short(v['worth'])}</b> ({share:.1f}%){flag}\n"
                     f"   💵{fmt_short(v['cash'])} 🏦{fmt_short(v['dep'])} ₿{fmt_short(v['btc'])} 🏢{fmt_short(v['biz'])}")
        return "\n".join(L)
    if page == "flow":
        d1 = econ_ledger(now - 86400)
        gain = db.execute("""SELECT u.name, SUM(l.delta) d FROM money_ledger l JOIN users u ON u.id=l.user_id
                             WHERE l.created>=? GROUP BY l.user_id ORDER BY d DESC LIMIT 7""", (now - 86400,)).fetchall()
        loss = db.execute("""SELECT u.name, SUM(l.delta) d FROM money_ledger l JOIN users u ON u.id=l.user_id
                             WHERE l.created>=? GROUP BY l.user_id ORDER BY d ASC LIMIT 5""", (now - 86400,)).fetchall()
        big = db.execute("""SELECT u.name, l.delta, l.created FROM money_ledger l JOIN users u ON u.id=l.user_id
                            WHERE l.created>=? ORDER BY ABS(l.delta) DESC LIMIT 6""", (now - 86400,)).fetchall()
        L = [f"🔁 <b>ПОТОКИ ЗА 24 ЧАСА</b>",
             f"Пришло: +{fmt_short(d1['i'])} · ушло: −{fmt_short(d1['o'])} · операций: {d1['n']}", "",
             "<b>📈 Больше всех заработали</b>"]
        L += [f"{i}. {html.escape(r['name'])} +{fmt_short(r['d'])}" for i, r in enumerate(gain, 1) if r["d"] > 0] or ["—"]
        L += ["", "<b>📉 Больше всех потеряли</b>"]
        L += [f"{i}. {html.escape(r['name'])} −{fmt_short(abs(r['d']))}" for i, r in enumerate(loss, 1) if r["d"] < 0] or ["—"]
        L += ["", "<b>💥 Самые крупные разовые операции</b>"]
        L += [f"{html.escape(r['name'])}: {'+' if r['delta'] > 0 else '−'}{fmt_short(abs(r['delta']))} · {fmt_date(r['created'])[13:18]}" for r in big] or ["—"]
        L.append("\n<i>Переводы и ограбления входят и в «пришло», и в «ушло». Журнал не знает источник (работа/шахта/кейс), только сумму.</i>")
        return "\n".join(L)
    if page == "tax":
        return tax_page_text()
    if page == "sources":
        return sources_page_text()
    if page == "dist":
        return dist_page_text(people, supply)
    if page == "clans":
        rows = db.execute("""SELECT c.name,c.level,c.treasury,c.bonus_paid,c.wins,COUNT(m.user_id) mem FROM clans c
                             LEFT JOIN clan_members m ON m.clan_id=c.id GROUP BY c.id ORDER BY c.treasury DESC LIMIT 15""").fetchall()
        stakes = db.execute("SELECT COALESCE(SUM(stake_a+stake_b),0) n FROM clan_wars WHERE status IN ('pending','active')").fetchone()["n"]
        L = [f"🏰 <b>КЛАНЫ</b> · в казнах {fmt_short(treasury)} ({pct(treasury)} всех денег)",
             f"⚔️ Заморожено в ставках войн: {fmt_short(stakes)}", ""]
        L += [f"{i}. {html.escape(r['name'])} ур.{r['level']} · 👥{r['mem']} · 🏦{fmt_short(r['treasury'])} · доплат {fmt_short(r['bonus_paid'])} · 🏆{r['wins']}"
              for i, r in enumerate(rows, 1)] or ["Кланов нет."]
        return "\n".join(L)
    # overview
    sorted_w = sorted(worths, reverse=True)
    top1 = sorted_w[0] if sorted_w else 0
    top10 = sum(sorted_w[:10])
    median = sorted_w[len(sorted_w) // 2] if sorted_w else 0
    cash = sum(v["cash"] for v in people.values())
    dep = sum(v["dep"] for v in people.values())
    btcv = sum(v["btc"] for v in people.values())
    biz = sum(v["biz"] for v in people.values())
    g = gini_of(worths)
    d1 = econ_ledger(now - 86400)
    h1 = econ_ledger(now - 3600)
    net24 = d1["i"] - d1["o"]
    big_op = db.execute("SELECT MAX(ABS(delta)) m FROM money_ledger WHERE created>=?", (now - 86400,)).fetchone()["m"] or 0
    neg = db.execute("SELECT COUNT(*) n FROM users WHERE balance<0").fetchone()["n"]
    dep_profit = int(db.execute("SELECT COALESCE(SUM(amount*rate),0) n FROM bank_deposits WHERE claimed=0").fetchone()["n"])
    flags = []
    if supply and top1 / supply > 0.25:
        flags.append(f"Один игрок держит {top1 / supply * 100:.0f}% всех денег")
    if supply and top10 / supply > 0.7:
        flags.append(f"Топ-10 игроков держат {top10 / supply * 100:.0f}% всех денег")
    if g > 0.85 and n >= 5:
        flags.append(f"Очень высокое неравенство (Джини {g:.2f})")
    if supply and net24 > supply * 0.10:
        flags.append(f"За сутки денег стало больше на {net24 / supply * 100:.0f}% — похоже на «печать» денег")
    if supply and big_op > supply * 0.05:
        flags.append(f"Была разовая операция на {fmt_short(big_op)} (>5% всех денег)")
    if neg:
        flags.append(f"Игроков с отрицательным балансом: {neg}")
    if dep_profit > cash * 0.5 and cash > 0:
        flags.append(f"Банк должен выплатить прибыли {fmt_short(dep_profit)} — это больше половины наличных")
    L = [
        "📊 <b>ЭКОНОМИКА · обзор</b>",
        f"👥 Игроков: {n} · всего денег (с казнами): <b>{fmt_short(supply)}</b>",
        "",
        "<b>Структура</b>",
        f"💵 Наличные: {fmt_short(cash)} ({pct(cash)})",
        f"🏦 Вклады: {fmt_short(dep)} ({pct(dep)}) · будущая прибыль банка {fmt_short(dep_profit)}",
        f"🏢 Бизнесы (цена покупки): {fmt_short(biz)} ({pct(biz)})",
        f"₿ BTC: {fmt_short(btcv)} ({pct(btcv)})",
        f"🏰 Казны кланов: {fmt_short(treasury)} ({pct(treasury)})",
        "",
        "<b>Неравенство</b>",
        f"Джини: {g:.2f} (0 — поровну, 1 — всё у одного)",
        f"Медиана капитала: {fmt_short(median)}",
        f"Топ-1: {pct(top1)} · топ-10: {pct(top10)}",
        "",
        "<b>Поток денег</b>",
        f"За час: +{fmt_short(h1['i'])} / −{fmt_short(h1['o'])}",
        f"За 24ч: +{fmt_short(d1['i'])} / −{fmt_short(d1['o'])} · чистый {'+' if net24 >= 0 else '−'}{fmt_short(abs(net24))}",
        "",
        "<b>⚠️ Проблемы</b>",
    ]
    L += [f"• {f}" for f in flags] or ["✅ явных перекосов нет"]
    return "\n".join(L)


@command("economy", "экономика", "econ")
async def cmd_economy(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    await m.reply(econ_page("overview"), reply_markup=econ_kbd(u["id"], "overview"))


@command("tax", "taxes", "налог", "налоги")
async def cmd_tax(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    if len(args) >= 2:
        key = args[0].lower().lstrip("/")
        aliases = {"зарплата": "work", "работа": "work", "руда": "ore", "бизнес": "biz", "банк": "bank", "вклады": "bank", "переводы": "transfer", "перевод": "transfer", "роскошь": "luxury", "рыба": "fish", "рыбалка": "fish"}
        key = aliases.get(key, key)
        raw = args[1].replace("%", "").replace(",", ".")
        try:
            pct = float(raw)
        except ValueError:
            pct = None
        if pct is None or pct < 0 or pct > TAX_MAX:
            await m.reply(f"Процент — число от 0 до {TAX_MAX}. Пример: <code>/tax work 5</code>")
            return
        if key == "all" or key == "все":
            for k in TAX_KINDS:
                set_tax(k, round(pct))
            await m.reply(f"✅ Все налоги: {round(pct)}%")
            return
        if key not in TAX_KINDS:
            await m.reply(f"Такого налога нет. Виды: {', '.join(TAX_KINDS)}, all")
            return
        new = set_tax(key, round(pct))
        await m.reply(f"✅ {TAX_KINDS[key][0]}: теперь {new}%")
        return
    await m.reply(econ_page("tax"), reply_markup=econ_kbd(u["id"], "tax"))


async def cb_tax(c: CallbackQuery, p: list):
    uid, kind, delta = int(p[0]), p[1], int(p[2])
    if not await owner_check(c, uid):
        return
    if uid in ADMIN_IDS and kind in ("smart", "smartnow"):
        if kind == "smart":
            set_setting("smart_tax", "0" if smart_tax_on() else "1")
        smart_tax_adjust(force=True)
        await safe_edit(c.message, econ_page("tax"), econ_kbd(uid, "tax"))
        await safe_answer(c, "Умные налоги включены" if smart_tax_on() else "Умные налоги выключены")
        return
    if uid not in ADMIN_IDS or kind not in TAX_KINDS:
        await safe_answer(c, "Только для админов", True)
        return
    set_tax(kind, tax_pct(kind) + delta)
    await safe_edit(c.message, econ_page("tax"), econ_kbd(uid, "tax"))
    await safe_answer(c)


@command("rich", "богач")
async def cmd_rich(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    await m.reply(econ_page("rich"), reply_markup=econ_kbd(u["id"], "rich"))


async def cb_econ(c: CallbackQuery, p: list):
    uid, page = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if uid not in ADMIN_IDS:
        await safe_answer(c, "Только для админов", True)
        return
    await safe_edit(c.message, econ_page(page), econ_kbd(uid, page))
    await safe_answer(c)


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
    cur = db.execute(
        "UPDATE users SET balance=balance+?, last_bonus=?, streak=? WHERE id=? AND last_bonus<=?",
        (amount, now, streak, u["id"], now - BONUS_COOLDOWN),
    )
    db.commit()
    if not cur.rowcount:
        return False, "🎁 Бонус уже получен."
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
        econ_add("promo", row["reward"])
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

# Тексты кнопок нижней клавиатуры (срабатывают всегда) ...
MENU_BUTTONS = {
    "🎄 ёлка желаний": "daily", "📋 задания": "daily", "🕹 аркада": "arcade",
    "👤 профиль": "balance",
    "💰 заработок": "earn_menu",
    "🛍 магазин": "store_menu",
    "🏢 бизнесы": "business",
    "🏦 банк": "bank",
    "🏰 кланы": "clans",
    "🎰 игры": "games",
    "🎁 бонус": "bonus",
    "🏆 топ": "top",
    "❓ помощь": "help",
    "🎟 промокоды": "promo_menu",
    "⬅️ главное меню": "menu",
    "🎣 рыбалка": "fish",
    "💼 работа": "work",
    "⛏ шахта": "mine",
    "🏭 фабрика": "factory",
    "₿ майнинг": "crypto",
    "₿ биткоины": "crypto",
    "📦 кейсы": "cases",
    "🎭 классы": "classes",
    "🔫 оружие": "weapons",
    "🔫 оружейная": "weapons",
    "🛒 магазин товаров": "shop",
    "💎 роскошь": "имущество",
    "🍸 бар": "bar",
    "ℹ️ о проекте": "about",
}


def _norm_btn(t: str) -> str:
    """Убирает невидимые символы эмодзи (U+FE0F и т.п.), лишние пробелы, приводит к нижнему регистру."""
    for ch in ("\ufe0f", "\ufe0e", "\u200d", "\u200b", "\xa0"):
        t = t.replace(ch, " " if ch == "\xa0" else "")
    return " ".join(t.split()).lower()


def _strip_lead(t: str) -> str:
    return re.sub(r"^[^\w]+", "", t).strip()


def menu_button_cmd(text: str):
    """Нажатие кнопки нижней клавиатуры → имя команды. Работает, даже если Telegram прислал эмодзи в другом виде."""
    n = _norm_btn(text)
    if not n:
        return None
    hit = MENU_NORM.get(n)
    if hit:
        return hit
    if not (n[0].isalnum() or n[0] == "/"):      # текст начинается с эмодзи → сравниваем только слова
        return MENU_TEXT_ONLY.get(_strip_lead(n))
    return None


# ... и фразы из нескольких слов — только когда команды без «/» разрешены (PLAIN_COMMANDS).
MENU_NORM = {_norm_btn(k): v for k, v in MENU_BUTTONS.items()}
MENU_TEXT_ONLY = {_strip_lead(_norm_btn(k)): v for k, v in MENU_BUTTONS.items()}
PLAIN_ALIASES = {
    "новый год": "daily", "ёлка желаний": "daily", "новогодний кейс": "cases",
    "мой профиль": "balance", "мой бизнес": "business",
    "биткоин": "crypto", "биткоины": "crypto", "биткойн": "crypto", "биткойны": "crypto",
    "btc": "crypto", "дать": "pay", "копать": "mine", "банк": "bank", "вклады": "bank", "кланы": "clans", "клан": "clan", "война": "war", "войны": "war",
    "инвентарь": "inventory", "фабрика": "factory", "заказы": "factory", "промо": "promo", "о проекте": "about",
    "имущество": "имущество", "роскошь": "имущество",
}


def main_keyboard() -> ReplyKeyboardMarkup:
    """Компактное главное меню: тематические вкладки вместо длинного списка."""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=daily_label()), KeyboardButton(text="🕹 Аркада")],
            [KeyboardButton(text="👤 Профиль"), KeyboardButton(text="💰 Заработок"), KeyboardButton(text="🛍 Магазин")],
            [KeyboardButton(text="🏢 Бизнесы"), KeyboardButton(text="🏦 Банк"), KeyboardButton(text="🏰 Кланы")],
            [KeyboardButton(text="🎰 Игры"), KeyboardButton(text="🎁 Бонус"), KeyboardButton(text="🏆 Топ")],
            [KeyboardButton(text="🎟 Промокоды"), KeyboardButton(text="❓ Помощь")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def earn_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="💼 Работа"), KeyboardButton(text="⛏ Шахта")],
            [KeyboardButton(text="🏭 Фабрика"), KeyboardButton(text="₿ Майнинг")],
            [KeyboardButton(text="🎣 Рыбалка"), KeyboardButton(text=daily_label())],
            [KeyboardButton(text="⬅️ Главное меню")],
        ], resize_keyboard=True, is_persistent=True,
    )


def store_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛒 Магазин товаров"), KeyboardButton(text="🔫 Оружие")],
            [KeyboardButton(text="💎 Роскошь"), KeyboardButton(text="📦 Кейсы")],
            [KeyboardButton(text="🍸 Бар")],
            [KeyboardButton(text="⬅️ Главное меню")],
        ], resize_keyboard=True, is_persistent=True,
    )

HELP_SECTIONS = [
    ("start", "🚀 Начало"), ("earn", "💰 Заработок"), ("shop", "🛍 Магазин"), ("bizbank", "🏢 Бизнес и банк"),
    ("clan", "🏰 Кланы"), ("games", "🎰 Игры"), ("rob", "🥷 Ограбления"), ("cmds", "📜 Команды"),
]


def help_text(key: str) -> str:
    jobs_top = JOBS[-1]
    if key == "earn":
        return (
            "💰 <b>ЗАРАБОТОК</b>\n\n"
            f"🎣 /fish — {len(FISH_SPECIES)} видов в коллекции. Для редких нужны и удочка, и наживка. Первый набор бесплатный.\n\n"
            f"💼 <b>Работа</b> — жмёте профессию и получаете оплату. Пауза между сменами {WORK_COOLDOWN} с, "
            f"за смену +{WORK_XP} XP. Новые профессии открываются с ростом уровня (до {MAX_LEVEL}), "
            f"высшая — {jobs_top[1]} ({fmt(jobs_top[3][0])}–{fmt(jobs_top[3][1])} за смену).\n\n"
            f"⛏ <b>Шахта</b> — копаете руду (камень → алмаз). Энергия ⚡ до {MINE_ENERGY_MAX}, 1 палочка восстанавливается за "
            f"{MINE_ENERGY_REGEN_SEC // 60} мин, энергетик ({fmt(ENERGY_DRINK_COST)}) заполняет всё сразу. "
            f"Кирка улучшается до 8 уровня: больше добыча и выше шанс редкой руды (редкая руда открывается с уровнем шахтёра). За копание +100 XP. Руду можно продать на рынке.\n\n"
            "🏭 <b>Фабрика</b> — ежедневные заказы на ресурсы из шахты. Сдача заказа выгоднее продажи руды на 45%.\n\n"
            "₿ <b>Майнинг</b> — видеокарты (до 5 шт.) добывают BTC, одна окупается примерно за "
            f"{GPU_PAYBACK_HOURS} ч. Курс меняется каждые {BTC_UPDATE_SEC // 60} мин: BTC можно покупать и продавать.\n\n"
            f"🎁 <b>Бонус</b> раз в 24 часа, растёт с серией дней (до 7). 🤝 <b>Пособие</b> — {fmt(AID_AMOUNT)} 💰, если у вас меньше "
            f"{AID_THRESHOLD}, раз в {AID_COOLDOWN // 60} мин (/aid)."
        )
    if key == "shop":
        return (
            "🛍 <b>МАГАЗИН</b>\n\n"
            f"🛒 <b>Магазин</b> — зелья на 15 минут: ⭐ x2 опыта ({fmt(XP_POTION_COST)}) и 💰 x2 денег ({fmt(MONEY_POTION_COST)}). "
            "Пока зелье действует, купить такое же ещё раз нельзя.\n\n"
            f"🔫 <b>Оружие</b> — {len(WEAPONS) - 1} уровней: " + ", ".join(f"{w[1]} {fmt_short(w[2])}" for w in WEAPONS[1:]) +
            ". Нужно для ограбления игроков (см. раздел «Ограбления»).\n\n"
            "💎 <b>Роскошь</b> — телефоны, дома, машины, вертолёты и яхты от "
            f"{fmt_short(min(x[3] for x in LUXURY_ITEMS))} до {fmt_short(max(x[3] for x in LUXURY_ITEMS))}. "
            "Каждый предмет покупается один раз, коллекция видна в профиле (/имущество).\n\n"
            "🍸 <b>Бар</b> — пиво, виски, шампанское и вино за миллион. Можно поговорить с барменом Максом: он отвечает на любые вопросы коротко и ясно, а по просьбе расскажет историю или анекдот. /bar\n\n"
            "📦 <b>Кейсы</b> — " + ", ".join(f"{v[0]} {fmt_short(v[1])}" for v in available_cases().values()) +
            f". Выпадают деньги или рейтинг; 1 ед. рейтинга продаётся за {fmt(RATING_SELL_PRICE)} 💰."
        )
    if key == "bizbank":
        return (
            "🏢 <b>БИЗНЕС И БАНК</b>\n\n"
            f"🏢 <b>Бизнесы</b> — от {BUSINESSES[0][1]} ({fmt_short(BUSINESSES[0][2])}) до {BUSINESSES[-1][1]} ({fmt_short(BUSINESSES[-1][2])}). "
            f"Приносят доход каждый час, улучшаются до {MAX_BIZ_LEVEL} уровня. Доход копится до {BIZ_BASE_HOURS} ч, "
            f"с менеджером — до {BIZ_MANAGER_HOURS} ч. Забирайте кнопкой или /collect. "
            f"Налог {tax_pct('biz')}% удерживается при сборе.\n\n"
            "🏦 <b>Банк</b> — вклад на 1 час: " + bank_terms_text() + f". Всего во вкладах не больше {fmt(BANK_MAX_TOTAL)}. "
            "Откройте банк и просто введите сумму или напишите <code>/deposit сумма</code>. Забрать можно через час (налог с прибыли показан в банке).\n\n"
            f"🎭 <b>Классы</b> (/classes) — бонусы: Работяга +5% к работе, Шахтёр +20% опыта в шахте, Предприниматель +10% к бизнесу, "
            f"Счастливчик +10% из кейсов. Смена класса стоит {fmt(CLASS_CHANGE_COST)}.\n\n"
            "🏆 /top — богатейшие игроки. 🎟 /promo КОД — промокод. 💸 /pay сумма (ответом на сообщение) — перевод."
        )
    if key == "clan":
        lv = " · ".join(f"ур.{l}: {CLAN_MEMBER_LIMIT[l]} мест, +{int(CLAN_WORK_BONUS[l] * 100)}%" for l in range(1, CLAN_MAX_LEVEL + 1))
        up = " → ".join(f"{fmt_short(CLAN_UPGRADE_COST[l])}" for l in range(2, CLAN_MAX_LEVEL + 1))
        return (
            "🏰 <b>КЛАНЫ И ВОЙНЫ</b>\n\n"
            f"Создать клан: <code>/clan create Название</code> — {fmt(CLAN_CREATE_COST)} 💰. Роли: основатель, заместитель, участник.\n\n"
            "➕ <b>Приглашение:</b> ответьте на сообщение игрока словами «пригласить в клан» — ему придёт вопрос с кнопками Да/Нет "
            "(можно и <code>/clan invite ID</code>). Приглашать может основатель и заместитель.\n\n"
            f"🏦 <b>Казна</b> пополняется взносами участников (кнопки +10к/+100к/+1кк или <code>/clan deposit сумма</code>). "
            f"На неё улучшают клан ({up}) и делают ставки на войны. Основатель может вывести деньги с комиссией {int(CLAN_WITHDRAW_FEE * 100)}%. "
            "Журнал операций: /clan log.\n"
            f"💼 <b>Доплата</b> — клан добавляет участникам процент к оплате смены из казны (если деньги есть); основатель включает и выключает её: /clan bonus.\n"
            f"Уровни: {lv}.\n\n"
            f"⚔️ <b>Клубные войны</b> — основатель вызывает другой клан, соперник принимает. Каждая сторона ставит {fmt(CLAN_WAR_STAKE)} из казны. "
            f"Война идёт 24 часа: 💼 работа +{CLAN_POINTS['work']}, ⛏ шахта +{CLAN_POINTS['mine']}, 🥷 успешное ограбление +{CLAN_POINTS['robbery']} очков. "
            f"Побеждает клан с большим счётом и забирает банк ставок (−{int(CLAN_WAR_FEE * 100)}%) и всю казну проигравшего клана. Ничья — ставки возвращаются. "
            "Вызов без ответа сутки — сгорает, ставка возвращается.\n\n"
            "Остальное: /clan list, /clan join, /clan leave, /clan kick, /clan promote, /clan disband, /war status."
        )
    if key == "games":
        return (
            "🎰 <b>ИГРЫ</b>\n\n🕹 /arcade — примеры и поиск предметов без ставок.\n"
            f"Минимальная ставка {MIN_BET}. Ставку можно писать так: 500, 2к, 1,5к, 1кк, 1ккк, 1кккк, все. Можно писать и k.\n\n"
            "🪙 <code>/coin 1к орёл</code> · ✂️ <code>/rps 500 бумага</code>. Без суммы — тренировка.\n"
            "🎰 <code>/casino ставка</code> — слоты.\n"
            "🎡 <code>/roulette ставка красное|чёрное|0-36</code> — рулетка.\n"
            f"🎲 <code>/allin</code> — всё или ничего: шанс {int(ALLIN_WIN_CHANCE * 100)}%, выигрыш x2 (от {ALLIN_MIN_BALANCE} 💰).\n"
            f"⚔️ <code>/duel ставка</code> (ответом на сообщение соперника) — дуэль, победитель забирает банк, комиссия {int(DUEL_FEE * 100)}%. "
            f"На ответ даётся {DUEL_TTL // 60} мин.\n\n"
            "Меню игр с кнопками: /games."
        )
    if key == "rob":
        return (
            "🥷 <b>ОГРАБЛЕНИЯ</b>\n\n"
            "Ответьте на сообщение игрока словом «ограбить» (или /rob). Нужно оружие из магазина.\n\n"
            f"• Шанс {ROB_BASE_CHANCE}% при равном оружии, +{ROB_STEP_CHANCE}% за каждый уровень преимущества, максимум {ROB_MAX_CHANCE}%.\n"
            "• Если у жертвы оружие лучше — ограбить нельзя.\n"
            f"• Берётся 8–15% денег жертвы (но не больше лимита по вашему оружию). У жертвы должно быть от {fmt(ROB_MIN_TARGET)} 💰.\n"
            f"• Пауза между ограблениями {ROB_COOLDOWN // 60} мин. После удачного ограбления жертву {ROB_SHIELD // 60} мин никто не трогает.\n"
            "• При провале вы платите жертве штраф (5% ваших денег, максимум 10 000).\n"
            f"• В клубной войне удачное ограбление даёт клану +{CLAN_POINTS['robbery']} очков."
        )
    if key == "cmds":
        return (
            "📜 <b>ВСЕ КОМАНДЫ</b>\n\n"
            "Команды работают и без «/»: «баланс», «работа», «шахта», «копать», «казино 500», «открыть кейс редкий», «курс биткоина», "
            "«купить биткоин 0.01», «продать биткоин», «энергетик», «улучшить кирку», «продать руду», «сменить класс шахтёр», "
            "«купить оружие», «имущество», «собрать доход», «дать 500» (ответом), «ограбить» (ответом), «пригласить в клан» (ответом).\n\n"
            "/balance — профиль · /work · /mine · /factory · /crypto · /bonus · /aid\n"
            "/shop · /weapons · /имущество · /cases · /classes · /bar · «бармен привет»\n"
            "/business · /collect · /bank · /deposit\n"
            "/clan · /war · /games · /casino · /roulette · /allin · /duel\n"
            "/pay · /top · /promo · /promocodes · /menu · /id · /help"
        )
    if key == "admin":
        return (
            "🛠 <b>АДМИН</b>\n\n"
            "/promo_add КОД СУММА [АКТИВАЦИЙ=1, 0 — без лимита] [ЧАСОВ] — создать промокод (или кнопка в меню промокодов)\n"
            "/promo_del КОД · /promo_list\n"
            "/give [сумма] — выдать деньги себе или ответом на сообщение\n"
            "/take [сумма|все] — забрать деньги (ответом на сообщение или + ID игрока)\n"
            "/bizwipe — обнулить бизнесы игрока (ответом на сообщение или + ID)\n"
            "/backup — сохранить копию базы сейчас\n"
            "/money_stats — сводка по деньгам\n"
            "/economy — разбор экономики: структура, неравенство (Джини), потоки, кланы, список проблем\n"
            "/rich — топ-20 по общему капиталу с долей от всех денег\n"
            "/aitest — настоящий тестовый запрос к DeepSeek: работает ИИ или нет и почему\n"
            "/aibot — бот-фармила: статус, on/off, speed 1-10, rob on/off, chat on/off\n"
            "/tax — налоги; кнопка «🤖 Умные налоги» подстраивает их сама"
        )
    return (
        ("🎄 <b>С Новым годом!</b>\nДо 15 января · ёлочный базар и новогодний кейс.\n" if winter() else "🎮 <b>ИГРОВОЙ БОТ</b>\n") +
        "🎁 /daily — задания и бесплатный кейс · /arcade — игры без ставок.\n"
        "💸 1к = 1 000 · 1кк = миллион · 1ккк = миллиард · 1кккк = триллион.\n\n"
        f"Вы стартуете с {fmt(START_BALANCE)} 💰. Зарабатывайте, вкладывайте, воюйте кланами и становитесь богатейшим.\n\n"
        "<b>Как начать:</b>\n"
        "1. «💰 Заработок» → 💼 Работа: жмите профессию и получайте деньги и опыт.\n"
        "2. Растёт уровень — открываются новые профессии, растёт оплата.\n"
        "3. Копите на бизнес, вклад, оружие или клан.\n"
        "4. Каждый день забирайте 🎁 бонус.\n\n"
        "<b>Кнопки внизу</b> — быстрый доступ: «Заработок» (работа, шахта, фабрика, майнинг) и «Магазин» (магазин, оружие, роскошь, кейсы). "
        "Вернуться — «⬅️ Главное меню». Если кнопок нет — /menu.\n"
        "Профиль и инлайн-меню — /balance.\n\n"
        "Все разделы справки — /help."
    )


def help_markup(uid: int, current: str = "start", admin: bool = False):
    rows = chunk([((f"• {t}" if k == current else t), f"help:{uid}:{k}") for k, t in HELP_SECTIONS], 2)
    if admin:
        rows.append([(("• 🛠 Админ" if current == "admin" else "🛠 Админ"), f"help:{uid}:admin")])
    return kbd(rows + nav_rows(uid))


async def cb_help(c: CallbackQuery, p: list):
    uid, key = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    admin = uid in ADMIN_IDS
    if key == "admin" and not admin:
        await safe_answer(c, "Только для админов", True)
        return
    await safe_edit(c.message, help_text(key), help_markup(uid, key, admin))
    await safe_answer(c)


ADMIN_HELP = """

🛠 <b>Админ</b>
/promo_add КОД СУММА [АКТИВАЦИЙ=1, 0 — без лимита] [ЧАСОВ] — или кнопка «➕ Создать промокод» в меню промокодов
/promo_del КОД
/promo_list
/backup — сохранить копию базы прямо сейчас
/give [сумма] — выдать себе или ответом на сообщение
/take [сумма|все] — забрать деньги у игрока (ответом или + ID)
/bizwipe — обнулить бизнесы игрока (ответом или + ID)
/money_stats — сводка по деньгам
/economy — разбор экономики: перекосы, источники и стоки, распределение, налоги (кнопки)
/tax [вид процент] — налоги в процентах: work, ore, biz, bank, transfer, luxury, fish, all (без аргументов — кнопки)
/rich — богачи: топ по общему капиталу с долей от всех денег"""


@command("start")
async def cmd_start(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    if m.chat.type == "private":
        await m.reply(help_text("start"), reply_markup=main_keyboard())
        text, markup = profile_view(u)
        await m.answer(text, reply_markup=markup)
    else:
        await m.reply(help_text("start"), reply_markup=help_markup(uid, "start", uid in ADMIN_IDS))


@command("help", "помощь", "команды", "хелп", "справка", "команда")
async def cmd_help(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    await m.reply(help_text("start"), reply_markup=help_markup(uid, "start", uid in ADMIN_IDS))


@command("earn_menu", "заработок")
async def cmd_earn_menu(m: Message, args: list, u: sqlite3.Row):
    await m.reply(
        "💰 <b>ЗАРАБОТОК</b>\n\nВыберите способ заработка:",
        reply_markup=earn_keyboard() if m.chat.type == "private" else earn_view(u)[1],
    )


@command("store_menu", "витрина")
async def cmd_store_menu(m: Message, args: list, u: sqlite3.Row):
    await m.reply(
        "🛍 <b>МАГАЗИН</b>\n\nВыберите нужный раздел:",
        reply_markup=store_keyboard() if m.chat.type == "private" else store_view(u)[1],
    )


@command("menu", "меню", "кнопки")
async def cmd_menu(m: Message, args: list, u: sqlite3.Row):
    if m.chat.type == "private":
        await m.reply("Выберите раздел 👇", reply_markup=main_keyboard())
    text, markup = profile_view(u)
    await m.reply(text, reply_markup=markup)


@command("id")
async def cmd_id(m: Message, args: list, u: sqlite3.Row):
    await m.reply(f"Ваш Telegram ID: <code>{u['id']}</code>")


# Роскошь: предметы уникальны для аккаунта, повторно купить одну модель нельзя.
LUXURY_ITEMS = [
    ("phone_basic", "📱 Телефон", "iPhone SE", 25_000),
    ("phone_pro", "📱 Телефон", "iPhone Pro", 180_000),
    ("phone_fold", "📱 Телефон", "Galaxy Z Fold", 420_000),
    ("phone_gold", "📱 Телефон", "Vertu Signature", 1_500_000),
    ("home_flat", "🏠 Дом", "Уютная квартира", 250_000),
    ("home_house", "🏠 Дом", "Загородный дом", 2_500_000),
    ("home_villa", "🏠 Дом", "Современная вилла", 15_000_000),
    ("home_mansion", "🏠 Дом", "Особняк с бассейном", 80_000_000),
    ("car_sedan", "🚗 Машина", "Бизнес-седан", 350_000),
    ("car_sport", "🏎 Машина", "Спорткар", 3_500_000),
    ("car_lux", "🚘 Машина", "Премиум-купе", 12_000_000),
    ("car_hyper", "🏎 Машина", "Гиперкар", 75_000_000),
    ("heli_light", "🚁 Вертолёт", "Лёгкий вертолёт", 25_000_000),
    ("heli_vip", "🚁 Вертолёт", "VIP-вертолёт", 90_000_000),
    ("heli_elite", "🚁 Вертолёт", "Элитный вертолёт", 250_000_000),
    ("yacht_small", "🛥 Яхта", "Компактная яхта", 50_000_000),
    ("yacht_lux", "🛥 Яхта", "Люкс-яхта", 180_000_000),
    ("yacht_super", "🛥 Яхта", "Суперъяхта", 600_000_000),
]
LUXURY_BY_ID = {x[0]: x for x in LUXURY_ITEMS}


def luxury_owned(uid: int):
    rows = db.execute("SELECT item_id FROM luxury_assets WHERE user_id=? ORDER BY bought_at", (uid,)).fetchall()
    return [LUXURY_BY_ID[r["item_id"]] for r in rows if r["item_id"] in LUXURY_BY_ID]


LUX_TABS = [
    ("phone", "📱 Телефоны"), ("home", "🏠 Дома"), ("car", "🚗 Машины"),
    ("heli", "🚁 Вертолёты"), ("yacht", "🛥 Яхты"),
]
LUX_TAB_TITLE = dict(LUX_TABS)


def lux_tab_of(item) -> str:
    return item[0].split("_")[0]


def luxury_assets_text(uid: int, owner_name: str = None) -> str:
    owned = luxury_owned(uid)
    title = f"🏡 <b>ИМУЩЕСТВО {html.escape(owner_name) if owner_name else 'ИГРОКА'}</b>"
    if not owned:
        return title + "\n\nПока ничего нет."
    lines = [title, ""]
    for key, label in LUX_TABS:
        names = [it[2] for it in owned if lux_tab_of(it) == key]
        if names:
            lines.append(f"{label}: {', '.join(names)}")
    lines.append(f"\nВсего: <b>{len(owned)}</b> из {len(LUXURY_ITEMS)}")
    return "\n".join(lines)


def luxury_view(uid: int, notice: str = "", tab: str = ""):
    """Без tab — список вкладок; с tab — предметы одной вкладки."""
    owned_ids = {x[0] for x in luxury_owned(uid)}
    lines = ["💎 <b>МАГАЗИН РОСКОШИ</b>"]
    if notice:
        lines.extend(["", notice])
    if tab not in LUX_TAB_TITLE:
        lines.extend(["", f"💰 Баланс: <b>{fmt_money(balance_of(uid))}</b>",
                      f"🏡 Куплено: <b>{len(owned_ids)}</b> из {len(LUXURY_ITEMS)}", "", "Выберите раздел:"])
        tabs = []
        for key, label in LUX_TABS:
            items = [it for it in LUXURY_ITEMS if lux_tab_of(it) == key]
            have = sum(1 for it in items if it[0] in owned_ids)
            tabs.append((f"{label} {have}/{len(items)}", f"lux:{uid}:tab:{key}"))
        rows = chunk(tabs, 2)
        rows.append([("🏡 Моё имущество", f"lux:{uid}:mine"), ("🏠 Меню", f"nav:{uid}:profile")])
        return "\n".join(lines), kbd(rows)
    lines[0] = f"💎 <b>{LUX_TAB_TITLE[tab].upper()}</b>"
    lines.extend(["", f"💰 Баланс: <b>{fmt_money(balance_of(uid))}</b>"] + ([f"🧾 Налог на роскошь: +{tax_pct('luxury')}% к цене"] if tax_pct("luxury") else []) + [""])
    rows = []
    for it in LUXURY_ITEMS:
        if lux_tab_of(it) != tab:
            continue
        if it[0] in owned_ids:
            lines.append(f"✅ {it[2]}")
        else:
            lines.append(f"▫️ {it[2]} — {fmt_money(it[3])} 💰")
            rows.append([(f"Купить {it[2]} · {fmt_short(it[3])}", f"lux:{uid}:buy:{it[0]}")])
    if not rows:
        lines.append("\n🏆 Весь раздел куплен!")
    rows.append([("⬅️ Разделы", f"lux:{uid}:menu"), ("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(rows)


@command("имущество", "роскошь", "luxury")
async def cmd_luxury(m: Message, args: list, u: sqlite3.Row):
    text, markup = luxury_view(u["id"])
    await m.reply(text, reply_markup=markup)


def profile_view(u: sqlite3.Row, viewer_uid: int = None):
    uid = u["id"]
    lvl = level_of(u["xp"])
    now = int(time.time())
    rank = db.execute("SELECT COUNT(*)+1 AS r FROM users WHERE balance>? AND id!=?", (u["balance"], AI_UID)).fetchone()["r"]
    btc = gpu_row(uid)["btc"]
    btc_s = (f"{btc:.8f}".rstrip("0").rstrip(".") if btc > 0 else "0") + "฿"
    bank_total = db.execute("SELECT COALESCE(SUM(amount),0) AS n FROM bank_deposits WHERE user_id=? AND claimed=0", (uid,)).fetchone()["n"]
    games = u["games"] if "games" in u.keys() else 0
    status = "Админ" if uid in ADMIN_IDS else "Обычный"
    profile_title = "ваш профиль" if viewer_uid is None or viewer_uid == uid else "профиль игрока"
    lines = [
        f"{mention(uid, u['name'])}, {profile_title}:",
        f"🪪 ID: <code>{uid}</code>",
        f"🏆 Статус: {status}  ·  место #{rank}",
        f"🎭 Класс: {CLASSES.get(u['class_id'], CLASSES['nobody'])[0]}",
        f"🔫 Оружие: {weapon_of(u)[1]}",
        f"💰 Денег: <b>{fmt_money(u['balance'])}</b> 💰",
        f"🏦 В банке: {fmt_money(bank_total)} 💰",
        f"💽 Биткоины: {btc_s}",
        f"⭐ Уровень: {lvl}",
        f"🏡 Имущество: {len(luxury_owned(uid))} предметов",
    ]
    if winter():
        lines.insert(0, "🎄 <b>Зимний сезон</b> · до 15 января")
    lines.append(f"🎲 Всего сыграно игр: {games}")
    lines.extend(["", "📅 Дата регистрации:", fmt_date(u["created"])])
    if viewer_uid is not None and viewer_uid != uid:
        markup = kbd([[ ("🏡 Имущество", f"lux:{viewer_uid}:view:{uid}") ]])
    else:
        markup = kbd(menu_grid(uid) + [[("🏡 Имущество", f"lux:{uid}:mine")]])
    return "\n".join(lines), markup


@command("balance", "баланс", "б", "профиль", "profile", "деньги", "кошелёк", "кошелек", "статистика", "стата")
async def cmd_balance(m: Message, args: list, u: sqlite3.Row):
    target = m.reply_to_message.from_user if m.reply_to_message else None
    if target and not target.is_bot:
        other = db.execute("SELECT * FROM users WHERE id=?", (target.id,)).fetchone()
        if other is None:
            await m.reply("Этот игрок ещё не запускал бота.")
            return
        text, markup = profile_view(other, viewer_uid=u["id"])
        await m.reply(text, reply_markup=markup)
        return
    text, markup = profile_view(u)
    await m.reply(text, reply_markup=markup)


def about_view(u: sqlite3.Row):
    uid = u["id"]
    text = ("ℹ️ <b>О ПРОЕКТЕ</b>\n\nЭто ChillGame — экономическая игра в Telegram.\n"
            "📢 Новости и обновления: https://t.me/chillgame_new\n"
            "💬 Общий чат №1: https://t.me/besedachillgame1\n\n"
            "Следите за новостями и общайтесь с игроками!")
    return text, kbd(nav_rows(uid))


@command("about", "проект", "о_проекте")
async def cmd_about(m: Message, args: list, u: sqlite3.Row):
    text, markup = about_view(u)
    await m.reply(text, reply_markup=markup, disable_web_page_preview=True)


@command("inventory", "инвентарь", "рюкзак", "руда", "инвент")
async def cmd_inventory(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    if args and args[0].lower() in ("продать", "продатьвсе", "всё", "все"):
        refresh_market()
        inv = db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0", (uid,)).fetchall()
        total = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
        total *= potion_multiplier(uid, "money")
        if total <= 0:
            await m.reply("🎒 Инвентарь пуст — продавать нечего.")
            return
        ore_tax = take_tax("ore", total)
        db.execute("DELETE FROM ore_inventory WHERE user_id=?", (uid,))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (total - ore_tax, uid))
        db.commit()
        econ_add("ore", total)
        record_try("ore_sale", uid, total - ore_tax)
        await m.reply(f"💰 Всё продано! Получено <b>+{fmt(total - ore_tax)}</b> монет{pot_tag(uid, 'money')}." + tax_note("ore", ore_tax))
        return
    rows = db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0 ORDER BY amount DESC", (uid,)).fetchall()
    if not rows:
        await m.reply("🎒 Инвентарь пуст.\nКопайте, чтобы добывать руду.")
        return
    lines = ["🎒 <b>ВАШ ИНВЕНТАРЬ</b>"]
    for r in rows:
        ore = ORE_BY_ID.get(r["ore_id"])
        if ore: lines.append(f"{ore[1]} × <b>{r['amount']}</b> · {fmt(market_price(r['ore_id']))} 💰/шт")
    lines.append("\nПродать всё: <code>инвентарь продать все</code>")
    await m.reply("\n".join(lines))


# ───────────────────────── Фабрика и заказы ─────────────────────────
FACTORY_RECIPES = [
    ("bronze", "🔔 Бронзовые колокольчики", {"tin": 2, "copper": 4}),
    ("clock", "⏰ Кварцевые часы", {"quartz": 2, "nickel": 1}),
    ("star", "🌟 Ледяная звезда", {"platinum": 1, "sapphire": 1}),
    ("bricks", "🧱 Кирпичная партия", {"stone": 8, "coal": 3}),
    ("cables", "🔌 Электрокабели", {"copper": 5, "coal": 4}),
    ("tools", "🛠 Набор инструментов", {"iron": 4, "stone": 5}),
    ("jewelry", "💍 Ювелирная поставка", {"silver": 3, "gold": 1}),
    ("electronics", "📱 Электроника", {"copper": 4, "iron": 3, "silver": 1}),
    ("luxury", "💎 Премиальная партия", {"gold": 2, "ruby": 1}),
    ("construction", "🏗 Стройматериалы", {"stone": 12, "iron": 3, "coal": 5}),
]


def factory_daily_orders():
    day = time.strftime("%Y-%m-%d", time.gmtime())
    rng = random.Random(day + "chillgame-factory")
    starter = rng.choice([r for r in FACTORY_RECIPES if set(r[2]) <= {"stone", "coal", "copper"}])
    chosen = [starter] + rng.sample([r for r in FACTORY_RECIPES if r != starter], 3)
    return [(i, recipe) for i, recipe in enumerate(chosen)]


def factory_order_value(recipe):
    _, title, requirements = recipe
    raw_value = sum(qty * market_price(ore_id) for ore_id, qty in requirements.items())
    return max(1, int(raw_value * 1.45))  # на 45% выгоднее продажи тех же ресурсов по отдельности


def factory_view(uid: int, notice: str = ""):
    inv = {r["ore_id"]: r["amount"] for r in db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=?", (uid,)).fetchall()}
    lines = ["🏭 <b>Мастерская подарков</b> ❄️" if winter() else "🏭 <b>Заказы фабрики</b>"]
    if notice:
        lines += ["", notice]
    lines += ["", "Сдавайте руду партиями: выплата на <b>45% выше</b>, чем при продаже этих ресурсов по отдельности.", "Заказы обновляются каждый день.", ""]
    rows = []
    for idx, recipe in factory_daily_orders():
        rid, title, req = recipe
        need = []
        ready = True
        for ore_id, qty in req.items():
            ore = ORE_BY_ID[ore_id]
            have = inv.get(ore_id, 0)
            if have < qty:
                ready = False
            need.append(f"{ore[1]} {have}/{qty}")
        reward = int(factory_order_value(recipe) * potion_multiplier(uid, "money"))
        lines.append(f"<b>{idx+1}. {title}</b>")
        lines.append("  " + " · ".join(need))
        lines.append(f"  Награда: <b>{fmt(reward)} 💰</b>{pot_tag(uid, 'money')}" + (" · ✅ готово" if ready else " · ⏳ не хватает ресурсов"))
        rows.append([(f"📦 Выполнить №{idx+1}" if ready else f"🔒 Заказ №{idx+1}", f"factory:{uid}:order:{idx}:{rid}")])
    rows += [[("🎒 Инвентарь", f"nav:{uid}:mine"), ("🏠 Меню", f"nav:{uid}:profile")]]
    return "\n".join(lines), kbd(rows)


@command("factory", "фабрика", "заказы", "завод")
async def cmd_factory(m: Message, args: list, u: sqlite3.Row):
    text, markup = factory_view(u["id"])
    await m.reply(text, reply_markup=markup)


async def cb_factory(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    note = ""
    alert = False
    if action == "order":
        idx = int(p[2])
        orders = factory_daily_orders()
        if not 0 <= idx < len(orders) or len(p) < 4 or p[3] != orders[idx][1][0]:
            note, alert = "Этот заказ уже недоступен", True
        else:
            _, recipe = orders[idx]
            _, title, req = recipe
            reward = int(factory_order_value(recipe) * potion_multiplier(uid, "money"))
            with db:
                for ore_id, qty in req.items():
                    row = db.execute("SELECT amount FROM ore_inventory WHERE user_id=? AND ore_id=?", (uid, ore_id)).fetchone()
                    if not row or row["amount"] < qty:
                        note, alert = "Не хватает ресурсов. Добудьте нужную руду в шахте.", True
                        break
                if not alert:
                    for ore_id, qty in req.items():
                        db.execute("UPDATE ore_inventory SET amount=amount-? WHERE user_id=? AND ore_id=?", (qty, uid, ore_id))
                    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (reward, uid))
            if not alert:
                note = f"✅ Заказ «{title}» выполнен!\n💰 Получено: +{fmt(reward)}{pot_tag(uid, 'money')}\nЭто на 45% выгоднее продажи этой руды отдельно."
    text, markup = factory_view(uid, note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note if alert else None, alert)


@command("bonus", "бонус", "подарок", "ежедневка")
async def cmd_bonus(m: Message, args: list, u: sqlite3.Row):
    _, text = claim_bonus(u)
    await m.reply(text)


@command("aid", "пособие", "помощь_бедным", "субсидия")
async def cmd_aid(m: Message, args: list, u: sqlite3.Row):
    _, text = claim_aid(u)
    await m.reply(text)


def top_view(u: sqlite3.Row):
    rows = db.execute("SELECT id, name, balance FROM users WHERE id!=? ORDER BY balance DESC LIMIT 10", (AI_UID,)).fetchall()
    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Топ игроков</b>\n"]
    for i, r in enumerate(rows):
        icon = medals[i] if i < 3 else f"{i + 1}."
        lines.append(f"{icon} {html.escape(r['name'])} — {fmt(r['balance'])}")
    rank = db.execute("SELECT COUNT(*)+1 AS r FROM users WHERE balance>? AND id!=?", (u["balance"], AI_UID)).fetchone()["r"]
    lines.append(f"\nВаше место: #{rank} · {fmt(u['balance'])}")
    return "\n".join(lines), kbd([[("🏛 Зал славы", f"nav:{u['id']}:hall")]] + nav_rows(u["id"]))


@command("top", "топ", "богачи", "лидеры", "рейтинг")
async def cmd_top(m: Message, args: list, u: sqlite3.Row):
    text, markup = top_view(u)
    await m.reply(text, reply_markup=markup)


@command("pay", "перевод", "передать", "дать", "отдать", "скинуть", "перевести")
async def cmd_pay(m: Message, args: list, u: sqlite3.Row):
    usage = "Ответьте на сообщение игрока и напишите: дать [сумма]"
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
    pay_tax = take_tax("transfer", bet)
    change_balance(t["id"], bet - pay_tax)
    await m.reply(f"💸 {mention(u['id'], u['name'])} перевёл {mention(t['id'], t['name'])} <b>{fmt(bet)}</b>" + (f"\n🧾 Налог {tax_pct('transfer')}%: −{fmt(pay_tax)} (получатель получил {fmt(bet - pay_tax)})" if pay_tax else ""))


def admin_target(m: Message, args: list):
    """Цель админской команды: ответом на сообщение или по Telegram-ID в аргументах. → (строка игрока | None, остальные аргументы)."""
    if m.reply_to_message and m.reply_to_message.from_user:
        t = m.reply_to_message.from_user
        return get_user(t.id, t.full_name), list(args)
    for i, a in enumerate(args):
        if a.lstrip("-").isdigit() and len(a) >= 6:
            row = db.execute("SELECT * FROM users WHERE id=?", (int(a),)).fetchone()
            if row:
                return row, list(args[:i]) + list(args[i + 1:])
    return None, list(args)


@command("take", "изъять", "отнять", "забрать_деньги")
async def cmd_take(m: Message, args: list, u: sqlite3.Row):
    """Админ: /take 5кк (ответом на сообщение игрока) или /take 5кк 123456789; «все» — забрать всё."""
    if u["id"] not in ADMIN_IDS:
        return
    t, rest = admin_target(m, args)
    if t is None or not rest:
        await m.reply("Использование: <code>/take сумма</code> ответом на сообщение игрока или <code>/take сумма ID</code>. «все» забирает весь баланс.")
        return
    bal = balance_of(t["id"])
    amount = parse_amount(rest[0], bal)
    if amount is None:
        await m.reply("Сумма — число, например 5кк, или слово «все».")
        return
    amount = min(amount, bal)
    if amount <= 0 or not charge(t["id"], amount, "admin_take"):
        await m.reply("У игрока нечего забирать.")
        return
    await m.reply(f"✅ У {mention(t['id'], t['name'])} изъято <b>{fmt(amount)}</b> 💰. Осталось: {fmt(balance_of(t['id']))}")


def bizwipe_view(admin_uid: int, t, notice: str = ""):
    tid = t["id"]
    rows = biz_rows(tid)
    lines = [f"🗑 <b>Бизнесы игрока {html.escape(t['name'])}</b>"]
    if notice:
        lines += ["", notice]
    lines.append("")
    kb = []
    if not rows:
        lines.append("У игрока нет бизнесов.")
    for r in rows:
        item = BIZ_BY_ID[r["biz_id"]]
        lines.append(f"{item[1]} · ур. {r['level']} · доход {fmt_short(hourly(r))}/ч")
        kb.append([(f"🗑 Обнулить: {item[1]}", f"aw:{admin_uid}:{tid}:{r['biz_id']}:a")])
    if len(rows) > 1:
        kb.append([("🗑 Обнулить ВСЕ бизнесы", f"aw:{admin_uid}:{tid}:all:a")])
    lines += ["", "Обнуление удаляет бизнес вместе с накопленным доходом, деньги не возвращаются."]
    return "\n".join(lines), kbd(kb)


@command("bizwipe", "wipebiz", "обнулить_бизнес", "отнять_бизнес")
async def cmd_bizwipe(m: Message, args: list, u: sqlite3.Row):
    """Админ: /bizwipe (ответом на сообщение игрока или с его ID) — меню его бизнесов."""
    if u["id"] not in ADMIN_IDS:
        return
    t, rest = admin_target(m, args)
    if t is None:
        await m.reply("Использование: <code>/bizwipe</code> ответом на сообщение игрока или <code>/bizwipe ID</code>.")
        return
    text, markup = bizwipe_view(u["id"], t)
    await m.reply(text, reply_markup=markup)


async def cb_bizwipe(c: CallbackQuery, p: list):
    admin_uid, tid, what, step = int(p[0]), int(p[1]), p[2], p[3]
    if not await owner_check(c, admin_uid):
        return
    if admin_uid not in ADMIN_IDS:
        await safe_answer(c, "Только для админов", True)
        return
    t = db.execute("SELECT * FROM users WHERE id=?", (tid,)).fetchone()
    if t is None:
        await safe_answer(c, "Игрок не найден", True)
        return
    if step == "a":
        title = "ВСЕ бизнесы" if what == "all" else (BIZ_BY_ID[what][1] if what in BIZ_BY_ID else what)
        await safe_edit(c.message, f"⚠️ Обнулить <b>{title}</b> у игрока {html.escape(t['name'])}? Это нельзя отменить.",
                        kbd([[("⚠️ Да, обнулить", f"aw:{admin_uid}:{tid}:{what}:y"), ("↩️ Отмена", f"aw:{admin_uid}:{tid}:{what}:m")]]))
        await safe_answer(c)
        return
    notice = ""
    if step == "y":
        if what == "all":
            n = db.execute("DELETE FROM biz WHERE user_id=?", (tid,)).rowcount
        else:
            n = db.execute("DELETE FROM biz WHERE user_id=? AND biz_id=?", (tid, what)).rowcount
        db.commit()
        notice = f"✅ Обнулено бизнесов: {n}"
    text, markup = bizwipe_view(admin_uid, t, notice)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


@command("give", "выдать")
async def cmd_give(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS or not args:
        return
    amount = parse_amount(args[0], 0)
    if not amount or amount > MAX_MONEY:
        return
    target = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    t = get_user(target.id, target.full_name)
    change_balance(t["id"], amount)
    econ_add("admin_give", amount)
    await m.reply(f"✅ Выдано {fmt(amount)} игроку {mention(t['id'], t['name'])}")


# ── меню промокодов ──

PROMO_WAIT_TTL = 120
promo_waiting = {}  # uid -> (chat_id, время): ждём код следующим сообщением


def promo_menu_markup(uid: int):
    rows = [
        [("✍️ Ввести промокод", f"promo:{uid}:enter")],
        [("📜 История активаций", f"promo:{uid}:history")],
    ]
    if uid in ADMIN_IDS:
        rows.append([("➕ Создать промокод", f"promo:{uid}:add"), ("📋 Все промокоды", f"promo:{uid}:list")])
    return kbd(rows + nav_rows(uid))


def promo_view(u: sqlite3.Row):
    text = "🎟 <b>Промокоды</b>\n\nЗдесь можно активировать код и посмотреть историю полученных наград."
    return text, promo_menu_markup(u["id"])


def promo_wait_active(uid: int, chat_id: int) -> bool:
    w = promo_waiting.get(uid)
    if w is None:
        return False
    if time.time() - w[1] > PROMO_WAIT_TTL:
        promo_waiting.pop(uid, None)
        return False
    return w[0] == chat_id


@command("promo_menu", "промокоды", "promocodes")
async def cmd_promo_menu(m: Message, args: list, u: sqlite3.Row):
    promo_waiting.pop(u["id"], None)
    text, markup = promo_view(u)
    await m.reply(text, reply_markup=markup)


async def cb_promo(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if action == "enter":
        promo_waiting[uid] = (c.message.chat.id, time.time())
        await safe_edit(
            c.message,
            "✍️ <b>Введите промокод следующим сообщением.</b>\n"
            f"Жду {PROMO_WAIT_TTL // 60} мин. Для отмены отправьте /cancel или нажмите «Назад».",
            kbd([[("⬅️ Назад", f"promo:{uid}:back")]]),
        )
        await safe_answer(c)
        return
    if action == "add" and uid in ADMIN_IDS:
        admin_waiting[uid] = (c.message.chat.id, time.time())
        await safe_edit(c.message, ADMIN_PROMO_USAGE + "\n\nДля отмены: /cancel", kbd([[("⬅️ Назад", f"promo:{uid}:back")]]))
        await safe_answer(c)
        return
    if action == "list" and uid in ADMIN_IDS:
        await safe_edit(c.message, promo_list_text(), promo_menu_markup(uid))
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
    promo_waiting.pop(uid, None)
    admin_waiting.pop(uid, None)
    text, markup = promo_view(get_user(uid, c.from_user.full_name))
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ── промокоды: игрок ──


@command("promo", "промо", "промокод", "код")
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


ADMIN_PROMO_USAGE = (
    "➕ <b>Новый промокод</b>\nОтправьте одним сообщением:\n"
    "<code>КОД СУММА АКТИВАЦИЙ [ЧАСОВ]</code>\n"
    "Пример: <code>SUPER 50к 10</code> — 50 000 💰, 10 активаций.\n"
    "Активаций 0 — без лимита, часы можно не указывать (без срока)."
)
admin_waiting = {}  # uid -> (chat_id, время): ждём данные нового промокода


def promo_add_from_args(args: list):
    """КОД СУММА [АКТИВАЦИЙ=1] [ЧАСОВ] → (успех, текст)."""
    if len(args) < 2:
        return False, ADMIN_PROMO_USAGE
    reward = parse_amount(args[1], 0)
    try:
        max_uses = int(args[2]) if len(args) > 2 else 1
        hours = float(args[3].replace(",", ".")) if len(args) > 3 else 0.0
    except ValueError:
        return False, ADMIN_PROMO_USAGE
    if reward is None:
        return False, ADMIN_PROMO_USAGE
    err = create_promo(args[0], reward, max_uses, hours)
    if err:
        return False, f"❌ {html.escape(err)}"
    lim = "без лимита" if max_uses == 0 else f"{max_uses} акт."
    exp = f", действует {hours:g} ч" if hours > 0 else ", без срока"
    return True, f"✅ Промокод <code>{html.escape(args[0].upper())}</code>: {fmt(reward)} 💰, {lim}{exp}"


@command("promo_add", "промо_добавить", "создать_промокод", "новый_промокод")
async def cmd_promo_add(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    ok, text = promo_add_from_args(args)
    await m.reply(text)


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


def promo_list_text() -> str:
    rows = db.execute("SELECT * FROM promos ORDER BY created DESC LIMIT 30").fetchall()
    if not rows:
        return "Промокодов пока нет. Создать: /promo_add КОД СУММА АКТИВАЦИЙ"
    now = time.time()
    lines = ["🎟 <b>Промокоды</b> (код — награда · использовано · срок)\n"]
    for r in rows:
        used = f"{r['uses']}/{r['max_uses']}" if r["max_uses"] else f"{r['uses']}/∞"
        if r["expires"]:
            exp = "истёк" if r["expires"] < now else f"ещё {fmt_time(r['expires'] - now)}"
        else:
            exp = "без срока"
        lines.append(f"<code>{html.escape(r['code'])}</code> — {fmt(r['reward'])} · {used} · {exp}")
    return "\n".join(lines)


@command("promo_list", "промо_список", "промокоды_список")
async def cmd_promo_list(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    await m.reply(promo_list_text())


# ───────────────────────── Работа ─────────────────────────


def find_job(word: str):
    """«повар», «поваром», «врач», «врачом» → индекс профессии (по первым 5 буквам)."""
    word = word.lower().strip(",.!")
    if len(word) < 3:
        return None
    for i, job in enumerate(JOBS):
        name = job[1].split(" ", 1)[1].lower()
        stem = name[:5]
        if word.startswith(stem) or name.startswith(word):
            return i
    return None


def maybe_random_event(uid: int, source: str) -> str:
    """Небольшое случайное событие не чаще одного раза в 5 минут на игрока."""
    now = int(time.time())
    row = db.execute("SELECT last_random_event FROM users WHERE id=?", (uid,)).fetchone()
    if not row or now - row["last_random_event"] < 300 or random.random() > 0.08:
        return ""
    db.execute("UPDATE users SET last_random_event=? WHERE id=?", (now, uid))
    event = random.choice(("coins", "xp", "ore", "energy", "nothing"))
    if event == "coins":
        reward = random.randint(500, 2500)
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (reward, uid))
        db.commit()
        return f"\n\n🎲 <b>Случайное событие: найден кошелёк!</b>\nВнутри оказалось +{fmt(reward)} 💰"
    if event == "xp":
        reward = random.randint(20, 45)
        db.execute("UPDATE users SET xp=xp+? WHERE id=?", (reward, uid))
        db.commit()
        return f"\n\n🎲 <b>Случайное событие: полезный совет!</b>\nПолучено дополнительно +{reward} ⭐ опыта"
    if event == "ore":
        m = mining_row(uid)
        lvl = mine_level(m["xp"])
        eligible = [o for o in ORES if o[3] <= lvl and o[3] <= m["pickaxe"] * 2]
        ore = random.choice(eligible)
        qty = random.randint(1, 3)
        db.execute("INSERT INTO ore_inventory(user_id,ore_id,amount) VALUES(?,?,?) ON CONFLICT(user_id,ore_id) DO UPDATE SET amount=amount+excluded.amount", (uid, ore[0], qty))
        db.commit()
        return f"\n\n🎲 <b>Случайное событие: бонусная находка!</b>\nВам досталось {ore[1]} × {qty}"
    if event == "energy":
        m = mining_row(uid)
        energy = min(MINE_ENERGY_MAX, m["energy"] + 1)
        db.execute("UPDATE mining SET energy=?, energy_ts=CASE WHEN ? >= ? THEN 0 ELSE energy_ts END WHERE user_id=?", (energy, energy, MINE_ENERGY_MAX, uid))
        db.commit()
        return "\n\n🎲 <b>Случайное событие: прилив сил!</b>\nВосстановлена 1 ⚡ энергии"
    db.commit()
    return "\n\n🎲 <b>Случайное событие: ничего не произошло.</b> В следующий раз повезёт!"


def work_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    lvl, cur, need = level_progress(u["xp"])
    left = u["last_work"] + WORK_COOLDOWN - int(time.time())
    lines = ["💼 <b>РАБОТА</b>"]
    if notice:
        lines.extend(["", notice])
    prog = f"{cur}/{need} XP" if need else "максимум"
    lines.extend(["", f"⭐ Уровень <b>{lvl}</b> ({prog}) · 👛 {fmt_money(u['balance'])}"])
    if left > 0:
        lines.append(f"⏳ Отдых: ещё <b>{fmt_time(left)}</b>")
    else:
        lines.append("✅ Можно выходить на смену — оплата сразу")
    lines.append("")
    unlocked = [(i, j) for i, j in enumerate(JOBS) if lvl >= j[2]]
    shown = unlocked[-5:]
    rows = []
    for idx, (_, title, min_lvl, (lo, hi)) in shown:
        lines.append(f"{title} — {fmt(lo)}–{fmt(hi)} 💰")
        if left <= 0:
            rows.append([(f"{title} · {fmt_short(lo)}–{fmt_short(hi)}", f"work:{uid}:{idx}")])
    if len(unlocked) > len(shown):
        lines.append(f"<i>Остальные профессии откроются с повышением уровня.</i>")
    nxt = next((j for j in JOBS if lvl < j[2]), None)
    if nxt:
        lines.append(f"🔒 Дальше: {nxt[1]} — с {nxt[2]} ур. ({fmt(nxt[3][0])}–{fmt(nxt[3][1])})")
    lines.append(f"\n<i>За смену: +{WORK_XP} XP.</i>")
    if left > 0:
        rows.append([("🔄 Проверить", f"nav:{uid}:work"), ("⛏ Шахта", f"nav:{uid}:mine")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


def do_work(u: sqlite3.Row, idx: int):
    """Одна смена без заданий: сразу оплата. → (успех, текст)."""
    uid = u["id"]
    now = int(time.time())
    left = u["last_work"] + WORK_COOLDOWN - now
    if left > 0:
        return False, f"Отдых ещё {fmt_time(left)}"
    if not 0 <= idx < len(JOBS):
        return False, "Такой работы нет"
    job = JOBS[idx]
    lvl = level_of(u["xp"])
    if lvl < job[2]:
        return False, f"Эта работа с {job[2]} уровня"
    lo, hi = job[3]
    pay = int(random.randint(lo, hi) * (1 + 0.005 * (lvl - 1)))
    if player_class(uid) == "worker":
        pay = int(pay * 1.05)
    pay *= potion_multiplier(uid, "money", now)
    gross_pay = pay
    work_tax = take_tax("work", pay)
    pay -= work_tax
    xp = WORK_XP * potion_multiplier(uid, "xp", now)
    # Атомарная проверка блокирует двойной тап и автокликер.
    cur = db.execute(
        "UPDATE users SET balance=balance+?, xp=xp+?, last_work=? "
        "WHERE id=? AND last_work<=?",
        (pay, xp, now, uid, now - WORK_COOLDOWN),
    )
    if cur.rowcount == 1:
        task_tick(uid, "work")
    db.commit()
    if cur.rowcount != 1:
        fresh = db.execute("SELECT last_work FROM users WHERE id=?", (uid,)).fetchone()
        wait = max(1, fresh["last_work"] + WORK_COOLDOWN - int(time.time()))
        return False, f"Отдых ещё {fmt_time(wait)}. Повторная смена заблокирована."
    econ_add("work", gross_pay)
    record_try("work_pay", uid, pay)
    clan_extra = clan_pay_bonus(uid, pay)
    add_clan_war_points(uid, "work")
    event_note = maybe_random_event(uid, "work")
    text = f"{job[1]} — смена отработана ✅\n💰 <b>+{fmt(pay)}</b>{pot_tag(uid, 'money', now)}  ·  ⭐ +{xp} XP{pot_tag(uid, 'xp', now)}{tax_note('work', work_tax)}\n👛 Баланс: <b>{fmt(balance_of(uid))}</b>" + (f"\n🏰 Доплата клана из казны: +{fmt(clan_extra)}" if clan_extra else "") + event_note
    if level_of(u["xp"] + xp) > lvl:
        text += f"\n🎉 Новый уровень: <b>{level_of(u['xp'] + xp)}</b>"
    return True, text


def work_done_markup(uid: int):
    return kbd([
        [("💼 Работа", f"nav:{uid}:work"), ("⛏ Шахта", f"nav:{uid}:mine")],
        [("🏠 Меню", f"nav:{uid}:profile")],
    ])


@command("work", "работа", "работать", "работы", "поработать", "смена", "подработка")
async def cmd_work(m: Message, args: list, u: sqlite3.Row):
    if args:
        idx = find_job(args[0])
        if idx is not None:
            ok, text = do_work(u, idx)
            await m.reply(text if ok else f"⏳ {text}", reply_markup=work_done_markup(u["id"]) if ok else None)
            return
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
    return _level(xp, MINE_XP_K, MINE_XP_P)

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
    return max(row["price"], int(ORE_BY_ID[ore_id][2] * 0.75)) if row else ORE_BY_ID[ore_id][2]

def energy_bars(energy: int) -> str:
    return "▮" * energy + "▯" * (MINE_ENERGY_MAX - energy)


def energy_state(uid: int):
    """→ (энергия, секунд до следующей палочки; 0 — если энергия полная). Восстановление считается по времени."""
    m = mining_row(uid)
    now = int(time.time())
    energy, ts = m["energy"], m["energy_ts"]
    if energy >= MINE_ENERGY_MAX:
        return MINE_ENERGY_MAX, 0
    ticks = max(0, (now - ts) // MINE_ENERGY_REGEN_SEC)
    if ticks:
        energy = min(MINE_ENERGY_MAX, energy + ticks)
        ts = ts + ticks * MINE_ENERGY_REGEN_SEC
        db.execute("UPDATE mining SET energy=?, energy_ts=? WHERE user_id=?", (energy, ts, uid))
        db.commit()
        if energy >= MINE_ENERGY_MAX:
            return MINE_ENERGY_MAX, 0
    return energy, max(0, ts + MINE_ENERGY_REGEN_SEC - now)


def energy_line(energy: int, left: int) -> str:
    tail = " · полная" if energy >= MINE_ENERGY_MAX else f" · +1 через {fmt_time(left)}"
    return f"⚡ Энергия: <b>{energy_bars(energy)} {energy}/{MINE_ENERGY_MAX}</b>{tail}"


LAST_DIG = {}  # uid -> итог последней добычи (для короткого ответа на «копать»)


def perform_dig(uid: int):
    """Одна добыча. → (успех, текст). Тратит 1 палочку энергии и запускает перезарядку кирки."""
    m = mining_row(uid)
    now = int(time.time())
    if MINE_INTERVAL > 0:
        wait = m["last_mine"] + MINE_INTERVAL - now
        if wait > 0:
            return False, f"🔄 Перезарядка кирки: ещё {wait} с"
    energy, left = energy_state(uid)
    if energy < 1 and m["auto_drink"] and balance_of(uid) >= ENERGY_DRINK_COST:
        charge(uid, ENERGY_DRINK_COST, "shop")
        db.execute("UPDATE mining SET energy=?, energy_ts=0 WHERE user_id=?", (MINE_ENERGY_MAX, uid))
        db.commit()
        energy = MINE_ENERGY_MAX
    if energy < 1:
        return False, (
            f"🪫 Нет энергии. Следующая палочка через {fmt_time(left)} — "
            f"или купите энергетик в магазине шахты ({fmt(ENERGY_DRINK_COST)} 💰)."
        )
    m = mining_row(uid)
    lvl = mine_level(m["xp"])
    eligible = [o for o in ORES if o[3] <= lvl and o[3] <= m["pickaxe"] * 2]
    # Каждая кирка повышает шанс редких руд и объём добычи.
    # Удача кирки растёт мягко (корень из уровня руды). Раньше рост был степенным: с 8 кирки
    # алмазы становились основной добычей и ломали экономику (≈20× доход за копание).
    luck_step = 0.04 * (m["pickaxe"] - 1)
    weights = [o[4] * (1 + luck_step * max(0, o[3] - 1) ** 0.5) for o in eligible]
    ore = random.choices(eligible, weights=weights, k=1)[0]
    qty = random.randint(3, 5 + min(m["pickaxe"] // 2, 5))
    if random.random() < min(0.45, m["pickaxe"] * 0.045):
        qty += random.randint(1, 2)
    xp_gain = 100
    if player_class(uid) == "miner":
        xp_gain = int(xp_gain * 1.20)
    xp_gain *= potion_multiplier(uid, "xp", now)
    # Таймер восстановления стартует с первой потраченной палочки (пока энергия полная, он не тикает).
    new_ts = now if energy >= MINE_ENERGY_MAX else m["energy_ts"]
    db.execute(
        "UPDATE mining SET xp=xp+?, last_mine=?, energy=?, energy_ts=? WHERE user_id=?",
        (xp_gain, now, energy - 1, new_ts, uid),
    )
    db.execute(
        "INSERT INTO ore_inventory(user_id,ore_id,amount) VALUES(?,?,?) "
        "ON CONFLICT(user_id,ore_id) DO UPDATE SET amount=amount+excluded.amount",
        (uid, ore[0], qty),
    )
    task_tick(uid, "mine")
    db.commit()
    add_clan_war_points(uid, "mine")
    new_lvl = mine_level(m["xp"] + xp_gain)
    in_bag = db.execute("SELECT amount FROM ore_inventory WHERE user_id=? AND ore_id=?", (uid, ore[0])).fetchone()["amount"]
    text = f"🎉 <b>ДОБЫЧА УДАЛАСЬ!</b>\n{ore[1]} × <b>{qty}</b>\n⭐ Опыт: +{xp_gain}{pot_tag(uid, 'xp', now)}"
    text += maybe_random_event(uid, "mine")
    if new_lvl > lvl:
        text += f"\n🏆 <b>Новый уровень шахтёра: {new_lvl}!</b>"
    LAST_DIG[uid] = {"ore": ore[1], "qty": qty, "bag": in_bag, "energy": energy - 1, "xp": xp_gain,
                     "level_up": new_lvl if new_lvl > lvl else 0,
                     "event": text[text.find("\n\n🎲"):] if "\n\n🎲" in text else ""}
    return True, text


def mine_view(uid: int, notice: str = ""):
    m = mining_row(uid)
    now = int(time.time())
    lvl = mine_level(m["xp"])
    energy, left = energy_state(uid)
    cooldown = max(0, m["last_mine"] + MINE_INTERVAL - now) if MINE_INTERVAL > 0 else 0
    inv = db.execute(
        "SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0 ORDER BY amount DESC",
        (uid,),
    ).fetchall()
    total_value = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
    lines = ["⛏ <b>Ледяная шахта</b> ❄️" if winter() else "⛏ <b>Шахта</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend([
        "",
        f"⛏ Шахтёр ур. <b>{lvl}</b> ({_progress(m['xp'], MINE_XP_K, MINE_XP_P)[1]}/{_progress(m['xp'], MINE_XP_K, MINE_XP_P)[2] or '∞'} XP)  ·  🪓 кирка ур. <b>{m['pickaxe']}</b>",
        f"🍀 Бонус кирки: чуть выше шанс редкой руды · шанс доп. добычи {min(45, m['pickaxe'] * 4.5):.1f}%",
        energy_line(energy, left),
        f"🔄 Кирка: {'готова' if cooldown == 0 else f'перезарядка {cooldown} с'}",
        "",
    ])
    if inv:
        lines.append("🎒 <b>Рюкзак</b>")
        for r in inv:
            ore = ORE_BY_ID.get(r["ore_id"])
            if ore:
                lines.append(f"{ore[1]} × {r['amount']} — {fmt(r['amount'] * market_price(r['ore_id']))}")
        lines.append(f"💵 Итого: <b>{fmt(total_value)}</b> 💰")
    else:
        lines.append("🎒 Рюкзак пуст — жмите «Добыть руду».")
    rows = [
        [("⛏ Добыть руду", f"mine:{uid}:dig")],
        [("💰 Продать руду", f"mine:{uid}:sell"), ("📊 Рынок", f"mine:{uid}:market")],
        [("🛒 Магазин", f"mine:{uid}:shop")],
    ]
    return "\n".join(lines), kbd(rows + nav_rows(uid))


def mine_shop_view(uid: int, notice: str = ""):
    m = mining_row(uid)
    energy, left = energy_state(uid)
    next_cost = PICKAXE_COSTS.get(m["pickaxe"] + 1)
    auto = bool(m["auto_drink"])
    lines = ["🛒 <b>МАГАЗИН ШАХТЫ</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend([
        "",
        f"👛 Баланс: <b>{fmt(balance_of(uid))}</b>",
        energy_line(energy, left),
        "",
        f"🥤 <b>Энергетик</b> — {fmt(ENERGY_DRINK_COST)} 💰 · энергия до {MINE_ENERGY_MAX}/{MINE_ENERGY_MAX}",
    ])
    if next_cost:
        lines.append(f"🪓 <b>Кирка {m['pickaxe'] + 1} ур.</b> — {fmt(next_cost)} 💰 · редкая руда, больше добычи")
    else:
        lines.append("🪓 Кирка максимального уровня")
    lines.append(f"🤖 <b>Автоэнергетик</b>: {'включён' if auto else 'выключен'} (сам покупает при нуле энергии)")
    rows = [
        [(f"🥤 Энергетик · {fmt(ENERGY_DRINK_COST)}", f"mine:{uid}:drink")],
        [(f"🤖 Автоэнергетик: {'ВКЛ ✅' if auto else 'ВЫКЛ'}", f"mine:{uid}:autodrink")],
    ]
    if next_cost:
        rows.append([(f"🪓 Улучшить кирку · {fmt(next_cost)}", f"mine:{uid}:upgrade")])
    rows.append([("⬅️ В шахту", f"mine:{uid}:menu"), ("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(rows)


@command("mine", "шахта", "копать", "добыча", "копай", "рудник")
async def cmd_mine(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    first = (m.text or "").strip().lower().split()[0] if (m.text or "").strip() else ""
    if first.partition("@")[0].lstrip("/") in ("копать", "копай"):  # «копать» — сразу короткий итог, без меню
        ok, result = perform_dig(uid)
        if not ok:
            await m.reply(result)
            return
        d = LAST_DIG[uid]
        text = (
            f"⛏ Добыто: {d['ore']} × <b>{d['qty']}</b>\n"
            f"🎒 В рюкзаке этой руды: <b>{d['bag']}</b>\n"
            f"⚡ Энергия: {d['energy']}/{MINE_ENERGY_MAX} · ⭐ +{d['xp']} XP"
        )
        if d["level_up"]:
            text += f"\n🏆 Новый уровень шахтёра: <b>{d['level_up']}</b>"
        text += d.get("event", "")
        await m.reply(text)
        return
    text, markup = mine_view(uid)
    await m.reply(text, reply_markup=markup)


async def cb_mine(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    m = mining_row(uid)
    note = None
    alert = False
    view = "shop" if action in ("shop", "upgrade", "drink", "autodrink") else "main"
    if action == "dig":
        ok, result = perform_dig(uid)
        if not ok:  # перезарядка или нет энергии — только всплывающая подсказка, экран не перерисовываем
            await safe_answer(c, result, True)
            return
        note = result
    elif action == "sell":
        refresh_market()
        inv = db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0", (uid,)).fetchall()
        total = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
        if total <= 0:
            note = f"🧺 <b>Продажа не состоялась</b>\nВ рюкзаке пока нет руды.\n💰 Получено: <b>+0</b>\n👛 Баланс: <b>{fmt(balance_of(uid))}</b>"
        else:
            ore_tax = take_tax("ore", total)
            db.execute("DELETE FROM ore_inventory WHERE user_id=?", (uid,))
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (total - ore_tax, uid))
            db.commit()
            econ_add("ore", total)
            record_try("ore_sale", uid, total - ore_tax)
            note = f"💰 <b>РУДА ПРОДАНА!</b>\nВыручка: <b>+{fmt(total - ore_tax)}</b> 💰{tax_note('ore', ore_tax)}\n👛 Новый баланс: <b>{fmt(balance_of(uid))}</b> 💰"
    elif action == "upgrade":
        next_level = m["pickaxe"] + 1
        cost = PICKAXE_COSTS.get(next_level)
        if cost is None:
            note, alert = "Кирка уже максимального уровня", True
        elif not charge(uid, cost, "shop"):
            note, alert = f"Не хватает денег. Нужно {fmt(cost)} 💰", True
        else:
            db.execute("UPDATE mining SET pickaxe=? WHERE user_id=?", (next_level, uid))
            db.commit()
            note = f"🪓 <b>КИРКА УЛУЧШЕНА!</b>\nНовый уровень: <b>{next_level}</b>\n👛 Остаток баланса: <b>{fmt(balance_of(uid))}</b> 💰"
    elif action == "autodrink":
        new_value = 0 if m["auto_drink"] else 1
        db.execute("UPDATE mining SET auto_drink=? WHERE user_id=?", (new_value, uid))
        db.commit()
        note = "🤖 Автоэнергетик включён" if new_value else "🤖 Автоэнергетик выключен"
    elif action == "drink":
        energy, _ = energy_state(uid)
        if energy >= MINE_ENERGY_MAX:
            note, alert = "Энергия и так полная — энергетик не нужен", True
        elif not charge(uid, ENERGY_DRINK_COST, "shop"):
            note, alert = f"Не хватает денег. Нужно {fmt(ENERGY_DRINK_COST)} 💰", True
        else:
            db.execute("UPDATE mining SET energy=?, energy_ts=0 WHERE user_id=?", (MINE_ENERGY_MAX, uid))
            db.commit()
            note = (
                f"🥤 <b>Энергетик выпит!</b> Энергия: {MINE_ENERGY_MAX}/{MINE_ENERGY_MAX}\n"
                f"Потрачено: −{fmt(ENERGY_DRINK_COST)} 💰\n👛 Баланс: <b>{fmt(balance_of(uid))}</b> 💰"
            )
    elif action == "market":
        refresh_market()
        lines = ["📈 <b>РЫНОК РУДЫ</b>", "Текущие цены за 1 штуку:", ""]
        for ore in ORES:
            price = market_price(ore[0])
            lines.append(f"{ore[1]} — <b>{fmt(price)} 💰</b> за штуку · доступна с ур. {ore[3]}")
        lines.append("\nПродавайте руду, когда цена вас устраивает.")
        await safe_edit(
            c.message, "\n".join(lines), kbd([[("⬅️ В шахту", f"mine:{uid}:menu"), ("🏠 Меню", f"nav:{uid}:profile")]])
        )
        await safe_answer(c)
        return
    if alert:  # ошибки — всплывающим окном, экран остаётся прежним
        await safe_answer(c, note, True)
        return
    if view == "shop":
        text, markup = mine_shop_view(uid, note or "")
    else:
        text, markup = mine_view(uid, notice=note or "")
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ───────────────────────── Кейсы и рейтинг ─────────────────────────
CASES = {
    "winter": ("🎄 Новогодний кейс", 15_000, [("cash", 5_000, 24_000, 70), ("rating", 2, 5, 30)]),
    "basic": ("📦 Обычный кейс", 5_000, [("cash", 2_000, 8_000, 65), ("rating", 1, 3, 35)]),
    "rare": ("💎 Редкий кейс", 25_000, [("cash", 10_000, 40_000, 55), ("rating", 2, 5, 45)]),
    "epic": ("👑 Эпический кейс", 100_000, [("cash", 50_000, 180_000, 45), ("rating", 5, 12, 55)]),
}
RATING_SELL_PRICE = 2_000

CASE_ALIASES = {"winter": ("новогодний", "новогоднего", "нг", "winter", "4"), "basic": ("обычный", "обычного", "базовый", "1", "basic"), "rare": ("редкий", "редкого", "2", "rare"),
                "epic": ("эпический", "эпического", "эпик", "3", "epic")}


def _k(n: int) -> str:
    return f"{n // 1000}к" if n % 1000 == 0 else fmt(n)


def available_cases():
    return {key: value for key, value in CASES.items() if key != "winter" or winter()}


def cases_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    owned = db.execute("SELECT rating,amount FROM player_ratings WHERE user_id=? AND amount>0 ORDER BY rating DESC", (uid,)).fetchall()
    total_rating = sum(r["rating"] * r["amount"] for r in owned)
    lines = ["🎄 <b>Подарки под ёлкой</b>" if winter() else "📦 <b>Кейсы</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend(["", f"👛 Баланс: <b>{fmt(balance_of(uid))}</b>", ""])
    catalog = available_cases()
    for key, (title, cost, outcomes) in catalog.items():
        cash = next(o for o in outcomes if o[0] == "cash")
        rat = next(o for o in outcomes if o[0] == "rating")
        lines.append(f"{title} — <b>{fmt(cost)}</b>\n   💰 {_k(cash[1])}–{_k(cash[2])}  или  ⭐ рейтинг {rat[1]}–{rat[2]}")
    lines.append("")
    if total_rating:
        lines.append(f"⭐ Ваш рейтинг: <b>{total_rating}</b> ед. (1 ед. = {fmt(RATING_SELL_PRICE)} 💰)")
        lines.append("   " + ", ".join(f"{r['rating']}×{r['amount']}" for r in owned))
    else:
        lines.append(f"⭐ Рейтинга пока нет. 1 ед. продаётся за {fmt(RATING_SELL_PRICE)} 💰")
    rows = [[(f"{title} · {fmt(cost)}", f"case:{uid}:open:{key}")] for key, (title, cost, _) in catalog.items()]
    rows.append([("🎁 Бесплатный кейс за задания", f"nav:{uid}:daily")])
    if total_rating:
        rows.append([(f"💰 Продать рейтинг · {fmt(total_rating * RATING_SELL_PRICE)}", f"case:{uid}:sell")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


def open_case(uid: int, key: str, *, gift_day=None):
    if key not in available_cases():
        return False, "Кейс недоступен. Новогодний сезон с 1 декабря по 15 января."
    title, cost, outcomes = CASES[key]
    with db:
        if gift_day is not None:
            if gift_day != game_day() or key != ("winter" if winter(gift_day) else "basic"):
                return False, "Задания обновились."
            progress = task_progress(uid, gift_day)
            if any(progress.get(k, 0) < goal for k, (_, goal) in TASKS.items()):
                return False, "Сначала выполните задания."
            cur = db.execute("""INSERT INTO daily_tasks(user_id,task,day,amount) VALUES(?,'claimed',?,1)
                ON CONFLICT(user_id,task) DO UPDATE SET day=excluded.day WHERE day!=excluded.day""", (uid, gift_day))
            if not cur.rowcount:
                return False, "Подарок уже получен."
            cost = 0
        elif not db.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",
                            (cost, uid, cost)).rowcount:
            return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
        kind, lo, hi, _ = random.choices(outcomes, weights=[x[3] for x in outcomes], k=1)[0]
        reward = random.randint(lo, hi)
        if kind == "cash":
            if player_class(uid) == "lucky":
                reward = reward * 110 // 100
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (reward, uid))
            diff = reward - cost
            result = f"💰 Выпало <b>+{fmt(reward)}</b>"
            if cost:
                result += f" · итог {'+' if diff >= 0 else '−'}{fmt(abs(diff))}"
        else:
            db.execute("""INSERT INTO player_ratings(user_id,rating,amount) VALUES(?,?,1)
                          ON CONFLICT(user_id,rating) DO UPDATE SET amount=amount+1""", (uid, reward))
            result = f"⭐ Рейтинг <b>+{reward}</b> · базовая цена продажи {fmt(reward * RATING_SELL_PRICE)} 💰"
    econ_add("sink_case", cost)
    if kind == "cash":
        econ_add("case_win", reward)
    return True, f"🎉 {title}\n{result}"


def sell_rating(uid: int):
    total = db.execute("SELECT COALESCE(SUM(rating*amount),0) AS n FROM player_ratings WHERE user_id=?", (uid,)).fetchone()["n"]
    if total <= 0:
        return False, "У вас нет рейтинга для продажи"
    earned = total * RATING_SELL_PRICE * potion_multiplier(uid, "money")
    db.execute("DELETE FROM player_ratings WHERE user_id=?", (uid,))
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (earned, uid))
    db.commit()
    econ_add("rating", earned)
    return True, f"💰 Рейтинг продан: {total} ед.\nПолучено: <b>+{fmt(earned)}</b> 💰{pot_tag(uid, 'money')}"


@command("cases", "кейсы", "кейс")
async def cmd_cases(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    note = ""
    if args and args[0].lower() in CASE_ALIASES["winter"]:
        args = ["открыть", *args]
    if args and args[0].lower() in ("открыть", "открой", "купить", "open"):
        word = args[1].lower() if len(args) > 1 else ""
        key = next((k for k, names in CASE_ALIASES.items() if word in names), None)
        if key is None:
            note = "Какой кейс? Напишите: <code>открыть кейс обычный</code> (редкий, эпический)"
        else:
            ok, note = open_case(uid, key)
    elif args and args[0].lower() in ("продать", "sell"):
        ok, note = sell_rating(uid)
    if note:  # действие выполнено текстом — отвечаем коротко, без меню
        await m.reply(note)
        return
    text, markup = cases_view(get_user(uid, u["name"]))
    await m.reply(text, reply_markup=markup)


async def cb_cases(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if action == "open":
        ok, note = open_case(uid, p[2] if len(p) > 2 else "")
    elif action == "sell":
        ok, note = sell_rating(uid)
    else:
        await safe_answer(c)
        return
    if not ok:
        await safe_answer(c, note, True)
        return
    text, markup = cases_view(get_user(uid, c.from_user.full_name), note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ───────────────────────── Классы персонажа ─────────────────────────
CLASSES = {
    "nobody": ("Никто", "Обычный житель. Без бонусов и особых преимуществ."),
    "worker": ("Работяга", "Любит честный труд. Получает небольшой бонус к заработку за работу."),
    "miner": ("Шахтёр", "Знает цену кирке. Получает небольшой бонус к опыту в шахте."),
    "businessman": ("Предприниматель", "Думает о прибыли. Получает небольшой бонус к доходу бизнеса."),
    "lucky": ("Счастливчик", "Верит в удачу. Получает небольшой бонус к наградам кейсов."),
}
CLASS_CHANGE_COST = 50_000

def player_class(uid: int) -> str:
    row = db.execute("SELECT class_id FROM users WHERE id=?", (uid,)).fetchone()
    return row["class_id"] if row and row["class_id"] in CLASSES else "nobody"

CLASS_PERKS = {
    "nobody": "без бонусов", "worker": "+5% к оплате работы", "miner": "+20% опыта в шахте",
    "businessman": "+10% к доходу бизнесов", "lucky": "+10% к деньгам из кейсов",
}
CLASS_ALIASES = {
    "nobody": ("никто", "nobody"), "worker": ("работяга", "рабочий", "worker"),
    "miner": ("шахтёр", "шахтер", "miner"), "businessman": ("предприниматель", "бизнесмен", "businessman"),
    "lucky": ("счастливчик", "удачливый", "lucky"),
}


def classes_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    current = u["class_id"] if u["class_id"] in CLASSES else "nobody"
    lines = ["🎭 <b>КЛАССЫ</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend(["", f"Ваш класс: <b>{CLASSES[current][0]}</b> — {CLASS_PERKS[current]}", ""])
    for key, (name, _) in CLASSES.items():
        lines.append(f"{'✅' if key == current else '▫️'} <b>{name}</b> — {CLASS_PERKS[key]}")
    price = f"{fmt(CLASS_CHANGE_COST)} 💰" if u["class_chosen"] else "бесплатно (первый раз)"
    lines.extend(["", f"🔁 Смена класса: {price}"])
    rows = chunk([(f"{'✅ ' if key == current else ''}{name}", f"class:{uid}:choose:{key}") for key, (name, _) in CLASSES.items()], 2)
    return "\n".join(lines), kbd(rows + nav_rows(uid))


def choose_class(uid: int, key: str, name: str):
    if key not in CLASSES:
        return False, "Такого класса нет"
    u = get_user(uid, name)
    current = u["class_id"] if u["class_id"] in CLASSES else "nobody"
    if key == current:
        return False, "Этот класс уже выбран"
    paid = bool(u["class_chosen"])
    if paid and not charge(uid, CLASS_CHANGE_COST, "shop"):
        return False, f"Для смены класса нужно {fmt(CLASS_CHANGE_COST)} 💰"
    db.execute("UPDATE users SET class_id=?, class_chosen=1 WHERE id=?", (key, uid))
    db.commit()
    return True, f"🎭 Класс: <b>{CLASSES[key][0]}</b> — {CLASS_PERKS[key]}\n" + (f"💸 Списано {fmt(CLASS_CHANGE_COST)} 💰" if paid else "🎁 Первый выбор бесплатный!")


@command("classes", "классы", "класс")
async def cmd_classes(m: Message, args: list, u: sqlite3.Row):
    note = ""
    words = [a.lower() for a in args if a.lower() not in ("выбрать", "сменить", "на")]
    if words:
        key = next((k for k, names in CLASS_ALIASES.items() if words[0] in names), None)
        if key is None:
            note = "Не понял класс. Доступно: никто, работяга, шахтёр, предприниматель, счастливчик"
        else:
            ok, note = choose_class(u["id"], key, u["name"])
    if note:
        await m.reply(note)
        return
    text, markup = classes_view(get_user(u["id"], u["name"]))
    await m.reply(text, reply_markup=markup)


async def cb_class(c: CallbackQuery, p: list):
    uid, action, key = int(p[0]), p[1], p[2]
    if not await owner_check(c, uid):
        return
    if action != "choose":
        await safe_answer(c)
        return
    ok, note = choose_class(uid, key, c.from_user.full_name)
    if not ok:
        await safe_answer(c, note, True)
        return
    text_out, markup = classes_view(get_user(uid, c.from_user.full_name), note)
    await safe_edit(c.message, text_out, markup)
    await safe_answer(c)


# ───────────────────────── GPU-майнинг и Bitcoin ─────────────────────────
GPU_COSTS = [25_000, 75_000, 180_000, 400_000, 850_000]
GPU_PAYBACK_HOURS = 20                                    # усиленный майнинг: карта окупается примерно за 20 ч при базовом курсе
GPU_INCOME = [c // GPU_PAYBACK_HOURS for c in GPU_COSTS]  # 💰/ч, которые приносит i-я карта при базовом курсе
BTC_BASE_PRICE = 65_000
BTC_UPDATE_SEC = 300


def btc_state():
    """→ (курс, прошлый курс, когда обновлён). Курс меняется раз в BTC_UPDATE_SEC."""
    now = int(time.time())
    row = db.execute("SELECT price, prev, updated FROM btc_market WHERE id=1").fetchone()
    if row is None:
        db.execute(
            "INSERT INTO btc_market(id, price, prev, updated) VALUES(1,?,?,?)", (BTC_BASE_PRICE, BTC_BASE_PRICE, now)
        )
        db.commit()
        return BTC_BASE_PRICE, BTC_BASE_PRICE, now
    if now - row["updated"] >= BTC_UPDATE_SEC:
        price = max(25_000, min(150_000, int(row["price"] * random.uniform(0.94, 1.06))))
        db.execute("UPDATE btc_market SET prev=?, price=?, updated=? WHERE id=1", (row["price"], price, now))
        db.commit()
        return price, row["price"], now
    return row["price"], row["prev"] or row["price"], row["updated"]


def btc_price() -> int:
    return btc_state()[0]


def gpu_row(uid: int):
    row = db.execute("SELECT * FROM gpu_farms WHERE user_id=?", (uid,)).fetchone()
    if row is None:
        db.execute("INSERT INTO gpu_farms(user_id, last_mine) VALUES(?,?)", (uid, int(time.time())))
        db.commit()
        row = db.execute("SELECT * FROM gpu_farms WHERE user_id=?", (uid,)).fetchone()
    return row


def gpu_btc_per_hour(gpus: int) -> float:
    return sum(GPU_INCOME[:gpus]) / BTC_BASE_PRICE


def crypto_view(uid: int, notice: str = ""):
    row = gpu_row(uid)
    price, prev, updated = btc_state()
    now = int(time.time())
    gpus = row["gpus"]
    rate = gpu_btc_per_hour(gpus)
    btc_total = row["btc"] + max(0, now - row["last_mine"]) * rate / 3600
    trend = ""
    if prev and prev != price:
        pct = (price / prev - 1) * 100
        trend = f" ({'▲' if pct > 0 else '▼'} {abs(pct):.1f}%)"
    nxt = max(0, updated + BTC_UPDATE_SEC - now)
    lines = [
        "₿ <b>МАЙНИНГ-ФЕРМА</b>",
        f"🖥 Видеокарт: <b>{gpus}/{len(GPU_COSTS)}</b>",
        f"📈 Добыча: ≈ <b>{fmt(int(rate * price))} 💰/ч</b> ({rate:.6f} BTC/ч)",
        f"⛏ На счету: <b>{btc_total:.8f} BTC</b>",
        f"💱 Курс: <b>{fmt(price)} 💰</b> за 1 BTC{trend} · обновится через {fmt_time(nxt)}",
        f"💵 Стоимость накопленного: <b>{fmt(int(btc_total * price))} 💰</b>",
        "",
        f"⚡ Доход увеличен: каждая карта рассчитана примерно на окупаемость за {GPU_PAYBACK_HOURS} ч при базовом курсе.\n"
        "Видеокарты добывают BTC сами, даже когда вас нет.",
    ]
    if notice:
        lines.extend(["", notice])
    rows = [
        [("📈 Курс биткоина", f"crypto:{uid}:rate"), ("🪙 Купить BTC", f"crypto:{uid}:buymenu")],
    ]
    if gpus < len(GPU_COSTS):
        rows.append([(f"🖥 Купить видеокарту · {fmt(GPU_COSTS[gpus])}", f"crypto:{uid}:buy")])
    rows.append([("💰 Продать BTC", f"crypto:{uid}:sell"), ("🔄 Обновить", f"crypto:{uid}:refresh")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


@command("crypto", "майнинг", "ферма", "биткоин", "биткоины", "bitcoin", "btc", "биткойн", "биткойны", "крипта")
async def cmd_crypto(m: Message, args: list, u: sqlite3.Row):
    text, markup = crypto_view(u["id"])
    await m.reply(text, reply_markup=markup)


btc_waiting = {}  # uid -> (chat_id, время): ждём количество BTC для покупки
BTC_WAIT_TTL = 180


def parse_btc(text: str):
    try:
        v = round(float(text.strip().replace(",", ".")), 8)
    except ValueError:
        return None
    return v


def btc_prompt_text(uid: int) -> str:
    price, prev, updated = btc_state()
    can = int(balance_of(uid) / price * 1e8) / 1e8 if price else 0
    return (
        "🪙 <b>Покупка биткоина</b>\n"
        f"Курс: <b>{fmt(price)} 💰</b> за 1 BTC\n"
        f"Вам хватит на: {can:.8f} BTC\n\n"
        "✍️ <b>Введите количество биткоинов, которое хотите купить</b>\n"
        "Например: <code>0.01</code>"
    )


def btc_quote(uid: int, amount: float):
    """→ (текст, клавиатура) с расчётом стоимости и кнопками подтверждения."""
    if not 0 < amount <= 1000:
        return "Количество должно быть больше 0 и не больше 1000 BTC. Введите число ещё раз.", None
    price = btc_price()
    cost = int(amount * price)
    if cost <= 0:
        return "Слишком маленькое количество. Введите число побольше.", None
    bal = balance_of(uid)
    lines = [
        "🪙 <b>Подтвердите покупку</b>",
        f"Количество: <b>{amount:.8f} BTC</b>",
        f"Курс: {fmt(price)} 💰",
        f"К оплате: <b>{fmt(cost)} 💰</b>",
        f"Ваш баланс: {fmt(bal)} 💰",
    ]
    if bal < cost:
        lines.append(f"\n❌ Не хватает {fmt(cost - bal)} 💰. Введите меньшее количество.")
        return "\n".join(lines), kbd([[("⬅️ Назад", f"crypto:{uid}:refresh")]])
    return "\n".join(lines), kbd([
        [("✅ Подтвердить", f"crypto:{uid}:ok:{amount:.8f}:{price}"), ("❌ Отмена", f"crypto:{uid}:refresh")],
    ])


def btc_buy_now(uid: int, amount: float, quoted_price: int):
    """→ (успех, текст). Покупка по курсу из расчёта; если курс изменился — просим подтвердить заново."""
    price = btc_price()
    if price != quoted_price:
        return False, "📈 Курс изменился, пока вы думали. Проверьте новую цену:"
    cost = int(amount * price)
    if cost <= 0 or not charge(uid, cost):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    row = gpu_row(uid)
    now = int(time.time())
    accrued = max(0, now - row["last_mine"]) * gpu_btc_per_hour(row["gpus"]) / 3600
    db.execute("UPDATE gpu_farms SET btc=btc+?, last_mine=? WHERE user_id=?", (accrued + amount, now, uid))
    db.commit()
    return True, f"✅ Куплено <b>{amount:.8f} BTC</b> за {fmt(cost)} 💰\n👛 Баланс: {fmt(balance_of(uid))} 💰"


@command("купить_биткоин", "купитьбиткоин")
async def cmd_buy_btc(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    amount = parse_btc(args[0]) if args else None
    if amount is None:
        btc_waiting[uid] = (m.chat.id, time.time())
        await m.reply(btc_prompt_text(uid), reply_markup=kbd([[("⬅️ Назад", f"crypto:{uid}:refresh")]]))
        return
    text, markup = btc_quote(uid, amount)
    await m.reply(text, reply_markup=markup)


async def cb_crypto(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    row = gpu_row(uid)
    now = int(time.time())
    accrued = max(0, now - row["last_mine"]) * gpu_btc_per_hour(row["gpus"]) / 3600
    db.execute("UPDATE gpu_farms SET btc=btc+?, last_mine=? WHERE user_id=?", (accrued, now, uid))
    db.commit()
    note, toast, alert = "", None, False
    btc_waiting.pop(uid, None) if action != "buymenu" else None
    if action == "buymenu":
        btc_waiting[uid] = (c.message.chat.id, time.time())
        await safe_edit(c.message, btc_prompt_text(uid), kbd([[("⬅️ Назад", f"crypto:{uid}:refresh")]]))
        await safe_answer(c)
        return
    if action == "ok":
        amount, quoted = round(float(p[2]), 8), int(p[3])
        ok, msg_text = btc_buy_now(uid, amount, quoted)
        if not ok and msg_text.startswith("Не хватает"):
            await safe_answer(c, msg_text, True)
            return
        if ok:
            note = msg_text
        else:
            text, markup = btc_quote(uid, amount)
            await safe_edit(c.message, msg_text + "\n\n" + text, markup)
            await safe_answer(c)
            return
    if action == "rate":
        price, prev, updated = btc_state()
        delta = ((price / prev) - 1) * 100 if prev else 0
        trend = "📈" if delta > 0 else ("📉" if delta < 0 else "➖")
        note = f"{trend} <b>Текущий курс BTC</b>\n1 BTC = <b>{fmt(price)} 💰</b>\nИзменение: {delta:+.2f}%\nСледующее обновление через {fmt_time(max(0, updated + BTC_UPDATE_SEC - now))}"
    elif action == "buy":
        count = row["gpus"]
        cost = GPU_COSTS[count] if count < len(GPU_COSTS) else None
        if cost is None:
            toast, alert = "Достигнут лимит видеокарт", True
        elif not charge(uid, cost, "shop"):
            toast, alert = f"Не хватает денег. Нужно {fmt(cost)} 💰", True
        else:
            db.execute("UPDATE gpu_farms SET gpus=gpus+1 WHERE user_id=?", (uid,))
            db.commit()
            note = f"🖥 Видеокарта куплена!\nПотрачено: −{fmt(cost)} 💰\nБаланс: {fmt(balance_of(uid))} 💰"
    elif action == "sell":
        row = gpu_row(uid)
        price = btc_price()
        amount = row["btc"]
        earned = int(amount * price)
        if earned <= 0:
            toast = "Пока нечего продавать — копите BTC"
        else:
            db.execute("UPDATE gpu_farms SET btc=0 WHERE user_id=?", (uid,))
            db.commit()
            change_balance(uid, earned)
            note = (
                f"₿ Продажа завершена\nПродано: {amount:.8f} BTC\n"
                f"Получено: +{fmt(earned)} 💰\nТекущий баланс: {fmt(balance_of(uid))} 💰"
            )
    elif action == "refresh":
        price, _, updated = btc_state()
        toast = f"Курс: {fmt(price)} 💰 · следующее обновление через {fmt_time(max(0, updated + BTC_UPDATE_SEC - now))}"
    text, markup = crypto_view(uid, note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c, toast, alert)



# ───────────────────────── Оружие и ограбления ─────────────────────────
ROB_COOLDOWN = _env_int("ROB_COOLDOWN_MIN", 10) * 60   # пауза между ограблениями
ROB_SHIELD = 5 * 60                                    # после ограбления жертву 5 минут никто не трогает
ROB_MIN_TARGET = 1_000                                 # у кого меньше — грабить нечего
ROB_BASE_CHANCE = 35                                   # шанс при одинаковом оружии, %
ROB_STEP_CHANCE = 15                                   # +% за каждый уровень преимущества
ROB_MAX_CHANCE = 85
# (уровень, название, цена)
WEAPONS = [
    (0, "👊 Кулаки", 0), (1, "🔪 Нож", 15_000), (2, "🔫 Пистолет", 60_000),
    (3, "💥 Дробовик", 180_000), (4, "🔫 Автомат", 500_000), (5, "🚀 Гранатомёт", 1_500_000),
    (6, "🎯 Снайперка", 4_000_000), (7, "🔫 Пулемёт", 10_000_000), (8, "🔥 Огнемёт", 25_000_000),
    (9, "💣 Миномёт", 60_000_000), (10, "🛡 Танк", 150_000_000),
    (11, "🚁 Боевой вертолёт", 300_000_000), (12, "✈️ Штурмовик", 600_000_000), (13, "🚢 Эсминец", 1_200_000_000),
    (14, "🛩 Истребитель", 2_500_000_000), (15, "💣 Бомбардировщик", 5_000_000_000), (16, "🚀 Баллистическая ракета", 10_000_000_000),
    (17, "⚓ Крейсер", 20_000_000_000), (18, "🛳 Авианосец", 40_000_000_000), (19, "🤿 Атомная подлодка", 80_000_000_000),
    (20, "🛡 Бронетанковая дивизия", 150_000_000_000),
]


def weapon_of(u) -> tuple:
    lvl = u["weapon"] if u["weapon"] is not None else 0
    lvl = max(0, min(lvl, len(WEAPONS) - 1))
    return WEAPONS[lvl]


def rob_chance(mine: int, theirs: int) -> int:
    """Шанс успеха в %. 0 — грабить нельзя (у жертвы оружие лучше)."""
    if mine < theirs:
        return 0
    return min(ROB_MAX_CHANCE, ROB_BASE_CHANCE + ROB_STEP_CHANCE * (mine - theirs))


def weapons_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    cur = weapon_of(u)
    lines = ["🔫 <b>ОРУЖЕЙНАЯ</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend(["", f"Ваше оружие: <b>{cur[1]}</b> (ур. {cur[0]})  ·  👛 {fmt(u['balance'])}", ""])
    for lvl, name, cost in WEAPONS:
        mark = "✅" if lvl == cur[0] else ("▫️" if lvl < cur[0] else "▪️")
        lines.append(f"{mark} {name} — {'бесплатно' if cost == 0 else fmt(cost)}")
    lines.extend([
        "",
        "🥷 <b>Как грабить:</b> ответьте на сообщение игрока словом «ограбить». "
        f"Раз в {fmt_time(ROB_COOLDOWN)}, забираете часть его денег.",
        f"• у жертвы оружие лучше — <b>ограбить нельзя</b>",
        f"• оружие одинаковое — шанс <b>{ROB_BASE_CHANCE}%</b>",
        f"• ваше лучше на 1 / 2 / 3 ур. — <b>{rob_chance(1, 0)}% / {rob_chance(2, 0)}% / {rob_chance(3, 0)}%</b>",
        "• провал — штраф, он уходит жертве",
    ])
    rows = []
    if cur[0] + 1 < len(WEAPONS):
        nxt = WEAPONS[cur[0] + 1]
        rows.append([(f"🛒 Купить {nxt[1]} · {fmt(nxt[2])}", f"wp:{uid}:buy")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


def buy_weapon(uid: int, name: str):
    u = get_user(uid, name)
    cur = weapon_of(u)
    if cur[0] + 1 >= len(WEAPONS):
        return False, "У вас уже лучшее оружие"
    nxt = WEAPONS[cur[0] + 1]
    if not charge(uid, nxt[2]):
        return False, f"Не хватает денег. Нужно {fmt(nxt[2])} 💰"
    db.execute("UPDATE users SET weapon=? WHERE id=?", (nxt[0], uid))
    db.commit()
    return True, f"✅ Куплено: <b>{nxt[1]}</b> за {fmt(nxt[2])} 💰\nТеперь вы сильнее при ограблениях."


@command("weapons", "оружие", "оружейная", "магазин_оружия", "оружия")
async def cmd_weapons(m: Message, args: list, u: sqlite3.Row):
    note = ""
    if args and args[0].lower() in ("купить", "улучшить", "buy", "прокачать"):
        ok, note = buy_weapon(u["id"], u["name"])
        await m.reply(note)
        return
    text, markup = weapons_view(get_user(u["id"], u["name"]))
    await m.reply(text, reply_markup=markup)


async def cb_weapons(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    note = ""
    if action == "buy":
        ok, note = buy_weapon(uid, c.from_user.full_name)
        if not ok:
            await safe_answer(c, note, True)
            return
    text, markup = weapons_view(get_user(uid, c.from_user.full_name), note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


@command("rob", "ограбить", "грабить", "ограбление", "украсть", "грабануть", "обокрасть")
async def cmd_rob(m: Message, args: list, u: sqlite3.Row):
    usage = "🥷 Ответьте на сообщение игрока словом «ограбить». Оружие — в оружейной (/оружие)."
    target = m.reply_to_message.from_user if m.reply_to_message else None
    if target is None or target.is_bot or target.id == u["id"]:
        await m.reply(usage)
        return
    uid = u["id"]
    t = db.execute("SELECT * FROM users WHERE id=?", (target.id,)).fetchone()
    if t is None:
        await m.reply("Этот человек ещё не играет в бота — грабить некого.")
        return
    now = int(time.time())
    left = u["last_rob"] + ROB_COOLDOWN - now
    if left > 0:
        await m.reply(f"🕶 Вы ещё затаились. Следующее ограбление через <b>{fmt_time(left)}</b>.")
        return
    if t["rob_shield"] > now:
        await m.reply(f"🛡 {mention(t['id'], t['name'])} только что ограбили — он под защитой ещё {fmt_time(t['rob_shield'] - now)}.")
        return
    if t["balance"] < ROB_MIN_TARGET:
        await m.reply(f"У {mention(t['id'], t['name'])} меньше {fmt(ROB_MIN_TARGET)} 💰 — брать нечего.")
        return
    mine, theirs = weapon_of(u), weapon_of(t)
    chance = rob_chance(mine[0], theirs[0])
    if chance == 0:
        await m.reply(
            f"🚫 Не выйдет: у {mention(t['id'], t['name'])} оружие лучше.\n"
            f"Его: <b>{theirs[1]}</b> · ваше: <b>{mine[1]}</b>\nУлучшите оружие: /оружие"
        )
        return
    db.execute("UPDATE users SET last_rob=? WHERE id=?", (now, uid))
    db.commit()
    if random.uniform(0, 100) < chance:
        pct = random.randint(8, 15)
        loot = min(t["balance"] * pct // 100, 25_000 * (1 + mine[0]))
        loot = max(1, min(loot, balance_of(t["id"])))
        db.execute("UPDATE users SET balance=balance-? WHERE id=?", (loot, t["id"]))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (loot, uid))
        db.execute("UPDATE users SET rob_shield=? WHERE id=?", (now + ROB_SHIELD, t["id"]))
        db.commit()
        add_clan_war_points(uid, "robbery")
        await m.reply(
            f"🥷 <b>Ограбление удалось!</b>\n{mention(uid, u['name'])} ({mine[1]}) обчистил {mention(t['id'], t['name'])} "
            f"на <b>{fmt(loot)}</b> 💰\n🎯 Шанс был {chance}%  ·  👛 Ваш баланс: <b>{fmt(balance_of(uid))}</b>"
        )
    else:
        fine = min(balance_of(uid) // 20, 10_000)
        if fine > 0:
            db.execute("UPDATE users SET balance=balance-? WHERE id=?", (fine, uid))
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (fine, t["id"]))
            db.commit()
        await m.reply(
            f"🚔 <b>Провал!</b> {mention(uid, u['name'])} попался при попытке ограбить {mention(t['id'], t['name'])}.\n"
            f"💸 Штраф: <b>{fmt(fine)}</b> 💰 (выплачен жертве)\n🎯 Шанс был {chance}%"
        )


# ───────────────────────── Игры: меню ─────────────────────────


QUICK_GAMES = {
    "coin": ("🪙 Орёл или решка", ("🦅 Орёл", "👑 Решка"), "монетка 1к орёл"),
    "rps": ("✂️ Камень, ножницы, бумага", ("🪨 Камень", "✂️ Ножницы", "📄 Бумага"), "кнб 500 камень"),
}


def quick_ready(uid, bet):
    if bet != 0 and not MIN_BET <= bet <= MAX_MONEY:
        return f"Ставка от {fmt(MIN_BET)} до {fmt(MAX_MONEY)}."
    balance = balance_of(uid)
    if balance < bet:
        return f"Не хватает монет. Баланс · {fmt(balance)}"
    if balance + bet >= 2**63:
        return "Слишком большая сумма для выплаты."
    return ""


def quick_start(uid, mode, bet):
    token = secrets.token_hex(6)
    with db:
        db.execute("""INSERT INTO quick_games(user_id,mode,token,bet) VALUES(?,?,?,?)
                      ON CONFLICT(user_id,mode) DO UPDATE SET token=excluded.token,bet=excluded.bet""",
                   (uid, mode, token, bet))
    return token


def quick_view(uid, mode, bet=0, notice=""):
    title, choices, example = QUICK_GAMES[mode]
    token = quick_start(uid, mode, bet)
    row = db.execute("SELECT * FROM quick_games WHERE user_id=? AND mode=?", (uid, mode)).fetchone()
    lines = [f"<b>{title}</b>"]
    if notice:
        lines.extend(["", notice])
    lines += ["", f"💰 Баланс · {fmt(balance_of(uid))}",
              f"🏆 Побед {row['wins']} · поражений {row['losses']} · ничьих {row['draws']}",
              f"🔥 Серия {row['streak']} · рекорд {row['best']}", "",
              "Шансы 50/50. Выплата ×2." if mode == "coin" else "Победа ×2. При ничьей ставка остаётся у вас.",
              f"Своя ставка · <code>{example}</code>", "",
              f"Ваш ход · <b>{fmt(bet)} монет</b>" if bet else "Ваш ход · <b>без ставки</b>"]
    prefix = f"qg:{uid}:{mode}"
    rows = [[(label, f"{prefix}:play:{token}:{i}") for i, label in enumerate(choices)]]
    rows += chunk([(fmt(value), f"{prefix}:bet:{value}") for value in BET_PRESETS], 3)
    rows.append([("Без ставки", f"{prefix}:bet:0"), ("🎮 Игры", f"nav:{uid}:games")])
    return "\n".join(lines), kbd(rows)


def quick_play(uid, mode, token, pick):
    title, choices, _ = QUICK_GAMES[mode]
    if not 0 <= pick < len(choices):
        return None, "Выберите ход из меню."
    with db:
        cur = db.execute("""UPDATE quick_games SET token='' WHERE user_id=? AND mode=?
                            AND token=? AND token!=''""", (uid, mode, token))
        if not cur.rowcount:
            return None, "Этот раунд закрыт. Используйте последнее меню."
        bet = db.execute("SELECT bet FROM quick_games WHERE user_id=? AND mode=?", (uid, mode)).fetchone()[0]
        error = quick_ready(uid, bet)
        if error:
            return 0, error
        rolled = secrets.randbelow(len(choices))
        if mode == "coin":
            result = 1 if pick == rolled else -1
            detail = f"Выпало {choices[rolled]} · ваш выбор {choices[pick]}"
        else:
            result = (0, 1, -1)[(rolled - pick) % 3]
            detail = f"Вы · {choices[pick]}\nБот · {choices[rolled]}"
        delta = bet * result
        db.execute("UPDATE users SET balance=balance+?,games=games+1 WHERE id=?", (delta, uid))
        db.execute("""UPDATE quick_games SET wins=wins+?,losses=losses+?,draws=draws+?,
                      best=MAX(best,streak+?),streak=CASE WHEN ?=-1 THEN 0 ELSE streak+? END
                      WHERE user_id=? AND mode=?""",
                   (result == 1, result == -1, result == 0, result == 1, result, result == 1, uid, mode))
    if delta > 0:
        record_try("win_big", uid, delta, title)
    outcome = {1: "🎉 Победа", 0: "🤝 Ничья", -1: "💨 Проигрыш"}[result]
    if delta:
        outcome += f" · {'+' if delta > 0 else '−'}{fmt(abs(delta))} 💰"
    return bet, f"{detail}\n<b>{outcome}</b>"


async def quick_command(m, args, u, mode):
    uid = u["id"]
    _, choices, example = QUICK_GAMES[mode]
    moves = [label.split()[1].lower().replace("ё", "е") for label in choices]
    words = [arg.lower().replace("ё", "е") for arg in args]
    pick = None
    if words and words[0] in moves:
        pick = moves.index(words.pop(0))
    elif words and words[-1] in moves:
        pick = moves.index(words.pop())
    bet = parse_amount(words[0], u["balance"]) if words else 0
    if len(words) > 1 or bet is None or (words and not bet):
        return await m.reply(f"Пример · <code>{example}</code>. Для игры без ставки пропустите сумму.")
    error = quick_ready(uid, bet)
    if error:
        return await m.reply(error)
    note = ""
    if pick is not None:
        token = quick_start(uid, mode, bet)
        _, note = quick_play(uid, mode, token, pick)
    text, markup = quick_view(uid, mode, bet, note)
    await m.reply(text, reply_markup=markup)


@command("coin", "монетка", "монета")
async def cmd_coin(m, args, u):
    await quick_command(m, args, u, "coin")


@command("rps", "кнб")
async def cmd_rps(m, args, u):
    await quick_command(m, args, u, "rps")


async def cb_quick(c, p):
    uid, mode, action = int(p[0]), p[1], p[2]
    if not await owner_check(c, uid):
        return
    if mode not in QUICK_GAMES:
        return await safe_answer(c)
    note = ""
    if action == "bet":
        bet = int(p[3])
        error = quick_ready(uid, bet)
        if error:
            return await safe_answer(c, error, True)
    elif action == "play":
        bet, note = quick_play(uid, mode, p[3], int(p[4]))
        if bet is None:
            return await safe_answer(c, note, True)
    else:
        return await safe_answer(c)
    text, markup = quick_view(uid, mode, bet, note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


def games_view(u: sqlite3.Row):
    uid = u["id"]
    text = (
        f"🎮 <b>Игры</b>\n💰 Баланс: <b>{fmt(u['balance'])}</b>\n\n"
        "🪙 Монетка и ✂️ камень, ножницы, бумага — бесплатно или со ставкой ×2\n"
        "🎰 Слоты — до x2 (пара x1.25, три в ряд x1.75, три семёрки x2)\n🎡 Рулетка — цвет x2 · точное число x36 через /roulette 100 7\n"
        f"🎲 Кубик — чётное/нечётное x{DICE_PAYOUT:g}\n"
        f"💥 Все или ничего — шанс {int(ALLIN_WIN_CHANCE * 100)}%, выигрыш x2\n"
        "⚔️ Дуэль — на ставку против другого игрока"
    )
    rows = [
        [("🪙 Орёл или решка", f"qg:{uid}:coin:bet:0"), ("✂️ КНБ", f"qg:{uid}:rps:bet:0")],
        [("🎰 Слоты", f"g:{uid}:slots"), ("🎡 Рулетка", f"g:{uid}:roul")],
        [("🎲 Кубик", f"g:{uid}:dice"), ("💥 Все или ничего", f"g:{uid}:allin")],
        [("⚔️ Дуэль", f"g:{uid}:duel")],
        [("🕹 Аркада без ставок", f"nav:{uid}:arcade")],
    ]
    return text, kbd(rows + nav_rows(uid))


@command("games", "игры", "игра", "играть", "развлечения")
async def cmd_games(m: Message, args: list, u: sqlite3.Row):
    text, markup = games_view(u)
    await m.reply(text, reply_markup=markup)


# ───────────────────────── Казино: слоты ─────────────────────────


async def run_slots(msg: Message, uid: int, bet: int) -> None:
    if not charge(uid, bet):
        await msg.answer("Не хватает денег.")
        return
    bump_games(uid)
    dice = await msg.answer_dice(emoji="🎰")
    await asyncio.sleep(2.6)
    v = dice.dice.value - 1
    reels = (v % 4, (v // 4) % 4, (v // 16) % 4)
    line = " ".join(SLOT_SYMBOLS[i] for i in reels)
    if reels[0] == reels[1] == reels[2]:
        if reels[0] == 3:
            win, title = bet * 2, "🎉 Три семёрки! x2"
        else:
            win, title = bet * 175 // 100, "✨ Три в ряд! x1.75"
    elif len(set(reels)) == 2:
        win = bet * 125 // 100
        title = "Пара — x1.25"
    else:
        win = 0
        title = "Мимо"
    if win:
        change_balance(uid, win)
    net = win - bet
    if net > 0:
        record_try("win_big", uid, net, "слоты")
    sign = "+" if net >= 0 else "−"
    text = f"{line}\n{title}\n{sign}{fmt(abs(net))} · баланс: <b>{fmt(balance_of(uid))}</b>{broke_hint(uid)}"
    markup = kbd([[(f"🔁 Ещё раз · {fmt(bet)}", f"sl:{uid}:{bet}")], [("🎮 Игры", f"g:{uid}:menu")]])
    await dice.reply(text, reply_markup=markup)


@command("casino", "казино", "слоты", "slots", "слот", "автомат")
async def cmd_casino(m: Message, args: list, u: sqlite3.Row):
    bet = await get_bet(m, args, u, "Использование: /casino [ставка] — или откройте /games")
    if bet is None:
        return
    await run_slots(m, u["id"], bet)


# ───────────────────────── Казино: рулетка ─────────────────────────


def roulette_play(uid: int, bet: int, kind: str, number):
    """→ текст результата или None, если не хватило денег."""
    if kind == "number" and bet > (2**63 - 1 - balance_of(uid)) // 35:
        return "Ставка слишком велика для выплаты x36."
    if not charge(uid, bet):
        return None
    bump_games(uid)
    spin = 0 if kind != "number" and random.random() < ROULETTE_HOUSE else random.randint(0, 36)   # «зеро казино»: лишние 7% в пользу заведения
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
    if net > 0:
        record_try("win_big", uid, net, "рулетка")
    text = f"🎯 Выпало: {color} <b>{spin}</b>\n"
    text += f"🎉 Выигрыш: +{fmt(net)}" if win else f"😢 Проигрыш: −{fmt(bet)}"
    return f"{text}\nБаланс: <b>{fmt(balance_of(uid))}</b>{broke_hint(uid)}"


@command("roulette", "рулетка", "рул", "рулет")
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


@command("duel", "дуэль", "драка", "дуэли")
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


# ───────────────────────── Лотерея (в магазине) ─────────────────────────
LOTTERY_PRICE = 25_000        # цена билета (1 билет на игрока за розыгрыш)
LOTTERY_PERIOD = 24 * 3600    # розыгрыш раз в сутки
LOTTERY_CUT = 0.10            # доля фонда, которая сгорает при выплате


def lottery_current(now: int = None):
    now = int(time.time()) if now is None else now
    row = db.execute("SELECT * FROM lottery_rounds WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        db.execute("INSERT INTO lottery_rounds(started,ends) VALUES(?,?)", (now, now + LOTTERY_PERIOD))
        db.commit()
        row = db.execute("SELECT * FROM lottery_rounds WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()
    return row


def lottery_has_ticket(uid: int, round_id: int) -> bool:
    return db.execute("SELECT 1 FROM lottery_tickets WHERE round_id=? AND user_id=?", (round_id, uid)).fetchone() is not None


def lottery_buy(uid: int):
    now = int(time.time())
    rnd = lottery_current(now)
    if rnd["ends"] <= now:
        return False, "Идёт подведение итогов — билеты появятся через минуту."
    if lottery_has_ticket(uid, rnd["id"]):
        return False, "Билет на этот розыгрыш у вас уже есть. Итоги через " + fmt_time(rnd["ends"] - now)
    if not charge(uid, LOTTERY_PRICE):
        return False, f"Не хватает денег. Билет стоит {fmt(LOTTERY_PRICE)} 💰"
    try:
        db.execute("INSERT INTO lottery_tickets(round_id,user_id,bought) VALUES(?,?,?)", (rnd["id"], uid, now))
    except sqlite3.IntegrityError:
        change_balance(uid, LOTTERY_PRICE)
        return False, "Билет уже куплен."
    db.execute("UPDATE lottery_rounds SET tickets=tickets+1 WHERE id=?", (rnd["id"],))
    db.commit()
    lottery_pot_add(LOTTERY_PRICE)
    return True, f"🎟 Билет куплен! Итоги через {fmt_time(rnd['ends'] - now)}."


def lottery_draw(now: int = None):
    """Если сутки вышли — случайный победитель среди купивших билет; приз — весь фонд минус комиссия.
    Без билетов фонд переносится. → id разыгранного раунда или None."""
    now = int(time.time()) if now is None else now
    rnd = db.execute("SELECT * FROM lottery_rounds WHERE status='open' AND ends<=? ORDER BY id LIMIT 1", (now,)).fetchone()
    if rnd is None:
        return None
    players = [r["user_id"] for r in db.execute("SELECT user_id FROM lottery_tickets WHERE round_id=?", (rnd["id"],)).fetchall()]
    cur = db.execute("UPDATE lottery_rounds SET status='drawn' WHERE id=? AND status='open'", (rnd["id"],))
    if cur.rowcount != 1:
        return None
    if players:
        winner = random.choice(players)
        pot = lottery_pot()
        prize = int(pot * (1 - LOTTERY_CUT))
        db.execute("UPDATE settings SET value='0' WHERE key='lottery_pot'")
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (prize, winner))
        db.execute("UPDATE lottery_rounds SET winner_id=?, prize=? WHERE id=?", (winner, prize, rnd["id"]))
        db.commit()
        econ_add("lottery_win", prize)
        record_try("lottery", winner, prize)
        econ_add("sink_lottery_cut", pot - prize)
    else:
        db.execute("UPDATE lottery_rounds SET notified=1 WHERE id=?", (rnd["id"],))
        db.commit()
    db.execute("INSERT INTO lottery_rounds(started,ends) VALUES(?,?)", (now, now + LOTTERY_PERIOD))
    db.commit()
    return rnd["id"]


def lottery_view(uid: int, notice: str = ""):
    now = int(time.time())
    rnd = lottery_current(now)
    pot = lottery_pot()
    mine = lottery_has_ticket(uid, rnd["id"])
    last = db.execute("SELECT r.prize, r.tickets, u.name FROM lottery_rounds r JOIN users u ON u.id=r.winner_id "
                      "WHERE r.status='drawn' AND r.winner_id IS NOT NULL ORDER BY r.id DESC LIMIT 1").fetchone()
    lines = ["🎟 <b>ЛОТЕРЕЯ</b>"]
    if notice:
        lines += ["", notice]
    lines += ["",
              f"💰 Призовой фонд: <b>{fmt(pot)}</b> (налоги игроков + билеты)",
              f"🏆 Победитель получит: <b>{fmt(int(pot * (1 - LOTTERY_CUT)))}</b> (−{int(LOTTERY_CUT * 100)}% комиссия)",
              f"🎫 Билет: <b>{fmt(LOTTERY_PRICE)}</b> · один билет на игрока за розыгрыш",
              f"👥 Куплено билетов: <b>{rnd['tickets']}</b>",
              f"⏳ Итоги через: <b>{fmt_time(max(0, rnd['ends'] - now))}</b> — победитель выбирается случайно среди купивших",
              f"Ваш билет: {'✅ куплен' if mine else '❌ нет'}"]
    if last:
        lines += ["", f"Прошлый розыгрыш: {html.escape(last['name'])} выиграл {fmt(last['prize'])} 💰 (билетов: {last['tickets']})"]
    keys = []
    if not mine:
        keys.append([(f"🎟 Купить билет · {fmt(LOTTERY_PRICE)}", f"lt:{uid}:buy")])
    if uid in ADMIN_IDS:
        keys.append([("🛠 −1 млн", f"lt:{uid}:atake:1000000"), ("🛠 −50%", f"lt:{uid}:ahalf"), ("🛠 Обнулить фонд", f"lt:{uid}:azero")])
        lines += ["", "🛠 Админ: убрать конкретную сумму — <code>/lotterytake 5кк</code>"]
    keys.append([("⬅️ Магазин", f"nav:{uid}:store"), ("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(keys)


@command("lotterytake", "лотерея_убрать", "убрать_из_лотереи")
async def cmd_lotterytake(m: Message, args: list, u: sqlite3.Row):
    """Админ: /lotterytake 5кк — убрать сумму из призового фонда; «все» — обнулить фонд."""
    if u["id"] not in ADMIN_IDS:
        return
    pot = lottery_pot()
    amount = parse_amount(args[0], pot) if args else None
    if amount is None or amount <= 0:
        await m.reply(f"Использование: <code>/lotterytake сумма</code> (или «все»). Сейчас в фонде: <b>{fmt(pot)}</b> 💰")
        return
    taken = lottery_pot_take(amount)
    await m.reply(f"✅ Из призового фонда убрано <b>{fmt(taken)}</b> 💰. В фонде осталось: <b>{fmt(lottery_pot())}</b>")


@command("lottery", "лотерея", "лото", "билет")
async def cmd_lottery(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    if m.chat.type not in ("group", "supergroup"):
        await m.reply("🎟 Лотерея работает только в группах. Откройте /lottery в групповом чате.")
        return
    if args and args[0].lower() in ("buy", "купить", "куплю"):
        ok, note = lottery_buy(uid)
        text, markup = lottery_view(uid, note)
    else:
        text, markup = lottery_view(uid)
    await m.reply(text, reply_markup=markup)


async def cb_lottery(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if c.message.chat.type not in ("group", "supergroup"):
        await safe_answer(c, "Лотерея работает только в группах", True)
        return
    get_user(uid, c.from_user.full_name)
    note = ""
    if action == "buy":
        ok, note = lottery_buy(uid)
        if not ok:
            await safe_answer(c, note, True)
            return
    elif action in ("atake", "ahalf", "azero"):
        if uid not in ADMIN_IDS:
            await safe_answer(c, "Только для админов", True)
            return
        want = {"atake": int(p[2]) if len(p) > 2 and p[2].isdigit() else 0, "ahalf": lottery_pot() // 2, "azero": lottery_pot()}[action]
        note = f"🛠 Из фонда убрано {fmt(lottery_pot_take(want))} 💰"
    text, markup = lottery_view(uid, note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


async def lottery_loop(bot: Bot) -> None:
    """Каждую минуту: проводит розыгрыш, когда сутки вышли, и сообщает участникам итоги."""
    while True:
        await asyncio.sleep(60)
        try:
            lottery_draw()
            rows = db.execute("SELECT r.*, u.name wn FROM lottery_rounds r JOIN users u ON u.id=r.winner_id "
                              "WHERE r.status='drawn' AND r.notified=0 AND r.winner_id IS NOT NULL LIMIT 5").fetchall()
            for r in rows:
                db.execute("UPDATE lottery_rounds SET notified=1 WHERE id=?", (r["id"],))
                db.commit()
                ids = [x["user_id"] for x in db.execute("SELECT user_id FROM lottery_tickets WHERE round_id=? LIMIT 300", (r["id"],)).fetchall()]
                for pid in ids:
                    text = (f"🎉 Вы выиграли в лотерее <b>{fmt(r['prize'])}</b> 💰!" if pid == r["winner_id"] else
                            f"🎟 Итоги лотереи: победил {html.escape(r['wn'])} — <b>{fmt(r['prize'])}</b> 💰. Новый билет — в разделе «Магазин».")
                    try:
                        await bot.send_message(pid, text)
                    except Exception as exc:
                        logging.info("Лотерея: не удалось уведомить %s: %s", pid, exc)
        except Exception:
            logging.exception("Ошибка цикла лотереи")


# ───────────────────────── Банк и вклады ─────────────────────────
BANK_HOUR_RATE = 0.06                        # прибыль 6% за час
BANK_LOCK = 3600                             # вклад открывается на 1 час
BANK_TERMS = {1: BANK_HOUR_RATE}             # ключ — часы (старые вклады со своей ставкой работают как раньше)
BANK_MAX_TOTAL = 5_000_000                   # сумма всех активных вкладов не больше
bank_waiting = {}                            # uid -> (chat_id, время): ждём сумму депозита обычным сообщением


def bank_terms_text() -> str:
    return f"+{BANK_HOUR_RATE * 100:g}% в час (вклад на 1 час)"


def bank_room(uid: int) -> int:
    used = db.execute("SELECT COALESCE(SUM(amount),0) AS n FROM bank_deposits WHERE user_id=? AND claimed=0", (uid,)).fetchone()["n"]
    return max(0, BANK_MAX_TOTAL - used)


def bank_deposits(uid: int, active_only: bool = True):
    query = "SELECT * FROM bank_deposits WHERE user_id=?"
    args = [uid]
    if active_only:
        query += " AND claimed=0"
    query += " ORDER BY matures ASC, id ASC"
    return db.execute(query, args).fetchall()


def bank_open(uid: int, amount: int):
    """Открывает вклад на 1 час под 6%. → (ok, текст)."""
    if amount is None or amount < 100:
        return False, "Минимальный вклад — 100 💰."
    if amount > MAX_MONEY:
        return False, "Слишком большая сумма."
    if amount > bank_room(uid):
        return False, f"🏦 Лимит вкладов: {fmt(BANK_MAX_TOTAL)}. Свободно: {fmt(bank_room(uid))}."
    if not charge(uid, amount):
        return False, "❌ Недостаточно денег для вклада."
    now = int(time.time())
    cur = db.execute("INSERT INTO bank_deposits(user_id,amount,rate,created,matures) VALUES(?,?,?,?,?)",
                     (uid, amount, BANK_HOUR_RATE, now, now + BANK_LOCK))
    db.commit()
    profit = int(amount * BANK_HOUR_RATE)
    tax = int(profit * tax_rate("bank"))
    return True, (f"🏦 Вклад #{cur.lastrowid} открыт на 1 час: <b>{fmt(amount)}</b> 💰\n"
                  f"К получению: <b>{fmt(amount + profit - tax)}</b>"
                  + (f" (налог {tax_pct('bank')}% с прибыли: −{fmt(tax)})" if tax else ""))


def bank_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    now = int(time.time())
    rows = bank_deposits(uid)
    active = [r for r in rows if r["matures"] > now]
    ready = [r for r in rows if r["matures"] <= now]
    lines = ["🏦 <b>Банк и вклады</b>"]
    if notice:
        lines += ["", notice]
    lines += [
        "",
        f"💰 Деньги на руках: <b>{fmt(balance_of(uid))}</b>",
        f"📈 Доходность: <b>{BANK_HOUR_RATE * 100:g}% в час</b> (вклад на 1 час)",
        f"🧾 Налог на прибыль: <b>{tax_pct('bank')}%</b>" + (" — с процентов при снятии" if tax_pct("bank") else ""),
        f"📂 Активных: <b>{len(active)}</b> · готово к снятию: <b>{len(ready)}</b>",
        f"Свободный лимит вкладов: {fmt(bank_room(uid))}",
        "",
        "✍️ <b>Введите сумму на депозит</b> (например 5000, 10к, все)",
    ]
    keys = []
    if rows:
        lines.append("\n<b>Ваши вклады:</b>")
        for r in rows:
            profit = int(r["amount"] * r["rate"])
            total = r["amount"] + profit - int(profit * tax_rate("bank"))
            if r["matures"] <= now:
                lines.append(f"#{r['id']} · {fmt(r['amount'])} → <b>{fmt(total)}</b> · готов к снятию")
                keys.append([(f"💸 Забрать #{r['id']} · {fmt(total)}", f"bank:{uid}:claim:{r['id']}:0")])
            else:
                lines.append(f"#{r['id']} · {fmt(r['amount'])} → {fmt(total)} · ещё {fmt_time(r['matures'] - now)}")
    keys.append([("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(keys)


@command("bank", "банк", "вклады", "банка")
async def cmd_bank(m: Message, args: list, u: sqlite3.Row):
    text, markup = bank_view(u)
    bank_waiting[u["id"]] = (m.chat.id, time.time())
    await m.reply(text, reply_markup=markup)


@command("deposit", "вклад", "вложить", "депозит")
async def cmd_deposit(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    action = args[0].lower() if args else ""
    if action in ("снять", "вывести", "забрать"):
        if len(args) < 2:
            await m.reply("Формат: <code>депозит снять сумма</code>. Снять можно только созревшие вклады.")
            return
        amount = parse_amount(args[1], 0)
        if not amount:
            await m.reply("Укажите сумму, например: <code>депозит снять 10к</code>.")
            return
        now = int(time.time())
        deposits = db.execute(
            "SELECT * FROM bank_deposits WHERE user_id=? AND claimed=0 AND matures<=? ORDER BY matures,id",
            (uid, now),
        ).fetchall()
        available = sum(r["amount"] + int(r["amount"] * r["rate"]) for r in deposits)
        if available < amount:
            await m.reply(f"Недостаточно созревших вкладов. Доступно к снятию: {fmt(available)} 💰")
            return
        remaining, payout, profit_sum = amount, 0, 0
        db.execute("BEGIN IMMEDIATE")
        try:
            for dep in deposits:
                if remaining <= 0:
                    break
                principal = dep["amount"]
                full_value = principal + int(principal * dep["rate"])
                take_principal = principal if remaining >= full_value else min(principal, max(1, int(remaining / (1 + dep["rate"]))))
                take_profit = int(take_principal * dep["rate"])
                actual = take_principal + take_profit
                while actual > remaining and take_principal > 1:
                    take_principal -= 1
                    take_profit = int(take_principal * dep["rate"])
                    actual = take_principal + take_profit
                left_principal = principal - take_principal
                db.execute(
                    "UPDATE bank_deposits SET amount=?, claimed=? WHERE id=? AND user_id=?",
                    (left_principal, 1 if left_principal <= 0 else 0, dep["id"], uid),
                )
                payout += actual
                profit_sum += take_profit
                remaining -= actual
            bank_tax = take_tax("bank", profit_sum)
            payout -= bank_tax
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (payout, uid))
            db.commit()
            econ_add("bank_interest", profit_sum)
        except Exception:
            db.rollback()
            raise
        await m.reply(f"🏦 Снято со вкладов: <b>+{fmt(payout)}</b> 💰{tax_note('bank', bank_tax)}\nБаланс: <b>{fmt(balance_of(uid))}</b>")
        return

    if action in ("положить", "внести", "открыть"):
        args = args[1:]
    if not args:
        text, markup = bank_view(u)
        bank_waiting[uid] = (m.chat.id, time.time())
        await m.reply(text, reply_markup=markup)
        return
    amount = parse_amount(args[0], balance_of(uid))
    ok, msg = bank_open(uid, amount)
    await m.reply(msg)


async def cb_bank(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    note, alert = None, False
    if action == "new":  # кнопки старых сообщений: вклад на 1 час
        ok, note = bank_open(uid, int(p[2]))
        alert = not ok
        note = re.sub(r"<[^>]+>", "", note)
    elif action == "claim":
        dep_id = int(p[2])
        row = db.execute("SELECT * FROM bank_deposits WHERE id=? AND user_id=? AND claimed=0", (dep_id, uid)).fetchone()
        if row is None:
            note, alert = "Вклад не найден или уже забран", True
        elif row["matures"] > int(time.time()):
            note, alert = "Срок вклада ещё не закончился", True
        else:
            profit = int(row["amount"] * row["rate"])
            bank_tax = take_tax("bank", profit)
            total = row["amount"] + profit - bank_tax
            cur = db.execute("UPDATE bank_deposits SET claimed=1 WHERE id=? AND user_id=? AND claimed=0", (dep_id, uid))
            if cur.rowcount:
                change_balance(uid, total)
                econ_add("bank_interest", profit)
                note = cash_receipt(uid, total, f"🏦 <b>Вклад #{dep_id} закрыт</b>" + tax_note("bank", bank_tax))
            else:
                note, alert = "Вклад уже забран", True
    else:
        await safe_answer(c)
        return
    text, markup = bank_view(get_user(uid, c.from_user.full_name))
    bank_waiting[uid] = (c.message.chat.id, time.time())
    if note and "Получено:" in note and not alert:
        text = note + "\n\n" + text
        note = None
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note, alert)


# ───────────────────────── Бизнесы ─────────────────────────
# Налог BIZ_TAX_RATE удерживается автоматически при сборе прибыли (без «долгов» и блокировок кнопок).


def biz_rows(uid: int) -> list:
    rows = db.execute("SELECT * FROM biz WHERE user_id=?", (uid,)).fetchall()
    rows = [r for r in rows if r["biz_id"] in BIZ_BY_ID]
    return sorted(rows, key=lambda r: BIZ_ORDER.get(r["biz_id"], 99))


def get_biz(uid: int, bid: str):
    return db.execute("SELECT * FROM biz WHERE user_id=? AND biz_id=?", (uid, bid)).fetchone()


def hourly(row: sqlite3.Row) -> int:
    """Доход в час до налога (с учётом уровня и множителя BIZ_INCOME_MULT)."""
    item = BIZ_BY_ID.get(row["biz_id"])
    if not item:
        return 0
    income = item[3] * BIZ_INCOME_MULT * row["level"]
    if player_class(row["user_id"]) == "businessman":
        income = int(income * 1.10)
    return income


def cap_hours(row: sqlite3.Row) -> int:
    return BIZ_MANAGER_HOURS if row["manager"] else BIZ_BASE_HOURS


def pending_gross(row: sqlite3.Row, now: int) -> int:
    hours = min(max(now - row["last_collect"], 0) / 3600, cap_hours(row))
    return int(hourly(row) * hours)


def tax_of(gross: int) -> int:
    return int(gross * tax_rate("biz"))


def pending_income(row: sqlite3.Row, now: int) -> int:
    """Накоплено к сбору — уже за вычетом налога."""
    gross = pending_gross(row, now)
    return gross - tax_of(gross)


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


def collect_rows(uid: int, bid: str = None):
    """Забирает накопленную прибыль. → (получено после налога, удержанный налог)."""
    now = int(time.time())
    rows = [get_biz(uid, bid)] if bid else biz_rows(uid)
    rows = [r for r in rows if r is not None and r["biz_id"] in BIZ_BY_ID]
    gross = 0
    for r in rows:
        g = pending_gross(r, now)
        if g > 0:  # таймер сдвигаем только там, где что-то реально набежало (иначе копейки пропадут)
            gross += g
            db.execute("UPDATE biz SET last_collect=? WHERE user_id=? AND biz_id=?", (now, uid, r["biz_id"]))
    tax = tax_of(gross)
    net = gross - tax
    net *= potion_multiplier(uid, "money", now)
    db.commit()
    if net:
        change_balance(uid, net)
        econ_add("biz", net + tax)
        econ_add("tax_biz", tax)
        lottery_pot_add(tax)
    return net, tax


def biz_main_view(u: sqlite3.Row):
    uid = u["id"]
    now = int(time.time())
    rows = biz_rows(uid)
    gross = sum(pending_gross(r, now) for r in rows)
    net = gross - tax_of(gross)
    income = sum(hourly(r) for r in rows)
    lines = [
        "🏢 <b>Мои бизнесы</b>",
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>",
        f"📊 Владение: <b>{len(rows)}/{len(BUSINESSES) - int(not winter() and not get_biz(uid, 'tree'))}</b>",
    ]
    if rows:
        lines.append(f"📈 Доход: {fmt(income)}/ч · 🧾 налог {tax_pct('biz')}% удерживается при сборе")
        lines.append(f"📦 Накоплено: <b>{fmt(net)}</b> 💰 (после налога)\n")
        for r in rows:
            title = BIZ_BY_ID[r["biz_id"]][1]
            mgr = " 🧑‍💼" if r["manager"] else ""
            lines.append(f"{title} · ур. {r['level']}{mgr} · {fmt(hourly(r))}/ч\n   {storage_bar(r, now)}")
    else:
        lines.append("\nУ вас пока нет бизнесов. Загляните в магазин и купите первый 👇")
    keys = []
    if net > 0:
        keys.append([(f"💰 Собрать всё · {fmt(net)}", f"biz:{uid}:colall:0")])
    keys.append([("🛒 Магазин бизнесов", f"biz:{uid}:shop:0")])
    owned = [(f"{BIZ_BY_ID[r['biz_id']][1]} · ур.{r['level']}", f"biz:{uid}:card:{r['biz_id']}") for r in rows]
    keys += chunk(owned, 2)
    return "\n".join(lines), kbd(keys + nav_rows(uid))


BIZ_SHOP_PAGE = 5


def biz_shop_view(u: sqlite3.Row, page: int = 0):
    uid = u["id"]
    owned_ids = {r["biz_id"] for r in biz_rows(uid)}
    avail = [b for b in BUSINESSES if b[0] not in owned_ids and (b[0] != "tree" or winter())]
    lines = ["🛒 <b>Магазин бизнесов</b>", f"💰 Баланс: <b>{fmt_money(u['balance'])}</b>", ""]
    keys = []
    pages = max(1, -(-len(avail) // BIZ_SHOP_PAGE))
    page = max(0, min(page, pages - 1))
    for bid, title, price, inc in avail[page * BIZ_SHOP_PAGE:(page + 1) * BIZ_SHOP_PAGE]:
        per_hour = inc * BIZ_INCOME_MULT
        net = per_hour * (1 - tax_rate("biz"))
        payback = f"окупается ~{price / net:.0f} ч" if net else "нет дохода после налога"
        lines.append(f"{title} — <b>{fmt_money(price)}</b> · {fmt_short(per_hour)}/ч · {payback}")
        keys.append([(f"🛒 {title} · {fmt_short(price)}", f"biz:{uid}:buy:{bid}")])
    if pages > 1:
        lines.append(f"\n<i>Страница {page + 1} из {pages}</i>")
        nav = []
        if page > 0:
            nav.append(("⬅️", f"biz:{uid}:shop:{page - 1}"))
        if page < pages - 1:
            nav.append(("➡️", f"biz:{uid}:shop:{page + 1}"))
        keys.append(nav)
    if not avail:
        lines.append("Вы владеете всеми бизнесами! 🏆")
    keys.append([("⬅️ Мои бизнесы", f"biz:{uid}:main:0"), ("🏠 Меню", f"nav:{uid}:profile")])
    return "\n".join(lines), kbd(keys)


def biz_card_view(u: sqlite3.Row, bid: str):
    uid = u["id"]
    row = get_biz(uid, bid)
    if row is None:
        return biz_main_view(u)
    _, title, price, inc = BIZ_BY_ID[bid]
    now = int(time.time())
    lvl = row["level"]
    gross = pending_gross(row, now)
    tax = tax_of(gross)
    net = gross - tax
    lines = [
        f"{title} · уровень {lvl}/{MAX_BIZ_LEVEL}",
        f"💰 Баланс: <b>{fmt(u['balance'])}</b>\n",
        f"📈 Доход: {fmt(hourly(row))}/ч (налог {tax_pct('biz')}%)",
        f"📦 Накоплено: <b>{fmt(net)}</b> (налог {fmt(tax)})\n   {storage_bar(row, now)}",
        f"🧑‍💼 Менеджер: {'нанят — копит до ' + str(BIZ_MANAGER_HOURS) + ' ч' if row['manager'] else 'нет — копит до ' + str(BIZ_BASE_HOURS) + ' ч'}",
    ]
    keys = []
    if net > 0:
        keys.append([(f"💰 Собрать · {fmt(net)}", f"biz:{uid}:col:{bid}")])
    if lvl < MAX_BIZ_LEVEL:
        cost = upgrade_cost(price, lvl)
        lines.append(f"⬆️ Улучшение до {lvl + 1} ур.: {fmt(cost)} (доход +{fmt(inc * BIZ_INCOME_MULT)}/ч)")
        keys.append([(f"⬆️ Улучшить до {lvl + 1} ур. · {fmt(cost)}", f"biz:{uid}:up:{bid}")])
    else:
        lines.append("⭐ Максимальный уровень")
    if not row["manager"]:
        keys.append([(f"🧑‍💼 Нанять менеджера · {fmt(price)}", f"biz:{uid}:mgr:{bid}")])
    lines.append(f"💸 Цена продажи: {fmt(sell_value(row))}")
    keys.append([("💸 Продать бизнес", f"biz:{uid}:sell:{bid}")])  # отдельным рядом — чтобы не нажать вместо «Назад»
    keys.append([("⬅️ Назад", f"biz:{uid}:main:0"), ("🏠 Меню", f"nav:{uid}:profile")])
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
    return text, kbd([[("❌ Отмена", f"biz:{uid}:card:{bid}"), ("✅ Да, продать", f"biz:{uid}:sellok:{bid}")]])


@command("business", "бизнес", "бизнесы", "биз", "бизнеса")
async def cmd_business(m: Message, args: list, u: sqlite3.Row):
    text, markup = biz_main_view(u)
    await m.reply(text, reply_markup=markup)


@command("collect", "собрать", "сбор", "доход")
async def cmd_collect(m: Message, args: list, u: sqlite3.Row):
    net, tax = collect_rows(u["id"])
    if net:
        await m.reply(cash_receipt(u["id"], net, f"🏢 <b>Доход бизнесов собран</b>\n🧾 Налог удержан: −{fmt(tax)} 💰", pot_tag(u["id"], "money")))
    else:
        await m.reply(
            f"🏢 Пока нечего собирать.\nТекущий баланс: <b>{fmt(balance_of(u['id']))}</b> 💰\nОткройте меню «Бизнесы»."
        )


@command("backup", "бэкап")
async def cmd_backup(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    if _backup_chat() is None:
        await m.reply("Резервные копии выключены: задайте BACKUP_CHAT_ID (или ADMIN_IDS) в переменных окружения.")
        return
    try:
        await backup_now(m.bot, force=True)
        await m.reply("💾 Резервная копия сохранена и закреплена в чате для копий.")
    except Exception as e:
        logging.exception("Ошибка резервного копирования")
        await m.reply(f"⚠️ Копию сохранить не удалось: {html.escape(str(e))[:200]}")




# ───────────────────────── Общий магазин ─────────────────────────
def buy_drink(uid: int):
    energy, _ = energy_state(uid)
    if energy >= MINE_ENERGY_MAX:
        return False, "Энергия и так полная — энергетик не нужен"
    if not charge(uid, ENERGY_DRINK_COST, "shop"):
        return False, f"Не хватает денег. Нужно {fmt(ENERGY_DRINK_COST)} 💰"
    db.execute("UPDATE mining SET energy=?, energy_ts=0 WHERE user_id=?", (MINE_ENERGY_MAX, uid))
    db.commit()
    return True, f"🥤 Энергетик выпит: энергия {MINE_ENERGY_MAX}/{MINE_ENERGY_MAX} (−{fmt(ENERGY_DRINK_COST)} 💰)"


def buy_pickaxe(uid: int):
    nxt = mining_row(uid)["pickaxe"] + 1
    cost = PICKAXE_COSTS.get(nxt)
    if cost is None:
        return False, "Кирка уже максимального уровня"
    if not charge(uid, cost, "shop"):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    db.execute("UPDATE mining SET pickaxe=? WHERE user_id=?", (nxt, uid))
    db.commit()
    return True, (f"🪓 Кирка улучшена до {nxt} ур.!\n"
                  f"🍀 Шанс редких руд выше, количество добычи увеличено.\n"
                  f"💰 Потрачено: −{fmt(cost)}")


def buy_gpu(uid: int):
    row = gpu_row(uid)
    if row["gpus"] >= len(GPU_COSTS):
        return False, "Достигнут лимит видеокарт"
    cost = GPU_COSTS[row["gpus"]]
    if not charge(uid, cost, "shop"):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    now = int(time.time())
    accrued = max(0, now - row["last_mine"]) * gpu_btc_per_hour(row["gpus"]) / 3600
    db.execute("UPDATE gpu_farms SET gpus=gpus+1, btc=btc+?, last_mine=? WHERE user_id=?", (accrued, now, uid))
    db.commit()
    return True, f"🖥 Видеокарта куплена (−{fmt(cost)} 💰)"


def potions_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    now = int(time.time())
    row = db.execute("SELECT xp_potion_until, money_potion_until, xp4_potion_until, fish_luck_until FROM users WHERE id=?", (uid,)).fetchone()
    lines = ["🧪 <b>ЗЕЛЬЯ</b>"]
    if notice:
        lines += ["", notice]
    lines += ["", f"💰 Баланс: <b>{fmt(balance_of(uid))}</b>", ""]
    rows = []
    x4_left = row["xp4_potion_until"] - now
    active = 0
    for kind in POTION_ORDER:
        label, cost, dur, col = POTIONS[kind]
        icon, desc = POTION_INFO[kind]
        left = row[col] - now
        paused = kind == "xp" and left > 0 and x4_left > 0
        if left > 0 and not paused:
            state = f"✅ <b>ДЕЙСТВУЕТ</b> · осталось {fmt_time(left)}"
            active += 1
        elif paused:
            state = f"⏸ ждёт: сейчас действует x4 · в запасе {fmt_time(left)}"
        else:
            state = "⚪ не куплено"
        lines.append(f"{icon} <b>{POTION_NAMES[kind]}</b> — {state}")
        lines.append(f"   {desc} · цена {fmt(cost)} · +{dur // 60} мин за покупку")
        word = "➕ Продлить" if left > 0 else "🛒 Купить"
        rows.append([(f"{word} {POTION_NAMES[kind].lower()} · {fmt_short(cost)}", f"sh:{uid}:{kind}")])
    lines += ["", f"Активных зелий: <b>{active}</b>. Повторная покупка добавляет время (до {POTION_MAX_STACK // 3600} ч).",
              "Когда зелье влияет на выплату, в сообщении появляется пометка (x2) или (x4)."]
    rows.append([("🛒 Магазин", f"nav:{uid}:shop"), ("🎣 Рыбалка", f"fs:{uid}:menu")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


@command("potions", "зелья", "зелье", "эффекты")
async def cmd_potions(m: Message, args: list, u: sqlite3.Row):
    text, markup = potions_view(u)
    await m.reply(text, reply_markup=markup)


def shop_view(u: sqlite3.Row, notice: str = ""):
    uid = u["id"]
    energy, _ = energy_state(uid)
    pick = mining_row(uid)["pickaxe"]
    pick_cost = PICKAXE_COSTS.get(pick + 1)
    wpn = weapon_of(u)
    nxt_w = WEAPONS[wpn[0] + 1] if wpn[0] + 1 < len(WEAPONS) else None
    gpus = gpu_row(uid)["gpus"]
    gpu_cost = GPU_COSTS[gpus] if gpus < len(GPU_COSTS) else None
    lines = ["🛒 <b>МАГАЗИН</b>"]
    if notice:
        lines.extend(["", notice])
    lines.extend(["", f"💰 Денег: <b>{fmt_money(u['balance'])}</b> 💰", ""])
    lines.append(f"🥤 Энергетик — {fmt(ENERGY_DRINK_COST)} (сейчас ⚡ {energy}/{MINE_ENERGY_MAX})")
    lines.append(f"🧪 Зелья — в отдельном меню. Сейчас: {potion_status(uid).replace(chr(10), ' · ')}")
    lines.append(f"🪓 Кирка {pick + 1} ур. — {fmt(pick_cost)}" if pick_cost else "🪓 Кирка — максимальный уровень")
    lines.append(f"🔫 {nxt_w[1]} — {fmt(nxt_w[2])} (сейчас {wpn[1]})" if nxt_w else f"🔫 Оружие — максимальное ({wpn[1]})")
    lines.append(f"🖥 Видеокарта {gpus + 1} — {fmt(gpu_cost)}" if gpu_cost else "🖥 Видеокарты — максимум")
    lines.append("🏢 Бизнесы — отдельный каталог")
    rows = [
        [(f"🥤 Энергетик · {fmt(ENERGY_DRINK_COST)}", f"sh:{uid}:drink")],
        [("🧪 Зелья", f"nav:{uid}:potions"), ("🎣 Рыбалка", f"fs:{uid}:menu")],
        [(f"🪓 Кирка · {fmt(pick_cost)}", f"sh:{uid}:pick")] if pick_cost else [],
        [(f"🔫 {nxt_w[1]} · {fmt(nxt_w[2])}", f"sh:{uid}:weapon")] if nxt_w else [],
        [(f"🖥 Видеокарта · {fmt(gpu_cost)}", f"sh:{uid}:gpu")] if gpu_cost else [],
        [("🏢 Каталог бизнесов", f"biz:{uid}:shop:0")],
    ]
    return "\n".join(lines), kbd([r for r in rows if r] + nav_rows(uid))


@command("shop", "магазин", "шоп")
async def cmd_shop(m: Message, args: list, u: sqlite3.Row):
    text, markup = shop_view(u)
    await m.reply(text, reply_markup=markup)


async def cb_shop(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    if action == "drink":
        ok, note = buy_drink(uid)
    elif action in POTIONS:
        ok, note = buy_potion(uid, action)
        if ok:
            text, markup = potions_view(get_user(uid, c.from_user.full_name), "✅ " + note)
            await safe_edit(c.message, text, markup)
            await safe_answer(c)
            return
    elif action == "potions":
        text, markup = potions_view(get_user(uid, c.from_user.full_name))
        await safe_edit(c.message, text, markup)
        await safe_answer(c)
        return
    elif action == "pick":
        ok, note = buy_pickaxe(uid)
    elif action == "weapon":
        ok, note = buy_weapon(uid, c.from_user.full_name)
    elif action == "gpu":
        ok, note = buy_gpu(uid)
    else:
        await safe_answer(c)
        return
    if not ok:
        await safe_answer(c, note, True)
        return
    text, markup = shop_view(get_user(uid, c.from_user.full_name), note)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ── быстрые действия обычным текстом: «энергетик», «курс», «продать биткоин», «улучшить кирку» ──
@command("энергетик", "drink", "энерго", "энергия")
async def cmd_drink(m: Message, args: list, u: sqlite3.Row):
    ok, note = buy_drink(u["id"])
    await m.reply(note if ok else f"⚡ {note}")


@command("кирка", "улучшить_кирку", "pickaxe")
async def cmd_pickaxe(m: Message, args: list, u: sqlite3.Row):
    ok, note = buy_pickaxe(u["id"])
    await m.reply(note if ok else f"🪓 {note}")


@command("курс", "rate", "курс_биткоина", "курс_биткоин")
async def cmd_btc_rate(m: Message, args: list, u: sqlite3.Row):
    price, prev, updated = btc_state()
    delta = ((price / prev) - 1) * 100 if prev else 0
    trend = "📈" if delta > 0 else ("📉" if delta < 0 else "➖")
    left = max(0, updated + BTC_UPDATE_SEC - int(time.time()))
    await m.reply(f"{trend} Курс BTC: <b>{fmt(price)} 💰</b> ({delta:+.2f}%) · обновится через {fmt_time(left)}")


@command("продать_биткоин", "sellbtc")
async def cmd_sell_btc(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    row = gpu_row(uid)
    now = int(time.time())
    accrued = max(0, now - row["last_mine"]) * gpu_btc_per_hour(row["gpus"]) / 3600
    amount = row["btc"] + accrued
    price = btc_price()
    earned = int(amount * price)
    if earned <= 0:
        await m.reply("₿ Пока нечего продавать — копите BTC.")
        return
    db.execute("UPDATE gpu_farms SET btc=0, last_mine=? WHERE user_id=?", (now, uid))
    db.commit()
    change_balance(uid, earned)
    await m.reply(f"₿ Продано {amount:.8f} BTC по {fmt(price)}\n💰 <b>+{fmt(earned)}</b> · 👛 Баланс: <b>{fmt(balance_of(uid))}</b>")


# Фразы из нескольких слов → (команда, готовые аргументы). Работают, пока PLAIN_COMMANDS включён.
PHRASES = {
    "орёл или решка": ("coin", []), "орел или решка": ("coin", []),
    "камень ножницы бумага": ("rps", []),
    "зал славы": ("hall", []), "продать рыбу": ("fish", ["sell"]), "закинуть удочку": ("fish", ["cast"]), "пойти на рыбалку": ("fish", []),
    "пригласить в клан": ("clan", ["invite"]), "создать клан": ("clan", ["create"]), "выйти из клана": ("clan", ["leave"]),
    "список кланов": ("clan", ["list"]), "предприятие клана": ("clan", ["biz"]), "бизнес клана": ("clan", ["biz"]), "улучшить клан": ("clan", ["upgrade"]), "журнал казны": ("clan", ["log"]),
    "купить энергетик": ("энергетик", []), "выпить энергетик": ("энергетик", []), "взять энергетик": ("энергетик", []),
    "улучшить кирку": ("кирка", []), "купить кирку": ("кирка", []), "открыть магазин": ("shop", []), "прокачать кирку": ("кирка", []),
    "открыть фабрику": ("factory", []), "мои заказы": ("factory", []),
    "продать руду": ("inventory", ["продать"]), "продать руда": ("inventory", ["продать"]), "продать всё": ("inventory", ["продать"]),
    "продать все": ("inventory", ["продать"]), "моя шахта": ("mine", []),
    "курс биткоин": ("курс", []), "биткоин курс": ("курс", []), "биткоина курс": ("курс", []), "курс биткоина": ("курс", []), "курс биткойна": ("курс", []), "курс btc": ("курс", []), "курс битка": ("курс", []),
    "купить биткоин": ("купить_биткоин", []), "купить биткойн": ("купить_биткоин", []), "купить btc": ("купить_биткоин", []),
    "продать биткоин": ("продать_биткоин", []), "продать биткойн": ("продать_биткоин", []), "продать btc": ("продать_биткоин", []),
    "продать биткоины": ("продать_биткоин", []),
    "открыть кейс": ("cases", ["открыть"]), "открой кейс": ("cases", ["открыть"]), "купить кейс": ("cases", ["открыть"]),
    "продать рейтинг": ("cases", ["продать"]), "мои кейсы": ("cases", []),
    "сменить класс": ("classes", []), "выбрать класс": ("classes", []), "мой класс": ("classes", []),
    "купить оружие": ("weapons", ["купить"]), "улучшить оружие": ("weapons", ["купить"]), "прокачать оружие": ("weapons", ["купить"]),
    "магазин оружия": ("weapons", []), "моё оружие": ("weapons", []), "мое оружие": ("weapons", []),
    "собрать доход": ("collect", []), "забрать доход": ("collect", []), "собрать прибыль": ("collect", []),
    "получить бонус": ("bonus", []), "забрать бонус": ("bonus", []), "ежедневный бонус": ("bonus", []),
    "взять пособие": ("aid", []), "получить пособие": ("aid", []),
    "топ игроков": ("top", []), "лучшие игроки": ("top", []), "самые богатые": ("top", []),
    "мой баланс": ("balance", []), "мои деньги": ("balance", []), "мой кошелёк": ("balance", []),
    "смотреть профиль": ("balance", []), "профиль игрока": ("balance", []),
    "мой кошелек": ("balance", []), "сколько денег": ("balance", []),
     "мои бизнесы": ("business", []), "мои вклады": ("bank", []), "открыть вклад": ("deposit", []),
    "депозит положить": ("deposit", []), "депозит снять": ("deposit", ["снять"]),
    "ва банк": ("allin", []), "все или ничего": ("allin", []), "всё или ничего": ("allin", []),
    "список команд": ("help", []), "что умеешь": ("help", []), "что ты умеешь": ("help", []),
    "о проекте": ("about", []), "промо код": ("promo", []),
    "создать промокод": ("promo_add", []), "новый промокод": ("promo_add", []), "добавить промокод": ("promo_add", []),
    "список промокодов": ("promo_list", []),
    "начать работу": ("work", []), "пойти работать": ("work", []),
    "ограбить его": ("rob", []), "ограбить игрока": ("rob", []),
}


def match_phrase(text: str):
    """«купить энергетик» → ('энергетик', []). Хвост после фразы становится аргументами."""
    words = text.split()
    low = [w.lower().strip(",.!?:;") for w in words]
    for n in range(min(3, len(words)), 1, -1):
        hit = PHRASES.get(" ".join(low[:n]))
        if hit:
            return hit[0], hit[1] + words[n:]
    return None


# ───────────────────────── Обработка сообщений ─────────────────────────

dp = Dispatcher()


PROMO_TEXTS = {
    "invalid": "❌ Неверный формат кода.",
    "notfound": "❌ Такого промокода нет.",
    "expired": "⌛ Срок действия промокода истёк.",
    "full": "😕 Промокод уже использовали максимальное число раз.",
    "used": "Вы уже активировали этот промокод.",
}


@dp.message(F.text)
async def on_text(m: Message):
    if m.from_user is None or m.from_user.is_bot:
        return
    text = m.text.strip()
    low = text.lower()
    uid = m.from_user.id
    if m.chat.type in ("group", "supergroup"):
        note_chat(m.chat.id)
    # Нижнюю клавиатуру показываем только в личке — в группах она всем мешает.
    kb = main_keyboard() if m.chat.type == "private" else None
    cmd = menu_button_cmd(text) or (PLAIN_ALIASES.get(low) if PLAIN_COMMANDS else None)
    phrase_args = []
    if cmd is None and PLAIN_COMMANDS:
        hit = match_phrase(text)
        if hit:
            cmd, phrase_args = hit

    if uid in admin_waiting:
        w = admin_waiting[uid]
        if time.time() - w[1] > PROMO_WAIT_TTL * 2 or uid not in ADMIN_IDS:
            admin_waiting.pop(uid, None)
        elif low == "/cancel":
            admin_waiting.pop(uid, None)
            await m.reply("Создание промокода отменено.", reply_markup=kb)
            return
        elif cmd or text.startswith("/"):
            admin_waiting.pop(uid, None)
        elif w[0] == m.chat.id:
            ok, msg_text = promo_add_from_args(text.split())
            if ok:
                admin_waiting.pop(uid, None)
            await m.reply(msg_text, reply_markup=kb)
            return

    if uid in ai_say_waiting:
        w = ai_say_waiting[uid]
        if time.time() - w[2] > 600 or uid not in ADMIN_IDS:
            ai_say_waiting.pop(uid, None)
        elif low in ("/cancel", "отмена"):
            ai_say_waiting.pop(uid, None)
            await m.reply("Режим «пишу за фармилу» выключен.", reply_markup=kb)
            return
        elif cmd or text.startswith("/"):
            ai_say_waiting.pop(uid, None)
        elif w[0] == m.chat.id:
            ok = await ai_speak(m.bot, w[1], text)
            ai_say_waiting[uid] = (w[0], w[1], time.time())
            await m.reply("✅ Отправлено от лица фармилы" if ok else "❌ Не удалось отправить: бот есть в этом чате?")
            return

    if uid in btc_waiting:
        w = btc_waiting[uid]
        if time.time() - w[1] > BTC_WAIT_TTL:
            btc_waiting.pop(uid, None)
        elif low == "/cancel":
            btc_waiting.pop(uid, None)
            await m.reply("Покупка отменена.", reply_markup=kb)
            return
        elif cmd or text.startswith("/"):
            btc_waiting.pop(uid, None)
        elif w[0] == m.chat.id:
            amount = parse_btc(text)
            first = low.split()[0].lstrip("/").partition("@")[0] if low.split() else ""
            if amount is None and (first in COMMANDS or match_phrase(text)):
                btc_waiting.pop(uid, None)  # написали другую команду — выходим из режима ввода
            elif amount is None:
                await m.reply("Введите число, например <code>0.01</code> (или /cancel).")
                return
            else:
                btc_waiting.pop(uid, None)
                get_user(uid, m.from_user.full_name)
                quote_text, quote_markup = btc_quote(uid, amount)
                if quote_markup is None:
                    btc_waiting[uid] = (m.chat.id, time.time())
                await m.reply(quote_text, reply_markup=quote_markup)
                return

    if uid in bank_waiting:
        w = bank_waiting[uid]
        if time.time() - w[1] > BTC_WAIT_TTL or low == "/cancel" or cmd or text.startswith("/") or w[0] != m.chat.id:
            bank_waiting.pop(uid, None)
        else:
            get_user(uid, m.from_user.full_name)
            amount = parse_amount(text, balance_of(uid)) if (text[:1].isdigit() or low in ("все", "всё", "all")) else None
            if amount is None:
                bank_waiting.pop(uid, None)  # обычная болтовня — выходим из режима ввода
            else:
                ok, msg = bank_open(uid, amount)
                view_text, view_markup = bank_view(get_user(uid, m.from_user.full_name))
                bank_waiting[uid] = (m.chat.id, time.time())
                await m.reply(msg + "\n\n" + view_text, reply_markup=view_markup)
                return

    if uid in bar_waiting:
        chat_id, ts = bar_waiting[uid]
        if low in ("выйти", "уйти", "хватит", "/cancel", "пока") or cmd or text.startswith("/") or time.time() - ts > BAR_TALK_TTL or chat_id != m.chat.id:
            bar_waiting.pop(uid, None)
            if low in ("выйти", "уйти", "хватит", "/cancel", "пока"):
                await m.reply("🍸 Макс машет рукой: «Заходите ещё!»", reply_markup=kb)
                return
        else:
            bar_waiting[uid] = (chat_id, time.time())
            get_user(uid, m.from_user.full_name)
            await m.reply(await bartender_reply(uid, text))
            return

    if uid in promo_waiting:
        if low == "/cancel":
            promo_waiting.pop(uid, None)
            await m.reply("Ввод промокода отменён.", reply_markup=kb)
            return
        if cmd or text.startswith("/"):
            promo_waiting.pop(uid, None)  # нажали другую кнопку или команду — выходим из режима ввода кода
        elif promo_wait_active(uid, m.chat.id):
            promo_waiting.pop(uid, None)
            get_user(uid, m.from_user.full_name)
            wait = promo_blocked(uid)
            if wait:
                await m.reply(f"🚫 Слишком много неверных попыток. Подождите {fmt_time(wait)}.")
                return
            status, reward = redeem_promo(uid, text)
            if status == "ok":
                await m.reply(cash_receipt(uid, reward, "🎟 <b>Промокод активирован!</b>"), reply_markup=kb)
                return
            if status in ("invalid", "notfound"):
                promo_fails.setdefault(uid, []).append(time.time())
            await m.reply(PROMO_TEXTS[status], reply_markup=promo_menu_markup(uid))
            return

    args = list(phrase_args)
    if cmd in ("promo", "pay", "deposit") and cmd == PLAIN_ALIASES.get(low):
        args = text.split()[1:]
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
    u = get_user(uid, m.from_user.full_name)
    try:
        await fn(m, args, u)
    except Exception:
        logging.exception("Ошибка в команде %s", cmd)
        try:
            await m.reply("⚠️ Что-то пошло не так, попробуйте ещё раз.")
        except Exception:
            pass


# ───────────────────────── Кнопки ─────────────────────────

# ───────────────────────── Зал славы ─────────────────────────
HALL_TITLES = [  # ключ → (название, формат значения)
    ("win_big", "🎰 Крупнейший выигрыш в казино", "money"), ("work_pay", "💼 Самая большая зарплата за смену", "money"),
    ("ore_sale", "⛏ Самая крупная продажа руды", "money"), ("lottery", "🎟 Крупнейший выигрыш в лотерее", "money"),
    ("war_loot", "⚔️ Крупнейшая добыча в клановой войне", "money"),
]


def record_try(key: str, uid: int, value: float, detail: str = "", name: str = None) -> bool:
    """Записывает рекорд, если он побит. → True, если новый рекорд."""
    if value <= 0 or uid == AI_UID:   # фармила в Зал славы и на пьедестал не попадает
        return False
    row = db.execute("SELECT value FROM hall_records WHERE key=?", (key,)).fetchone()
    if row is not None and row["value"] >= value:
        return False
    if name is None:
        u = db.execute("SELECT name FROM users WHERE id=?", (uid,)).fetchone()
        name = u["name"] if u else "?"
    db.execute(
        "INSERT INTO hall_records(key,user_id,name,value,detail,ts) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET user_id=excluded.user_id,name=excluded.name,value=excluded.value,detail=excluded.detail,ts=excluded.ts",
        (key, uid, name, float(value), detail, int(time.time())),
    )
    db.commit()
    return True


def hall_fmt(value: float, kind: str) -> str:
    if kind == "kg":
        return f"{value:,.2f} кг".replace(",", " ")
    if kind == "cm":
        return f"{value:,.0f} см".replace(",", " ")
    return fmt(int(value)) + " 💰"


def hall_view(u: sqlite3.Row):
    uid = u["id"]
    recs = {r["key"]: r for r in db.execute("SELECT * FROM hall_records").fetchall()}
    lines = ["🏛 <b>ЗАЛ СЛАВЫ</b>", "", "<b>Рекорды сервера</b>"]
    for key, title, kind in HALL_TITLES:
        r = recs.get(key)
        if r:
            lines.append(f"{title}: <b>{hall_fmt(r['value'], kind)}</b> — {html.escape(r['name'])}" + (f" ({html.escape(r['detail'])})" if r["detail"] else ""))
        else:
            lines.append(f"{title}: — пока никто")
    lines += ["", "<b>Лидеры сейчас</b>"]
    rich = db.execute("SELECT name, balance FROM users WHERE id!=? ORDER BY balance DESC LIMIT 1", (AI_UID,)).fetchone()
    if rich:
        lines.append(f"💰 Богаче всех: {html.escape(rich['name'])} — {fmt(rich['balance'])}")
    top = db.execute("SELECT name, xp FROM users WHERE id!=? ORDER BY xp DESC LIMIT 1", (AI_UID,)).fetchone()
    if top:
        lines.append(f"⭐ Самый опытный: {html.escape(top['name'])} — {level_of(top['xp'])} ур.")
    miner = db.execute("SELECT u.name, m.xp FROM mining m JOIN users u ON u.id=m.user_id WHERE m.user_id!=? ORDER BY m.xp DESC LIMIT 1", (AI_UID,)).fetchone()
    if miner:
        lines.append(f"⛏ Лучший шахтёр: {html.escape(miner['name'])} — {mine_level(miner['xp'])} ур.")
    clan = db.execute("SELECT name, treasury FROM clans ORDER BY treasury DESC LIMIT 1").fetchone()
    if clan:
        lines.append(f"🏰 Богатейший клан: {html.escape(clan['name'])} — {fmt(clan['treasury'])}")
    mine_recs = [HALL_TITLES[i][1] for i, (k, _, _) in enumerate(HALL_TITLES) if recs.get(k) and recs[k]["user_id"] == uid]
    if mine_recs:
        lines += ["", f"🏆 Ваши рекорды: {len(mine_recs)}"]
    return "\n".join(lines), kbd([[("🏆 Топ игроков", f"nav:{uid}:top"), ("🎣 Рыбалка", f"fs:{uid}:menu")]] + nav_rows(uid))


@command("hall", "зал", "рекорды", "слава")
async def cmd_hall(m: Message, args: list, u: sqlite3.Row):
    text, markup = hall_view(u)
    await m.reply(text, reply_markup=markup)


# ───────────────────────── Рыбалка ─────────────────────────
FISH_COOLDOWN = 30          # секунд между забросами
FISH_SACK_MAX = 300         # столько неподанного улова помещается в садок
# (id, название, мин кг, макс кг, цена за кг, нужная удочка, вес в розыгрыше, k — длина = k·∛кг см)
_FISH_RAW = [
    ("ryapushka", "Ряпушка", 0.03, 0.4, 370, 1, 13, 31),
    ("sig", "Сиг", 0.3, 4, 690, 2, 7, 40),
    ("omul", "Байкальский омуль", 0.2, 3, 1950, 3, 5, 39),
    ("golets", "Арктический голец", 1, 16, 2150, 4, 4, 44),
    ("nerka", "Нерка", 2, 9, 4600, 5, 3, 46),
    ("chinook", "Чавыча", 4, 53, 5300, 6, 2, 43),
    ("sailfish", "Парусник", 25, 100, 6700, 7, 1, 66),
    ("oarfish", "Сельдяной король", 35, 260, 8500, 8, 0.5, 155),
    ("ukleyka", "Уклейка", 0.02, 0.12, 320, 1, 30, 33), ("plotva", "Плотва", 0.05, 0.9, 280, 1, 28, 30),
    ("okun", "Окунь", 0.1, 2.0, 320, 1, 22, 31), ("karas", "Карась", 0.1, 2.5, 280, 1, 22, 33),
    ("ersh", "Ёрш", 0.02, 0.2, 380, 1, 20, 26), ("peskar", "Пескарь", 0.01, 0.12, 430, 1, 18, 28),
    ("leshch", "Лещ", 0.3, 5, 420, 2, 14, 36), ("krasnoperka", "Краснопёрка", 0.1, 1.2, 480, 2, 12, 30),
    ("lin", "Линь", 0.3, 4, 540, 2, 10, 34), ("sudak", "Судак", 0.5, 12, 660, 2, 9, 42),
    ("shchuka", "Щука", 0.8, 20, 720, 2, 8, 48), ("nalim", "Налим", 0.4, 10, 600, 2, 7, 50),
    ("karp", "Карп", 1, 30, 760, 3, 7, 36), ("tolstolob", "Толстолобик", 2, 40, 660, 3, 6, 38),
    ("forel", "Форель", 0.3, 8, 1620, 3, 6, 42), ("khariys", "Хариус", 0.1, 2, 2120, 3, 5, 36),
    ("som", "Сом", 3, 80, 910, 3, 4, 55), ("taimen", "Таймень", 3, 60, 1510, 3, 3, 50),
    ("skumbria", "Скумбрия", 0.3, 3, 1540, 4, 10, 38), ("kambala", "Камбала", 0.3, 6, 1980, 4, 8, 40),
    ("treska", "Треска", 1, 40, 1760, 4, 7, 44), ("semga", "Сёмга", 2, 35, 3510, 4, 5, 45),
    ("osetr", "Осётр", 5, 120, 3070, 4, 3, 50), ("paltus", "Палтус", 3, 90, 2850, 4, 3, 42),
    ("tunec", "Тунец", 10, 250, 3350, 5, 6, 45), ("dorado", "Дорадо", 1, 20, 4470, 5, 5, 45),
    ("morokun", "Морской окунь", 1, 15, 3730, 5, 5, 38), ("marlin", "Марлин", 50, 500, 1860, 6, 2, 55),
    ("mech", "Рыба-меч", 40, 400, 1980, 6, 2, 52), ("beluga", "Белуга", 50, 800, 2330, 6, 1.5, 50),
]
_SHARK_RAW = [
    ("katran", "Катран", 2, 15, 3350, 5, 3, 55), ("nyanka", "Акула-нянька", 10, 90, 4470, 5, 2.5, 50),
    ("reef", "Серая рифовая акула", 10, 70, 5590, 5, 2, 55), ("lemon", "Лимонная акула", 30, 180, 2100, 6, 1.8, 50),
    ("tiger", "Тигровая акула", 100, 600, 2560, 6, 1.4, 50), ("mako", "Акула мако", 60, 400, 3030, 6, 1.2, 53),
    ("hammer", "Акула-молот", 80, 500, 10270, 7, 1, 58), ("bull", "Бычья акула", 80, 320, 11640, 7, 0.8, 50),
    ("white", "Большая белая акула", 200, 1100, 2090, 8, 0.6, 52), ("whale", "Китовая акула", 2000, 9000, 1860, 8, 0.15, 60),
]
_FISH_RAW.sort(key=lambda sp: sp[5])
FISH_SPECIES = [r + ("fish", "🐟") for r in _FISH_RAW] + [r + ("shark", "🦈") for r in _SHARK_RAW]
FISH_BY_ID = {f[0]: f for f in FISH_SPECIES}

FISH_RODS = [  # (уровень, название, цена)
    (1, "🎋 Бамбуковая удочка", 0), (2, "🎣 Простая удочка", 25_000), (3, "🎣 Спиннинг", 150_000), (4, "🎣 Фидер", 800_000),
    (5, "🎣 Карбоновый спиннинг", 4_000_000), (6, "🎣 Морской спиннинг", 20_000_000),
    (7, "🎣 Профессиональная морская", 100_000_000), (8, "🎣 Глубоководная удочка", 500_000_000),
]
FISH_BAITS = [  # (id, название, цена за штуку)
    (1, "🪱 Червь", 10), (2, "🐛 Опарыш", 50), (3, "🌽 Кукуруза", 400), (4, "🦗 Кузнечик", 1_500), (5, "🐟 Живец", 3_000),
    (6, "🦐 Креветка", 5_000), (7, "🦑 Кальмар", 13_000), (8, "🐙 Осьминог", 26_000), (9, "🥩 Кровавая приманка", 40_000),
    (10, "✨ Золотая приманка", 90_000),
]
BAIT_ACCESS = [1, 2, 3, 4, 4, 5, 6, 7, 8, 8]            # какой уровень рыбы вообще виден на этой наживке
BAIT_QUALITY = [0, 0, 0, 0, 0.3, 0, 0, 0, 0.3, 0.8]       # бонус к шансу редкой рыбы
BAIT_PACK = 10
FISH_BAIT_BY_ID = {b[0]: b for b in FISH_BAITS}
FISH_START_BAITS = 20


def fish_species_name(sp) -> str:
    return f"{sp[9]} {sp[1]}"


def fish_pick(rod: int, bait: int, luck: bool):
    """Редкая рыба чаще с лучшей удочкой, дорогой наживкой и удачей; дешёвая рыба с ростом удочки встречается реже."""
    q = rod * 0.05 + BAIT_QUALITY[bait - 1] + (1.5 if luck else 0)
    top = min(rod, BAIT_ACCESS[bait - 1])
    pool = [f for f in FISH_SPECIES if f[5] <= top]
    weights = [f[6] * (1 + q * math.sqrt(f[5] - 1)) * (0.55 ** (rod - f[5])) for f in pool]
    return random.choices(pool, weights)[0]


def fish_roll(sp):
    """→ (кг, см, цена). Крупные экземпляры редки."""
    kg = sp[2] + (sp[3] - sp[2]) * (random.random() ** 2.2)
    cm = sp[7] * (kg ** (1 / 3)) * random.uniform(0.92, 1.08)
    return round(kg, 2), round(cm), max(1, int(kg * sp[4]))


def fish_user(uid: int):
    return db.execute("SELECT rod, bait, last_cast, fish_started FROM users WHERE id=?", (uid,)).fetchone()


def fish_bait_qty(uid: int, bait_id: int) -> int:
    row = db.execute("SELECT qty FROM fish_baits WHERE user_id=? AND bait_id=?", (uid, bait_id)).fetchone()
    return row["qty"] if row else 0


def fish_bait_add(uid: int, bait_id: int, qty: int) -> None:
    db.execute("INSERT INTO fish_baits(user_id,bait_id,qty) VALUES(?,?,?) ON CONFLICT(user_id,bait_id) DO UPDATE SET qty=qty+excluded.qty",
               (uid, bait_id, qty))
    db.commit()


def fish_start(uid: int) -> None:
    """Подарок новичку: 20 червей."""
    fu = fish_user(uid)
    if fu and not fu["fish_started"]:
        db.execute("UPDATE users SET fish_started=1 WHERE id=?", (uid,))
        fish_bait_add(uid, 1, FISH_START_BAITS)


def fish_sack(uid: int):
    r = db.execute("SELECT COUNT(*) n, COALESCE(SUM(value),0) v FROM fish_catches WHERE user_id=?", (uid,)).fetchone()
    return r["n"], r["v"]


def fish_cast(uid: int):
    """Один заброс. → (ok, текст)."""
    fish_start(uid)
    fu = fish_user(uid)
    now = int(time.time())
    if now - fu["last_cast"] < FISH_COOLDOWN:
        return False, f"Подождите {FISH_COOLDOWN - (now - fu['last_cast'])} с — рыба успокаивается 🎣"
    if fish_bait_qty(uid, fu["bait"]) < 1:
        return False, f"Нет наживки «{FISH_BAIT_BY_ID[fu['bait']][1]}». Купите в разделе «Наживка»."
    if fish_sack(uid)[0] >= FISH_SACK_MAX:
        return False, f"Садок полон ({FISH_SACK_MAX}). Продайте улов."
    cur = db.execute("UPDATE users SET last_cast=? WHERE id=? AND last_cast=?", (now, uid, fu["last_cast"]))
    if cur.rowcount != 1:
        return False, "Слишком быстро."
    db.execute("UPDATE fish_baits SET qty=qty-1 WHERE user_id=? AND bait_id=? AND qty>0", (uid, fu["bait"]))
    sp = fish_pick(fu["rod"], fu["bait"], potion_active(uid, "luck", now))
    kg, cm, value = fish_roll(sp)
    db.execute("INSERT INTO fish_catches(user_id,species,weight,length,value,ts) VALUES(?,?,?,?,?,?)", (uid, sp[0], kg, cm, value, now))
    dex = db.execute("SELECT * FROM fish_dex WHERE user_id=? AND species=?", (uid, sp[0])).fetchone()
    new_species = dex is None
    if new_species:
        db.execute("INSERT INTO fish_dex(user_id,species,best_kg,best_cm,caught) VALUES(?,?,?,?,1)", (uid, sp[0], kg, cm))
    else:
        db.execute("UPDATE fish_dex SET caught=caught+1, best_kg=MAX(best_kg,?), best_cm=MAX(best_cm,?) WHERE user_id=? AND species=?",
                   (kg, cm, uid, sp[0]))
    task_tick(uid, "fish")
    db.commit()
    personal = (not new_species) and kg > dex["best_kg"]
    name = fish_species_name(sp)
    records = []
    left = fish_bait_qty(uid, fu["bait"])
    n, total = fish_sack(uid)
    lines = [f"🎣 Вы закинули удочку…",
             f"{'🦈 АКУЛА!' if sp[8] == 'shark' else 'Клюнуло!'} Вы поймали: <b>{name}</b>",
             f"⚖️ {kg:.2f} кг · 📏 {cm:.0f} см · 💰 {fmt(value)}"]
    if potion_active(uid, "luck", now):
        lines.append("🍀 Удача рыбака действует")
    if new_species:
        lines.append("📖 Новый вид в коллекции!")
    elif personal:
        lines.append("⭐ Личный рекорд по этому виду!")
    if records:
        lines.append("🏆 В Зал славы: " + ", ".join(records) + "!")
    lines.append(f"\n{FISH_BAIT_BY_ID[fu['bait']][1]}: осталось {left} · садок: {n} (на {fmt(total)})")
    return True, "\n".join(lines)


def fish_sell(uid: int):
    rows = db.execute("SELECT COUNT(*) n, COALESCE(SUM(value),0) v FROM fish_catches WHERE user_id=?", (uid,)).fetchone()
    if rows["n"] == 0:
        return False, "Садок пуст — продавать нечего."
    total = rows["v"]
    total = int(total * potion_multiplier(uid, "money"))
    tax = take_tax("fish", total)
    db.execute("DELETE FROM fish_catches WHERE user_id=?", (uid,))
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (total - tax, uid))
    db.commit()
    econ_add("fish", total)
    return True, f"💰 Продано рыбы: <b>{rows['n']}</b> шт.\nВыручка: <b>+{fmt(total - tax)}</b>{pot_tag(uid, 'money')}{tax_note('fish', tax)}"


def fish_buy_bait(uid: int, bait_id: int):
    b = FISH_BAIT_BY_ID.get(bait_id)
    if not b:
        return False, "Такой наживки нет"
    cost = b[2] * BAIT_PACK
    if not charge(uid, cost, "bait"):
        return False, f"Не хватает денег. Нужно {fmt(cost)} 💰"
    fish_bait_add(uid, bait_id, BAIT_PACK)
    return True, f"{b[1]} ×{BAIT_PACK} куплено: −{fmt(cost)} 💰"


def fish_buy_rod(uid: int):
    fu = fish_user(uid)
    nxt = next((r for r in FISH_RODS if r[0] == fu["rod"] + 1), None)
    if nxt is None:
        return False, "У вас лучшая удочка."
    if not charge(uid, nxt[2], "shop"):
        return False, f"Не хватает денег. Нужно {fmt(nxt[2])} 💰"
    db.execute("UPDATE users SET rod=? WHERE id=?", (nxt[0], uid))
    db.commit()
    return True, f"{nxt[1]} куплена: −{fmt(nxt[2])} 💰"


def fish_view(uid: int, notice: str = "", page: str = "menu"):
    fish_start(uid)
    fu = fish_user(uid)
    now = int(time.time())
    rod = next(r for r in FISH_RODS if r[0] == fu["rod"])
    bait = FISH_BAIT_BY_ID[fu["bait"]]
    n, total = fish_sack(uid)
    lines = ["🎣 <b>Подлёдная рыбалка</b> ❄️" if winter() else "🎣 <b>Рыбалка</b>"]
    if notice:
        lines += ["", notice]
    if page == "menu":
        wait = max(0, FISH_COOLDOWN - (now - fu["last_cast"]))
        luck_left = max(0, db.execute("SELECT fish_luck_until FROM users WHERE id=?", (uid,)).fetchone()[0] - now)
        lines += ["", f"Удочка: <b>{rod[1]}</b> (ур. {rod[0]}/{len(FISH_RODS)})",
                  f"Наживка: <b>{bait[1]}</b> — {fish_bait_qty(uid, bait[0])} шт.",
                  f"🍀 Удача: {fmt_time(luck_left) if luck_left else 'нет'}",
                  f"🪣 Садок: {n}/{FISH_SACK_MAX} · на {fmt(total)} 💰",
                  f"⏳ Заброс: {'можно!' if not wait else f'через {wait} с'}", "",
                  "Лучше удочка и наживка — больше редкой рыбы и акул. Рыба продаётся по весу."]
        keys = [[("🎣 Забросить", f"fs:{uid}:cast"), (f"💰 Продать улов ({n})", f"fs:{uid}:sell")],
                [("🪱 Наживка", f"fs:{uid}:baits"), ("🎣 Удочки", f"fs:{uid}:rods")],
                [(f"🍀 Удача · {fmt(LUCK_POTION_COST)}", f"fs:{uid}:luck"), ("📖 Коллекция", f"fs:{uid}:dex")],
                [("🏛 Зал славы", f"nav:{uid}:hall"), ("⬅️ Назад", f"nav:{uid}:earn")]]
    elif page == "baits":
        lines += ["", f"Выбрана: <b>{bait[1]}</b>. Наживка расходуется на каждый заброс. Дорогая видит более редкую рыбу.", ""]
        keys = []
        for b in FISH_BAITS:
            lines.append(f"{b[1]} — {fmt(b[2])}/шт · у вас {fish_bait_qty(uid, b[0])}")
            mark = "✅ " if b[0] == bait[0] else ""
            keys.append([(f"{mark}{b[1]}", f"fs:{uid}:bsel:{b[0]}"), (f"+{BAIT_PACK} · {fmt(b[2] * BAIT_PACK)}", f"fs:{uid}:bbuy:{b[0]}")])
        keys.append([("⬅️ Рыбалка", f"fs:{uid}:menu")])
    elif page == "rods":
        lines += ["", f"Сейчас: <b>{rod[1]}</b>", ""]
        for r in FISH_RODS:
            if r[0] == rod[0]:
                mark = "✅"
            elif r[0] < rod[0]:
                mark = "▫️"
            else:
                mark = "🔒"
            species = sum(1 for f in FISH_SPECIES if f[5] == r[0])
            lines.append(f"{mark} {r[1]} — {fmt(r[2]) if r[2] else 'бесплатно'} · новых видов: {species}")
        nxt = next((r for r in FISH_RODS if r[0] == rod[0] + 1), None)
        keys = [[(f"⬆️ {nxt[1]} · {fmt(nxt[2])}", f"fs:{uid}:rbuy")]] if nxt else []
        keys.append([("⬅️ Рыбалка", f"fs:{uid}:menu")])
    else:  # dex
        dex = {r["species"]: r for r in db.execute("SELECT * FROM fish_dex WHERE user_id=?", (uid,)).fetchall()}
        lines += ["", f"Открыто видов: <b>{len(dex)}/{len(FISH_SPECIES)}</b> (рыб {sum(1 for k in dex if FISH_BY_ID[k][8] == 'fish')}/{len(_FISH_RAW)}, акул {sum(1 for k in dex if FISH_BY_ID[k][8] == 'shark')}/{len(_SHARK_RAW)})", ""]
        for sp in FISH_SPECIES:
            d = dex.get(sp[0])
            if d:
                lines.append(f"{sp[9]} {sp[1]} — {d['best_kg']:.2f} кг · {d['best_cm']:.0f} см · ×{d['caught']}")
            else:
                lines.append(f"▫️ ??? (нужна {FISH_RODS[sp[5] - 1][1].split(' ', 1)[1].lower()})")
        keys = [[("⬅️ Рыбалка", f"fs:{uid}:menu")]]
    return "\n".join(lines), kbd(keys)


@command("cast", "забросить", "закинуть", "ловить")
async def cmd_cast(m: Message, args: list, u: sqlite3.Row):
    ok, note = fish_cast(u["id"])
    await m.reply(note)


@command("fish", "рыбалка", "рыбачить", "клёв", "клев", "удочка")
async def cmd_fish(m: Message, args: list, u: sqlite3.Row):
    uid = u["id"]
    first = args[0].lower() if args else ""
    if first in ("sell", "продать"):
        ok, note = fish_sell(uid)
        await m.reply(note)
        return
    if first in ("cast", "забросить", "закинуть", "ловить"):
        ok, note = fish_cast(uid)
        await m.reply(note)
        return
    text, markup = fish_view(uid)
    await m.reply(text, reply_markup=markup)


async def cb_fish(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    get_user(uid, c.from_user.full_name)
    page, notice = "menu", ""
    if action == "cast":
        ok, note = fish_cast(uid)
        if not ok:
            await safe_answer(c, re.sub(r"<[^>]+>", "", note), True)
            return
        keys = kbd([[("🎣 Ещё раз", f"fs:{uid}:cast"), ("💰 Продать", f"fs:{uid}:sell")], [("🎣 Рыбалка", f"fs:{uid}:menu")]])
        await safe_edit(c.message, note, keys)
        await safe_answer(c)
        return
    if action == "sell":
        ok, notice = fish_sell(uid)
    elif action == "baits":
        page = "baits"
    elif action == "rods":
        page = "rods"
    elif action == "dex":
        page = "dex"
    elif action == "bsel":
        bid = int(p[2]) if len(p) > 2 and p[2].isdigit() else 0
        if bid in FISH_BAIT_BY_ID:
            db.execute("UPDATE users SET bait=? WHERE id=?", (bid, uid)); db.commit()
        page = "baits"
    elif action == "bbuy":
        ok, notice = fish_buy_bait(uid, int(p[2]) if len(p) > 2 and p[2].isdigit() else 0)
        if not ok:
            await safe_answer(c, notice, True)
            return
        page = "baits"
    elif action == "rbuy":
        ok, notice = fish_buy_rod(uid)
        if not ok:
            await safe_answer(c, notice, True)
            return
        page = "rods"
    elif action == "luck":
        ok, notice = buy_potion(uid, "luck")
        if not ok:
            await safe_answer(c, notice, True)
            return
    text, markup = fish_view(uid, notice, page)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ───────────────────────── РП-команды (ответом на сообщение) ─────────────────────────
RP_COOLDOWN = 15
RP_MAX_EXTRA = 100
_rp_last = {}

# имя(команда и синонимы) → (эмодзи, варианты фразы). {a} — кто делает, {b} — на кого. Настоящего вреда нет: только текст.
RP_ACTIONS = [
    # добрые
    (("обнять", "обнимашки"), "🤗", ["{a} крепко обнимает {b}", "{a} заключает {b} в тёплые объятия", "{a} подбегает и обнимает {b}"]),
    (("поцеловать", "чмок"), "😘", ["{a} целует {b} в щёку", "{a} посылает {b} воздушный поцелуй", "{a} нежно целует {b} в лоб"]),
    (("погладить",), "🫳", ["{a} гладит {b} по голове", "{a} ласково гладит {b}"]),
    (("пожать", "рукопожатие"), "🤝", ["{a} крепко жмёт руку {b}", "{a} уважительно пожимает руку {b}"]),
    (("пять", "пятюня"), "🙌", ["{a} даёт пять {b}", "{a} и {b} звонко хлопают ладонями"]),
    (("угостить",), "🍕", ["{a} угощает {b} пиццей", "{a} протягивает {b} горячий кофе ☕", "{a} угощает {b} мороженым 🍦"]),
    (("цветы", "букет"), "💐", ["{a} дарит {b} букет цветов", "{a} протягивает {b} красную розу 🌹"]),
    (("подмигнуть",), "😉", ["{a} загадочно подмигивает {b}", "{a} подмигивает {b} и улыбается"]),
    (("поклониться",), "🙇", ["{a} низко кланяется {b}", "{a} с уважением кланяется {b}"]),
    (("аплодировать", "похлопать"), "👏", ["{a} аплодирует {b}", "{a} устраивает {b} овации"]),
    (("рассмешить",), "😂", ["{a} рассказывает {b} анекдот, и все смеются", "{a} так смешно шутит, что {b} падает со стула"]),
    (("утешить",), "🫂", ["{a} утешает {b}: «всё будет хорошо»", "{a} кладёт руку на плечо {b} и говорит «держись»"]),
    (("потанцевать", "танцевать"), "💃", ["{a} приглашает {b} на танец", "{a} и {b} танцуют под дождём"]),
    (("спасти",), "🦸", ["{a} в последний момент спасает {b}", "{a} вытаскивает {b} из беды"]),
    (("подбросить",), "🎈", ["{a} подбрасывает {b} к небу", "{a} подкидывает {b} вверх, как пушинку"]),
    (("сфоткать", "сфотографировать"), "📸", ["{a} делает снимок {b}", "{a} фотографирует {b} на память"]),
    (("честь", "салют"), "🫡", ["{a} отдаёт честь {b}", "{a} вытягивается по струнке перед {b}"]),
    (("накормить",), "🍲", ["{a} кормит {b} горячим борщом", "{a} кормит {b} с ложечки"]),
    # шуточные
    (("толкнуть",), "💨", ["{a} толкает {b} плечом", "{a} легонько толкает {b}"]),
    (("пнуть",), "🦶", ["{a} пинает {b} под зад", "{a} лениво пинает {b}"]),
    (("подзатыльник",), "🤚", ["{a} даёт {b} подзатыльник", "{a} отвешивает {b} лёгкий подзатыльник"]),
    (("пощёчина", "пощечина"), "🖐", ["{a} звонко даёт пощёчину {b}", "{a} отвешивает {b} пощёчину"]),
    (("щекотать",), "🪶", ["{a} щекочет {b}", "{a} безжалостно щекочет {b}, и тот хохочет"]),
    (("дразнить",), "😝", ["{a} показывает язык {b}", "{a} дразнит {b}"]),
    # тёмные (вымышленная сцена, без последствий для игрока)
    (("ударить",), "👊", ["{a} бьёт {b} кулаком в челюсть", "{a} с размаху бьёт {b}"]),
    (("связать",), "⛓", ["{a} связывает {b} верёвкой", "{a} заковывает {b} в наручники"]),
    (("похитить",), "🚐", ["{a} затаскивает {b} в чёрный фургон", "{a} похищает {b} под покровом ночи"]),
    (("запугать",), "😈", ["{a} зловеще смотрит на {b}: «мы ещё поговорим»", "{a} шепчет {b} на ухо что-то зловещее"]),
    (("шантажировать",), "📂", ["{a} показывает {b} папку с компроматом", "{a} шантажирует {b}: «у меня есть кое-что на тебя»"]),
    (("допросить",), "💡", ["{a} светит лампой в лицо {b}: «Говори!»", "{a} допрашивает {b} в тёмной комнате"]),
    (("отравить",), "☠️", ["{a} подсыпает яд в чай {b}", "{a} угощает {b} подозрительным коктейлем"]),
    (("застрелить",), "🔫", ["{a} достаёт пистолет и целится в {b}", "{a} стреляет в {b} — но это оказалась хлопушка 🎉"]),
    (("поджечь",), "🔥", ["{a} поджигает дом {b}", "{a} бросает зажигалку под ноги {b}"]),
    (("взорвать",), "💥", ["{a} взрывает машину {b}", "{a} подкладывает динамит под {b}. БАБАХ!"]),
    (("подставить",), "🕵️", ["{a} подбрасывает {b} улики", "{a} подставляет {b} перед полицией"]),
    (("киллер", "заказать"), "🎯", ["{a} нанимает киллера для {b}", "{a} кладёт конверт с заказом на {b}"]),
    (("сбежать",), "🏃", ["{a} убегает от {b} через окно", "{a} прячется от {b} в багажнике"]),
    (("откупиться",), "💵", ["{a} суёт {b} толстый конверт: «Мы же друзья?»", "{a} пытается откупиться от {b}"]),
]
RP_NAMES = {n: act for act in RP_ACTIONS for n in act[0]}


def rp_is_off(uid: int) -> bool:
    row = db.execute("SELECT rp_off FROM users WHERE id=?", (uid,)).fetchone()
    return bool(row and row["rp_off"])


def rp_make_handler(act):
    names, emoji, phrases = act

    async def handler(m: Message, args: list, u: sqlite3.Row):
        target = m.reply_to_message.from_user if m.reply_to_message else None
        if target is None or target.is_bot or target.id == u["id"]:
            if not args:  # обычные фразы вроде «пять минут» не должны вызывать ответ бота
                await m.reply(f"Ответьте на сообщение игрока командой <code>{names[0]}</code>.")
            return
        now = time.time()
        if now - _rp_last.get(u["id"], 0) < RP_COOLDOWN:
            return
        t = get_user(target.id, target.full_name)
        if rp_is_off(u["id"]):
            await m.reply("У вас РП выключено. Включить: <code>рп вкл</code>")
            return
        if rp_is_off(t["id"]):
            await m.reply(f"{html.escape(t['name'])} отключил(а) РП-команды на себя.")
            return
        _rp_last[u["id"]] = now
        line = random.choice(phrases).format(a=mention(u["id"], u["name"]), b=mention(t["id"], t["name"]))
        extra = " ".join(args).strip()[:RP_MAX_EXTRA]
        await m.answer(f"{emoji} {line}" + (f"\n💬 «{html.escape(extra)}»" if extra else ""))

    return handler


for _act in RP_ACTIONS:
    _h = rp_make_handler(_act)
    for _n in _act[0]:
        assert _n not in COMMANDS, f"РП-команда конфликтует с существующей: {_n}"
        COMMANDS[_n] = _h


@command("рп", "rp", "roleplay")
async def cmd_rp(m: Message, args: list, u: sqlite3.Row):
    if args and args[0].lower() in ("выкл", "off", "откл"):
        db.execute("UPDATE users SET rp_off=1 WHERE id=?", (u["id"],)); db.commit()
        await m.reply("🚫 РП-команды на вас отключены. Включить: <code>рп вкл</code>")
        return
    if args and args[0].lower() in ("вкл", "on"):
        db.execute("UPDATE users SET rp_off=0 WHERE id=?", (u["id"],)); db.commit()
        await m.reply("✅ РП-команды включены.")
        return
    lines = ["🎭 <b>РП-команды</b> — ответьте на сообщение игрока и напишите слово (можно добавить фразу: «обнять привет!»).", ""]
    for names, emoji, _ in RP_ACTIONS:
        lines.append(f"{emoji} {', '.join(names)}")
    lines += ["", "Отключить РП на себя: <code>рп выкл</code> · включить: <code>рп вкл</code>"]
    await m.reply("\n".join(lines))


def game_day():
    """Календарь события и заданий по иркутскому времени."""
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + 8 * 3600))


def winter(day=None):
    date = (day or game_day())[5:]
    return date >= "12-01" or date <= "01-15"


TASKS = {
    "work": ("💼 Отработать смену", 1),
    "mine": ("⛏ Добыть руду", 3),
    "fish": ("🎣 Поймать рыбу", 1),
}


def task_progress(uid, day):
    return dict(db.execute("SELECT task, amount FROM daily_tasks WHERE user_id=? AND day=?", (uid, day)))


def task_tick(uid, task):
    # Вызывается до commit успешного игрового действия.
    if uid == AI_UID:
        return
    db.execute("""
        INSERT INTO daily_tasks(user_id,task,day,amount) VALUES(?,?,?,1)
        ON CONFLICT(user_id,task) DO UPDATE SET day=excluded.day,
        amount=CASE WHEN day=excluded.day THEN MIN(amount+1,?) ELSE 1 END
    """, (uid, task, game_day(), TASKS[task][1]))


def tasks_view(u, notice=""):
    uid, day = u["id"], game_day()
    progress = task_progress(uid, day)
    lines = ["🎄 <b>Ёлка желаний</b> · до 15 января включительно" if winter(day) else "📋 <b>Задания дня</b>"]
    if notice:
        lines.extend(["", notice])
    lines += ["", "Выполните три задания и откройте бесплатный кейс.", ""]
    rows = []
    for key, (title, goal) in TASKS.items():
        n = progress.get(key, 0)
        lines.append(f"{'✅' if n >= goal else '▫️'} {title} · {n}/{goal}")
        if n < goal:
            rows.append([(title, f"nav:{uid}:{key}")])
    case = "winter" if winter(day) else "basic"
    if progress.get("claimed"):
        lines.append("\n🎁 Сегодняшний подарок получен!")
    elif not rows:
        rows.append([("🎁 Открыть бесплатно", f"daily:{uid}:{day}")])
    lines += ["", f"Приз · {CASES[case][0]}", "Обновление в 00:00 по Иркутску."]
    if winter(day):
        lines += ["", "🎄 Ёлочный базар можно купить до 15 января. Доход останется круглый год."]
        rows.append([("🏪 Базар", f"biz:{uid}:shop:0"), ("🎁 Кейсы", f"nav:{uid}:cases")])
    return "\n".join(lines), kbd(rows + nav_rows(uid))


@command("daily", "задания", "ёлка", "елка", "нг", "winter")
async def cmd_tasks(m, args, u):
    text, markup = tasks_view(u)
    await m.reply(text, reply_markup=markup)


async def cb_daily(c, p):
    uid = int(p[0])
    if not await owner_check(c, uid):
        return
    day = p[1]
    ok, note = open_case(uid, "winter" if winter(day) else "basic", gift_day=day)
    text, markup = tasks_view(get_user(uid, c.from_user.full_name), note if ok else "")
    await safe_edit(c.message, text, markup)
    await safe_answer(c, None if ok else note, not ok)


def arcade_view(u, notice=""):
    uid = u["id"]
    row = db.execute("SELECT best FROM arcade WHERE user_id=?", (uid,)).fetchone()
    text = ("🕹 <b>Аркада</b> · без ставок\n"
            "Решайте примеры или считайте предметы. Ошибка сбрасывает серию.\n"
            f"🏆 Личный рекорд · {row['best'] if row else 0}")
    if notice:
        text += "\n\n" + notice
    return text, kbd([[("🧮 Счёт", f"arc:{uid}:math"), ("👀 Найди", f"arc:{uid}:count")],
                      [("🎮 Все игры", f"nav:{uid}:games")]] + nav_rows(uid))


def arcade_round(uid, mode):
    token = secrets.token_hex(5)
    if mode == "math":
        a, b, d = random.randint(2, 12), random.randint(2, 12), random.randint(1, 15)
        question, answer = f"🧮 <b>{a} × {b} + {d} = ?</b>", a*b+d
    else:
        icons = "🎄🎁🎅⛄" if winter() else "🍎🍒🍓🍅"
        target = random.choice(icons)
        items = [random.choice(icons) for _ in range(24)]
        answer = items.count(target)
        question = f"👀 <b>Сколько {target} на поле?</b>\n\n" + "\n".join("".join(row) for row in chunk(items, 6))
    choices = random.sample([x for x in range(max(0, answer-4), answer+5) if x != answer], 3) + [answer]
    random.shuffle(choices)
    with db:
        db.execute("""INSERT INTO arcade(user_id,token,answer,mode) VALUES(?,?,?,?)
                      ON CONFLICT(user_id) DO UPDATE SET token=excluded.token,
                      answer=excluded.answer,mode=excluded.mode""", (uid, token, answer, mode))
    buttons = [(str(x), f"arc:{uid}:pick:{token}:{x}") for x in choices]
    return question, kbd([buttons, [("⬅️ Аркада", f"nav:{uid}:arcade")]])


@command("arcade", "аркада")
async def cmd_arcade(m, args, u):
    text, markup = arcade_view(u)
    await m.reply(text, reply_markup=markup)


async def cb_arcade(c, p):
    uid, mode = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    notice = ""
    if mode == "pick":
        with db:
            row = db.execute("SELECT * FROM arcade WHERE user_id=? AND token=? AND token!=''", (uid, p[2])).fetchone()
            if row:
                mode = row["mode"]
                correct = int(p[3]) == row["answer"]
                streak = row["streak"] + 1 if correct else 0
                db.execute("UPDATE arcade SET token='',streak=?,best=MAX(best,?) WHERE user_id=?", (streak, streak, uid))
                db.execute("UPDATE users SET games=games+1 WHERE id=?", (uid,))
                notice = f"✅ Верно! Серия · {streak}" if correct else f"Ответ · {row['answer']}. Начните новую серию!"
        if not row:
            return await safe_answer(c, "Этот раунд завершён. Откройте /arcade.")
    if mode not in ("math", "count"):
        return await safe_answer(c)
    text, markup = arcade_round(uid, mode)
    await safe_edit(c.message, (notice + "\n\n" if notice else "") + text, markup)
    await safe_answer(c)


VIEWS = {
    "daily": tasks_view,
    "arcade": arcade_view,
    "profile": profile_view,
    "earn": earn_view,
    "store": store_view,
    "work": work_view,
    "biz": biz_main_view,
    "games": games_view,
    "top": top_view,
    "promo": promo_view,
    "mine": lambda u: mine_view(u["id"]),
    "factory": lambda u: factory_view(u["id"]),
    "crypto": lambda u: crypto_view(u["id"]),
    "bank": bank_view,
    "clans": lambda u: clan_view(u["id"]),
    "cases": lambda u: cases_view(u),
    "classes": lambda u: classes_view(u),
    "weapons": lambda u: weapons_view(u),
    "shop": lambda u: shop_view(u),
    "potions": lambda u: potions_view(u),
    "fish": lambda u: fish_view(u["id"]),
    "hall": hall_view,
    "about": about_view,
    "bar": lambda u: bar_view(u),
}


async def cb_nav(c: CallbackQuery, p: list):
    uid, where = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    promo_waiting.pop(uid, None)
    admin_waiting.pop(uid, None)
    btc_waiting.pop(uid, None)
    bank_waiting.pop(uid, None)
    u = get_user(uid, c.from_user.full_name)
    note = None
    bar_waiting.pop(uid, None)
    if where == "bonus":
        _, note = claim_bonus(u)
        where = "profile"
    view = VIEWS.get(where)
    if view is None:
        await safe_answer(c)
        return
    text, markup = view(get_user(uid, c.from_user.full_name))
    if where == "bank":
        bank_waiting[uid] = (c.message.chat.id, time.time())
    await safe_edit(c.message, text, markup)
    await safe_answer(c, note, bool(note))


async def cb_work(c: CallbackQuery, p: list):
    uid, idx = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    ok, text = do_work(u, idx)
    if not ok:
        await safe_answer(c, text, True)
        return
    await safe_edit(c.message, text, work_done_markup(uid))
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
            "Три семёрки x2 · три одинаковых x1.75 · пара x1.25.\n"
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
    elif where == "dice":
        text = (
            f"🎲 <b>Кубик</b> · баланс {fmt(u['balance'])}\nВыберите ставку, затем чётное или нечётное (x{DICE_PAYOUT:g}).\n"
            "Своя ставка: <code>кубик чёт 777</code>"
        )
        markup = kbd(chunk([(fmt(b), f"dc:{uid}:{b}") for b in BET_PRESETS], 3) + [back])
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
        [("⬅️ Другая ставка", f"g:{uid}:roul")],
    ]
    await safe_edit(c.message, f"🎡 <b>Рулетка</b> · ставка {fmt(bet)}\nНа что ставите?", kbd(rows))
    await safe_answer(c)


async def cb_roul(c: CallbackQuery, p: list):
    uid, bet, ch = int(p[0]), int(p[1]), p[2]
    if not await owner_check(c, uid):
        return
    spec = {"r": ("red", None), "b": ("black", None)}.get(ch)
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


# ───────────────────────── Казино: кубик (чёт / нечёт) ─────────────────────────
DICE_PAYOUT = 1.8   # выплата за угаданную чётность (шанс 50%, было 1.9)
EVEN_WORDS = ("чет", "чёт", "четное", "чётное", "четный", "чётный", "even", "ч")
ODD_WORDS = ("нечет", "нечёт", "нечетное", "нечётное", "нечетный", "нечётный", "odd", "н")


def parse_parity(word: str):
    w = word.lower().strip(".,!")
    if w in ODD_WORDS:
        return "odd"
    if w in EVEN_WORDS:
        return "even"
    return None


def dice_play(uid: int, bet: int, parity: str):
    """→ текст результата или None, если не хватило денег."""
    if not charge(uid, bet):
        return None
    bump_games(uid)
    roll = random.randint(1, 6)
    result = "even" if roll % 2 == 0 else "odd"
    win = int(bet * DICE_PAYOUT) if result == parity else 0
    if win:
        change_balance(uid, win)
    names = {"even": "чётное", "odd": "нечётное"}
    if win:
        record_try("win_big", uid, win - bet, "кубик")
    text = f"🎲 Выпало: <b>{roll}</b> — {names[result]} (вы ставили на {names[parity]})\n"
    text += f"🎉 Выигрыш: +{fmt(win - bet)}" if win else f"😢 Проигрыш: −{fmt(bet)}"
    return f"{text}\nБаланс: <b>{fmt(balance_of(uid))}</b>{broke_hint(uid)}"


@command("dice", "кубик", "кости", "кубики", "куб")
async def cmd_dice(m: Message, args: list, u: sqlite3.Row):
    usage = "🎲 Кубик: <code>кубик чёт 1000</code> или <code>кубик нечет 500</code> (чётное — x1.9). Или откройте /games"
    parity, bet_word = None, None
    for a in args:
        p = parse_parity(a)
        if p and parity is None:
            parity = p
        elif bet_word is None:
            bet_word = a
    if parity is None or bet_word is None:
        await m.reply(usage)
        return
    bet = await get_bet(m, [bet_word], u, usage)
    if bet is None:
        return
    text = dice_play(u["id"], bet, parity)
    await m.reply(text or "Не хватает денег.")


async def cb_dice(c: CallbackQuery, p: list):
    uid, bet = int(p[0]), int(p[1])
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    if bet < MIN_BET or u["balance"] < bet:
        await safe_answer(c, f"Не хватает денег. Баланс: {fmt(u['balance'])}", True)
        return
    if len(p) == 2:
        rows = [[("2️⃣4️⃣6️⃣ Чётное", f"dc:{uid}:{bet}:e"), ("1️⃣3️⃣5️⃣ Нечётное", f"dc:{uid}:{bet}:o")],
                [("⬅️ Другая ставка", f"g:{uid}:dice")]]
        await safe_edit(c.message, f"🎲 <b>Кубик</b> · ставка {fmt(bet)}\nНа что ставите? Выплата x{DICE_PAYOUT:g}.", kbd(rows))
        await safe_answer(c)
        return
    parity = {"e": "even", "o": "odd"}.get(p[2])
    if parity is None:
        await safe_answer(c)
        return
    text = dice_play(uid, bet, parity)
    if text is None:
        await safe_answer(c, f"Не хватает денег. Баланс: {fmt(balance_of(uid))}", True)
        return
    rows = [[(f"🔁 Ещё раз · {fmt(bet)}", f"dc:{uid}:{bet}:{p[2]}")],
            [("🎲 Другая ставка", f"g:{uid}:dice"), ("🎮 Игры", f"g:{uid}:menu")]]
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
    bump_games(uid)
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
    bump_games(d["a"])
    bump_games(d["b"])
    winner, loser = random.sample([d["a"], d["b"]], 2)
    pot = bet * 2
    payout = pot - int(pot * DUEL_FEE)
    econ_add("sink_duel_fee", pot - payout)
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
    not_owned = "Этот бизнес вам не принадлежит"

    def receipt(net: int, tax: int, title: str) -> str:
        return cash_receipt(uid, net, f"{title}\n🧾 Налог удержан: −{fmt(tax)} 💰", pot_tag(uid, "money"))

    if action == "main":
        view = "main"
    elif action == "shop":
        view = "shop"
    elif action == "card":
        if row is None:
            note, alert = not_owned, True
        else:
            view = "card"
    elif action == "colall":
        net, tax = collect_rows(uid)
        note = receipt(net, tax, "🏢 <b>Доход бизнесов собран</b>") if net else "Пока нечего собирать"
    elif action == "col":
        if row is None:
            note, alert = not_owned, True
        else:
            net, tax = collect_rows(uid, bid)
            note = receipt(net, tax, "🏢 <b>Доход собран</b>") if net else "Пока нечего собирать"
            view = "card"
    elif action in ("tax", "taxall"):  # кнопки из старых сообщений
        note, alert = "🧾 Налог теперь удерживается автоматически при сборе прибыли.", True
        view = "card" if (action == "tax" and row is not None) else "main"
    elif action == "buy":
        view = "shop"
        if biz is None or row is not None:
            note, alert = "Этот бизнес уже куплен", True
        elif bid == "tree" and not winter():
            note, alert = "Базар доступен с 1 декабря по 15 января", True
        elif not charge(uid, biz[2], "biz_buy"):
            note, alert = "Не хватает денег", True
        else:
            db.execute("INSERT INTO biz(user_id, biz_id, level, last_collect) VALUES(?,?,1,?)", (uid, bid, now))
            db.commit()
            note, view = f"Куплено: {biz[1]} 🎉", "card"
    elif action == "up":
        if row is None:
            note, alert = not_owned, True
        else:
            view = "card"
            if row["level"] >= MAX_BIZ_LEVEL:
                note, alert = "Максимальный уровень", True
            else:
                cost = upgrade_cost(biz[2], row["level"])
                if not charge(uid, cost, "biz_buy"):
                    note, alert = "Не хватает денег", True
                else:
                    net, _ = collect_rows(uid, bid)  # накопленное зачисляем до улучшения
                    db.execute("UPDATE biz SET level=level+1 WHERE user_id=? AND biz_id=?", (uid, bid))
                    db.commit()
                    note = f"⬆️ Уровень {row['level'] + 1}!" + (f" Накопленное +{fmt(net)} зачислено." if net else "")
    elif action == "mgr":
        if row is None:
            note, alert = not_owned, True
        else:
            view = "card"
            if row["manager"]:
                note, alert = "Менеджер уже нанят", True
            elif not charge(uid, biz[2], "biz_buy"):
                note, alert = "Не хватает денег", True
            else:
                db.execute("UPDATE biz SET manager=1 WHERE user_id=? AND biz_id=?", (uid, bid))
                db.commit()
                note = f"🧑‍💼 Менеджер нанят! Копится до {BIZ_MANAGER_HOURS} ч."
    elif action == "sell":
        view = "sell" if row else "main"
    elif action == "sellok":
        if row is None:
            note, alert = not_owned, True
        else:
            value = sell_value(row)
            net, tax = collect_rows(uid, bid)  # накопленное с налогом зачисляется отдельно
            db.execute("DELETE FROM biz WHERE user_id=? AND biz_id=?", (uid, bid))
            db.commit()
            change_balance(uid, value)
            title = "💸 <b>Бизнес продан</b>" + (f"\n🧾 Налог с накопленного: −{fmt(tax)} 💰" if tax else "")
            note = cash_receipt(uid, value + net, title)
    else:
        await safe_answer(c)
        return

    u = get_user(uid, c.from_user.full_name)
    if view == "shop":
        text, markup = biz_shop_view(u, int(p[2]) if action == "shop" and p[2].isdigit() else 0)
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


async def cb_luxury(c: CallbackQuery, p: list):
    viewer_uid, action = int(p[0]), p[1]
    if c.from_user.id != viewer_uid:
        await safe_answer(c, "Эта кнопка не для вас", True)
        return
    if action == "view":
        target_uid = int(p[2])
        target = db.execute("SELECT name FROM users WHERE id=?", (target_uid,)).fetchone()
        if target is None:
            await safe_answer(c, "Игрок не найден", True)
            return
        text = luxury_assets_text(target_uid, target["name"])
        await safe_edit(c.message, text, kbd([[ ("⬅️ Назад к профилю", f"nav:{viewer_uid}:profile") ]]))
        await safe_answer(c)
        return
    if action == "mine":
        text = luxury_assets_text(viewer_uid, "ваше")
        await safe_edit(c.message, text, kbd([[ ("💎 Магазин роскоши", f"lux:{viewer_uid}:menu"), ("🏠 Меню", f"nav:{viewer_uid}:profile") ]]))
        await safe_answer(c)
        return
    if action == "buy":
        item_id = p[2]
        item = LUXURY_BY_ID.get(item_id)
        if item is None:
            await safe_answer(c, "Такого предмета нет", True)
            return
        exists = db.execute("SELECT 1 FROM luxury_assets WHERE user_id=? AND item_id=?", (viewer_uid, item_id)).fetchone()
        if exists:
            note = "Этот предмет уже есть у вас."
        elif not charge(viewer_uid, item[3] + int(item[3] * tax_rate("luxury"))):
            note = f"Не хватает денег. Нужно {fmt(item[3] + int(item[3] * tax_rate('luxury')))} 💰 (с налогом на роскошь {tax_pct('luxury')}%)"
        else:
            lux_tax = take_tax("luxury", item[3])
            econ_add("sink_luxury", item[3])
            db.execute("INSERT INTO luxury_assets(user_id,item_id,bought_at) VALUES(?,?,?)", (viewer_uid, item_id, int(time.time())))
            db.commit()
            note = f"🎉 Куплено: {item[2]}!\nПотрачено: −{fmt(item[3] + lux_tax)} 💰" + (f" (в т.ч. налог на роскошь {tax_pct('luxury')}%: {fmt(lux_tax)})" if lux_tax else "")
        text, markup = luxury_view(viewer_uid, note, lux_tab_of(item))
        await safe_edit(c.message, text, markup)
        await safe_answer(c)
        return
    if action == "tab":
        text, markup = luxury_view(viewer_uid, "", p[2] if len(p) > 2 else "")
        await safe_edit(c.message, text, markup)
        await safe_answer(c)
        return
    text, markup = luxury_view(viewer_uid)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)



# ───────────────────────── Настройки, DeepSeek (с экономией токенов) ─────────────────────────

DEEPSEEK_KEY = (os.getenv("TOKAFF_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "").strip()
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")
DEEPSEEK_BASE_URL = (os.getenv("DEEPSEEK_BASE_URL") or "https://tokaiff.ru/v1").strip().rstrip("/")
DEEPSEEK_URL = DEEPSEEK_BASE_URL + "/chat/completions"
AI_DAILY_TOKENS = _env_int("AI_DAILY_TOKENS", 150_000)   # потолок токенов в сутки на всё; выше — готовые фразы без ИИ
AI_USER_DAILY = _env_int("AI_USER_DAILY", 80)            # живых ответов бармена на одного игрока в сутки
AI_USER_GAP = 2                                          # секунд между ответами бармена одному игроку
AI_REPLY_TOKENS = 120                                   # жёсткий потолок ответа бармена
AI_STORY_TOKENS = 120                                   # истории тоже ограничены 120 токенами
_ai_session = None
_ai_last = {"ok": None, "err": "ещё не было запросов", "ts": 0}   # итог последнего запроса к DeepSeek — виден в /aitest и /aibot
_ai_pruned_day = ""


def get_setting(key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    db.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    db.commit()


def incr_setting(key: str, n: int = 1) -> int:
    try:
        cur = int(get_setting(key, "0"))
    except ValueError:
        cur = 0
    set_setting(key, str(cur + n))
    return cur + n


def _ai_day() -> str:
    global _ai_pruned_day
    day = time.strftime("%Y%m%d", time.gmtime())
    if day != _ai_pruned_day:   # чистим вчерашние счётчики, чтобы таблица не росла
        db.execute("DELETE FROM settings WHERE key LIKE 'aiday\\_%' ESCAPE '\\' AND key NOT LIKE ?", (f"aiday\\_{day}\\_%",))
        db.commit()
        _ai_pruned_day = day
    return day


def ai_tokens_today() -> int:
    try:
        return int(get_setting(f"aiday_{_ai_day()}_tokens", "0"))
    except ValueError:
        return 0


def _ai_note(ok, err: str = "") -> None:
    _ai_last.update(ok=ok, err=err, ts=time.time())


AI_LIMITS = {   # имя → (настройка, значение по умолчанию, описание); админ меняет командой /ailimit
    "tokens": ("ai_lim_tokens", lambda: AI_DAILY_TOKENS, "токенов в сутки на всё (0 — ИИ выключен)"),
    "users": ("ai_lim_users", lambda: AI_USER_DAILY, "ответов бармена одному игроку в сутки"),
    "chat": ("ai_lim_chat", lambda: AI_CHAT_DAILY, "реплик фармилы в чат в сутки"),
    "reply": ("ai_lim_reply", lambda: AI_REPLY_TOKENS, "макс. токенов обычного ответа бармена"),
    "story": ("ai_lim_story", lambda: AI_STORY_TOKENS, "макс. токенов истории/анекдота"),
}


def ai_lim(name: str) -> int:
    key, default, _ = AI_LIMITS[name]
    try:
        return max(0, int(get_setting(key, "")))
    except ValueError:
        return int(default())


_ai_log_ready = False


def ai_log_add(tag: str, model: str, usage: dict, ms: int) -> None:
    """Журнал каждого запроса: сколько токенов ушло на вопрос, на скрытые рассуждения и на ответ."""
    global _ai_log_ready
    if not _ai_log_ready:
        db.execute("CREATE TABLE IF NOT EXISTS ai_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, tag TEXT NOT NULL, model TEXT NOT NULL, "
                   "prompt INTEGER NOT NULL, completion INTEGER NOT NULL, reasoning INTEGER NOT NULL, total INTEGER NOT NULL, ms INTEGER NOT NULL)")
        _ai_log_ready = True
    det = usage.get("completion_tokens_details") or {}
    db.execute("INSERT INTO ai_log(ts,tag,model,prompt,completion,reasoning,total,ms) VALUES(?,?,?,?,?,?,?,?)",
               (int(time.time()), tag, model[:60], int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
                int(det.get("reasoning_tokens") or 0), int(usage.get("total_tokens") or 0), ms))
    db.execute("DELETE FROM ai_log WHERE id < (SELECT MAX(id) FROM ai_log) - 300")
    db.commit()


def ai_model() -> str:
    return get_setting("ai_model", "") or DEEPSEEK_MODEL


async def ai_list_models() -> list:
    """Список моделей, которые реально есть у провайдера (GET /models)."""
    global _ai_session
    if _ai_session is None or _ai_session.closed:
        _ai_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
    async with _ai_session.get(DEEPSEEK_BASE_URL + "/models", headers={"Authorization": f"Bearer {DEEPSEEK_KEY}"}) as resp:
        if resp.status != 200:
            return []
        data = await resp.json()
    return [str(x.get("id")) for x in (data.get("data") or []) if x.get("id")]


def ai_choose_model(ids: list):
    """Дешёвая и быстрая модель для коротких реплик: без «reasoner/o1/pro/opus»."""
    bad = ("reason", "r1", "o1", "o3", "pro", "opus", "embed", "whisper", "image", "tts", "vision", "think")
    ok = [i for i in ids if not any(b in i.lower() for b in bad)] or ids
    for i in ok:   # любимая модель: DeepSeek flash (лучше версия с «4»)
        low = i.lower()
        if "deepseek" in low and "flash" in low and "4" in low:
            return i
    for i in ok:
        if "deepseek" in i.lower() and "flash" in i.lower():
            return i
    for key in ("deepseek", "mini", "flash", "haiku", "lite", "gpt", "gemini", "qwen", "llama"):
        for i in ok:
            if key in i.lower():
                return i
    return ok[0] if ok else None


async def deepseek_ask(system: str, user: str, max_tokens: int = AI_REPLY_TOKENS, history=None, max_chars: int = 240, _retry: bool = True, tag: str = "ai"):
    """Один короткий запрос к DeepSeek. None — нет ключа, исчерпан дневной лимит токенов или ошибка (причина — в _ai_last)."""
    global _ai_session
    if not DEEPSEEK_KEY:
        _ai_note(False, "переменная TOKAFF_API_KEY не задана (или пустая)")
        return None
    if ai_tokens_today() >= ai_lim("tokens"):
        _ai_note(False, f"исчерпан дневной лимит токенов ({ai_lim('tokens')})")
        return None
    try:
        # Бармену не нужны длинные рассуждения: ограничиваем генерацию на уровне API,
        # а не только обрезаем уже оплаченный ответ после получения.
        if tag == "bar":
            max_tokens = max(32, min(int(max_tokens), 120))
        if _ai_session is None or _ai_session.closed:
            _ai_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        payload = {"model": ai_model(), "max_tokens": max_tokens, "temperature": 0.8,
                   "thinking": {"type": "disabled"},
                   "messages": [{"role": "system", "content": system}] + list(history or []) + [{"role": "user", "content": user}]}
        t_req = time.time()
        async with _ai_session.post(DEEPSEEK_URL, json=payload, headers={"Authorization": f"Bearer {DEEPSEEK_KEY}"}) as resp:
            if resp.status != 200:
                body = (await resp.text())[:200].replace("\n", " ")
                # Некоторые OpenAI-совместимые прокси не знают параметр thinking.
                # Пробуем тот же запрос без него, чтобы совместимость не ломала бармена.
                if resp.status == 400 and "thinking" in body.lower():
                    payload.pop("thinking", None)
                    async with _ai_session.post(DEEPSEEK_URL, json=payload, headers={"Authorization": f"Bearer {DEEPSEEK_KEY}"}) as retry_resp:
                        if retry_resp.status == 200:
                            data = await retry_resp.json()
                        else:
                            retry_body = (await retry_resp.text())[:200].replace("\n", " ")
                            _ai_note(False, f"HTTP {retry_resp.status}: {retry_body}")
                            logging.warning("DeepSeek retry без thinking: HTTP %s %s", retry_resp.status, retry_body)
                            return None
                elif resp.status in (400, 404) and _retry and ("модел" in body.lower() or "model" in body.lower()):
                    ids = await ai_list_models()   # модель из настроек не подошла — берём подходящую из списка провайдера
                    pick = ai_choose_model([i for i in ids if i != ai_model()])
                    if pick:
                        set_setting("ai_model", pick)
                        logging.warning("ИИ: модель переключена на %s (доступно: %s)", pick, ", ".join(ids[:15]))
                        return await deepseek_ask(system, user, max_tokens, history, max_chars, False, tag)
                    hint = {401: " (неверный ключ)", 402: " (на счёте DeepSeek нет денег)", 429: " (слишком много запросов)"}.get(resp.status, "")
                    logging.warning("DeepSeek: HTTP %s %s", resp.status, body)
                    _ai_note(False, f"HTTP {resp.status}{hint}: {body}")
                    return None
                else:
                    hint = {401: " (неверный ключ)", 402: " (на счёте DeepSeek нет денег)", 429: " (слишком много запросов)"}.get(resp.status, "")
                    logging.warning("DeepSeek: HTTP %s %s", resp.status, body)
                    _ai_note(False, f"HTTP {resp.status}{hint}: {body}")
                    return None
            else:
                data = await resp.json()
        used = int((data.get("usage") or {}).get("total_tokens") or 0)
        try:
            ai_log_add(tag, ai_model(), data.get("usage") or {}, int((time.time() - t_req) * 1000))
        except Exception:
            logging.exception("ai_log")
        if used:
            incr_setting(f"aiday_{_ai_day()}_tokens", used)
        text = (data["choices"][0]["message"]["content"] or "").strip().strip('"«»')
        if not text:
            _ai_note(False, "DeepSeek вернул пустой ответ")
            return None
        _ai_note(True, "")
        return text[:max_chars]
    except Exception as e:
        logging.warning("DeepSeek не ответил: %r", e)
        _ai_note(False, f"{type(e).__name__}: {e}"[:200])
        return None


# ───────────────────────── Бар ─────────────────────────

BAR_DRINKS = {
    "beer": ("🍺 Пиво", 1_000),
    "whisky": ("🥃 Виски", 25_000),
    "champagne": ("🥂 Шампанское", 250_000),
    "wine": ("🍷 Выдержанное вино", 1_000_000),
}
BAR_FLAVOR = {
    "beer": ["Холодное, как надо! Пенка — загляденье.", "Классика. Макс подвигает кружку по стойке.", "Свежее разливное. Хорошая пятница, а?"],
    "whisky": ["Односолодовый. Пейте медленно, наслаждайтесь.", "Макс кивает: «Мужской выбор».", "Лёд? Нет? Тогда чистый, как слеза."],
    "champagne": ["Хлопок пробки — все оборачиваются. Вы звезда вечера!", "Пузырьки щекочут нос. Праздник удался!", "За красивую жизнь! Макс подмигивает."],
    "wine": ["Урожай столетней давности. Макс держит бутылку двумя руками.", "Бархатный, глубокий. Вы разбираетесь в жизни.", "Дорого, зато в историю бара вы вошли."],
}
BAR_DRINK_LIMIT = 8            # столько напитков за 30 минут — потом Макс притормозит
BAR_TALK_TTL = 300             # режим разговора выключается после 5 минут тишины
bar_waiting = {}               # uid -> (chat_id, время последней реплики)
bar_recent = {}                # uid -> [времена последних напитков]
bar_last_ai = {}               # uid -> время последнего живого ответа

SINK_LABELS["sink_bar"] = "🍸 Бар"


def bar_view(u, notice: str = ""):
    uid = u["id"]
    rows = db.execute("SELECT drink, qty, spent FROM bar_stats WHERE user_id=?", (uid,)).fetchall()
    stat = {r["drink"]: r for r in rows}
    lines = ["🍸 <b>БАР «КОСМО»</b>"]
    if notice:
        lines += ["", notice]
    lines += ["", f"💰 Баланс: <b>{fmt(u['balance'])}</b>", ""]
    for k, (title, price) in BAR_DRINKS.items():
        lines.append(f"{title} — {fmt(price)}")
    lines += ["", "🧑‍🍳 Бармен Макс ответит на любой вопрос, а если попросить — расскажет историю или анекдот. Нажмите «Поговорить» или напишите «бармен привет»."]
    if stat:
        lines += ["", "🧾 Вы выпили: " + ", ".join(f"{BAR_DRINKS[k][0].split()[0]}×{r['qty']}" for k, r in stat.items() if k in BAR_DRINKS)]
    keys = [[(f"{t.split()[0]} {fmt_short(pr)}", f"bar:{uid}:buy:{k}") for k, (t, pr) in list(BAR_DRINKS.items())[:2]],
            [(f"{t.split()[0]} {fmt_short(pr)}", f"bar:{uid}:buy:{k}") for k, (t, pr) in list(BAR_DRINKS.items())[2:]],
            [("💬 Поговорить с барменом", f"bar:{uid}:talk")],
            [("⬅️ Назад", f"nav:{uid}:store")]]
    return "\n".join(lines), kbd(keys)


def bar_buy(uid: int, drink: str, flavor: str = None):
    if drink not in BAR_DRINKS:
        return False, "Такого напитка нет."
    now = time.time()
    recent = [t for t in bar_recent.get(uid, []) if now - t < 1800]
    bar_recent[uid] = recent
    if len(recent) >= BAR_DRINK_LIMIT:
        return False, "🧑‍🍳 Макс отбирает бокал: «Хватит на сегодня, друг. Передохните!»"
    title, price = BAR_DRINKS[drink]
    if not charge(uid, price, "bar"):
        return False, f"Не хватает денег: {title} стоит {fmt(price)} 💰"
    db.execute("INSERT INTO bar_stats(user_id,drink,qty,spent) VALUES(?,?,1,?) "
               "ON CONFLICT(user_id,drink) DO UPDATE SET qty=qty+1, spent=spent+excluded.spent", (uid, drink, price))
    db.commit()
    recent.append(now)
    extra = " 🥴 Вы уже слегка навеселе." if len(recent) >= 5 else ""
    line = flavor if flavor is not None else random.choice(BAR_FLAVOR[drink])
    return True, f"{title} — <b>−{fmt(price)}</b> 💰\n🧑‍🍳 {line}{extra}"


BARTENDER_SYS = ("Ты бармен Макс по имени Макс в обычном уютном баре. Общайся живо, естественно и по-русски, "
                 "как постоянный собеседник: помни предыдущие реплики из переданной истории и отвечай с учётом контекста. "
                 "Не повторяй приветствие в каждом сообщении, не отвечай шаблонно и не уходи от вопроса. "
                 "Обычно отвечай 1–3 короткими предложениями. Если просят историю или анекдот — коротко, но с концовкой. "
                 "Не утверждай, что ты реальный человек, но не упоминай ИИ без прямого вопроса. Про космос не упоминай.")
STORY_WORDS = ("расскажи", "история", "историю", "анекдот", "байк", "шутк", "сказк", "рассказ", "факт", "легенд", "поведай")


def trim_sentence(text: str) -> str:
    """Если ответ оборвался на полуслове (кончились токены) — режем до последнего законченного предложения."""
    if text and text[-1] in ".!?…»)":
        return text
    cut = max(text.rfind(". "), text.rfind("! "), text.rfind("? "), text.rfind("."), text.rfind("!"), text.rfind("?"))
    return text[:cut + 1] if cut > len(text) * 0.4 else text


async def bartender_say(uid: int, situation: str, fallback: str, max_tokens: int = 45) -> str:
    """Живая реплика Макса по ситуации (заказ напитка, приветствие). Заготовка — только если ИИ недоступен."""
    return fallback   # заказы и приветствия — готовые фразы: ИИ тут не нужен, экономим токены


async def bar_buy_ai(uid: int, drink: str):
    ok, text = bar_buy(uid, drink, flavor="@@")
    if not ok:
        return ok, text
    title, price = BAR_DRINKS[drink]
    line = await bartender_say(uid, f"гость заказал {title} за {fmt(price)} игровых монет", random.choice(BAR_FLAVOR[drink]))
    return True, text.replace("@@", line)


BARTENDER_CANNED = [
    (("привет", "здаров", "хай", "добрый"), ["Здравствуйте! Чего желаете?", "О, гость! Присаживайтесь."]),
    (("как дела", "как ты", "что нового"), ["Бокалы блестят, клиенты довольны. А у вас?", "Живу баром. Налить что-нибудь?"]),
    (("спасибо", "благодар"), ["Всегда пожалуйста!", "Для вас — с душой."]),
    (("деньги", "богат", "миллион"), ["Деньги приходят и уходят, а хороший бокал остаётся.", "Вино за миллион — отличный способ расстаться с лишним."]),
    (("совет", "посовет", "что выпить"), ["Если грустно — виски. Если праздник — шампанское.", "Новичкам — пиво. Богачам — вино."]),
]
BARTENDER_FALLBACK = ["Хм, интересно. Налить ещё?", "Понимаю вас. Давайте за это выпьем!", "Ха! Такого у нас ещё не рассказывали.", "Стойка слушает. Что будете?"]


def bartender_canned(text: str) -> str:
    low = text.lower()
    for keys, answers in BARTENDER_CANNED:
        if any(k in low for k in keys):
            return random.choice(answers)
    return random.choice(BARTENDER_FALLBACK)


def bartender_load_history(uid: int, limit: int = 8) -> list:
    """Загружает последние 4 пары реплик из SQLite — память переживает перезапуск бота."""
    rows = db.execute(
        "SELECT role, content FROM bar_dialogue WHERE user_id=? ORDER BY id DESC LIMIT ?",
        (uid, limit),
    ).fetchall()
    # Ограничиваем объём контекста, чтобы память не раздувала стоимость каждого запроса.
    return [{"role": r["role"], "content": str(r["content"])[:350]} for r in reversed(rows)]


def bartender_save_turn(uid: int, user_text: str, answer: str) -> None:
    """Сохраняет обмен и оставляет в БД только последние 8 сообщений пользователя."""
    now = int(time.time())
    db.executemany(
        "INSERT INTO bar_dialogue(user_id, role, content, created) VALUES(?,?,?,?)",
        [
            (uid, "user", str(user_text)[:350], now),
            (uid, "assistant", str(answer)[:500], now),
        ],
    )
    db.execute(
        "DELETE FROM bar_dialogue WHERE user_id=? AND id NOT IN "
        "(SELECT id FROM bar_dialogue WHERE user_id=? ORDER BY id DESC LIMIT 8)",
        (uid, uid),
    )
    db.commit()


async def bartender_reply(uid: int, text: str) -> str:
    text = " ".join(text.split())[:300]
    now = time.time()
    key = f"aiday_{_ai_day()}_u{uid}"
    used = int(get_setting(key, "0") or 0)
    if now - bar_last_ai.get(uid, 0) < AI_USER_GAP:
        return "🧑‍🍳 <i>Макс протирает бокал и просит минутку…</i>"
    answer = None
    if used < ai_lim("users"):
        story = any(w in text.lower() for w in STORY_WORDS)
        hist = bartender_load_history(uid, 8)
        answer = await deepseek_ask(
            BARTENDER_SYS, text,
            min(ai_lim("story") if story else ai_lim("reply"), 120),
            hist, 500, True, "bar"
        )
        if answer:
            answer = trim_sentence(answer)
            bar_last_ai[uid] = now
            incr_setting(key)
    from_ai = bool(answer)
    if not answer:
        answer = bartender_canned(text)
        bar_last_ai[uid] = now
    bartender_save_turn(uid, text, answer)
    tag = ""
    if uid in ADMIN_IDS:   # только админам: видно, ответил ИИ или сработала заготовка и почему
        tag = "\n<i>[ИИ]</i>" if from_ai else f"\n<i>[заготовка: {html.escape(_ai_last['err'] or 'лимит ответов игрока')[:120]}]</i>"
    return "🧑‍🍳 <b>Макс:</b> " + html.escape(answer) + tag


@command("bar", "бар", "паб")
async def cmd_bar(m: Message, args: list, u: sqlite3.Row):
    text, markup = bar_view(u)
    await m.reply(text, reply_markup=markup)


@command("bartender", "бармен", "макс")
async def cmd_bartender(m: Message, args: list, u: sqlite3.Row):
    if not args:
        bar_waiting[u["id"]] = (m.chat.id, time.time())
        hello = await bartender_say(u["id"], f"в бар зашёл гость по имени {u['name'][:20]}, поприветствуй и предложи поговорить или выпить", "Слушаю вас! Пишите, что на душе.", 50)
        await m.reply(f"🧑‍🍳 <b>Макс:</b> {hello}\n<i>Чтобы уйти — напишите «выйти».</i>")
        return
    await m.reply(await bartender_reply(u["id"], " ".join(args)))


async def cb_bar(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    if not await owner_check(c, uid):
        return
    u = get_user(uid, c.from_user.full_name)
    if action == "buy":
        ok, note = await bar_buy_ai(uid, p[2] if len(p) > 2 else "")
        if not ok:
            await safe_answer(c, re.sub(r"<[^>]+>", "", note), True)
            return
        text, markup = bar_view(get_user(uid, c.from_user.full_name), note)
        await safe_edit(c.message, text, markup)
        await safe_answer(c)
        return
    if action == "talk":
        bar_waiting[uid] = (c.message.chat.id, time.time())
        await safe_answer(c)
        hello = await bartender_say(uid, f"в бар зашёл гость по имени {u['name'][:20]}, поприветствуй и предложи поговорить или выпить", "Слушаю вас! Просто пишите сообщением.", 50)
        await c.message.answer(f"🧑‍🍳 <b>Макс:</b> {hello}\n<i>Чтобы уйти — напишите «выйти».</i>")
        return
    text, markup = bar_view(u)
    await safe_edit(c.message, text, markup)
    await safe_answer(c)


# ───────────────────────── Умные налоги (без ИИ — по правилам) ─────────────────────────

SMART_TAX_SEC = _env_int("SMART_TAX_SEC", 3600)          # как часто подстраивать
SMART_GROWTH_HI = 0.04                                   # рост количества денег в сутки выше 4% — поднимаем налоги
SMART_GROWTH_LO = 0.01                                   # ниже 1% — снижаем
SMART_TOP1_SHARE = 0.30                                  # один игрок держит больше 30% всех денег — давим «верхушку»
SMART_CAPS = {"work": 12, "ore": 12, "biz": 35, "bank": 25, "transfer": 8, "luxury": 20, "fish": 12}
SMART_SOURCE_TAX = {"work": "work", "ore": "ore", "biz": "biz", "bank_interest": "bank", "fish": "fish"}


def smart_tax_on() -> bool:
    return get_setting("smart_tax", "0") == "1"


def smart_tax_metrics():
    """→ (рост денег за сутки в долях, доля топ-1, печатается/сутки, сгорает/сутки, всего денег)."""
    f = flow_sums(2)
    elapsed = 1 + (time.time() % 86400) / 86400
    src = sum(v for k, v in f.items() if k in FLOW_LABELS) / elapsed
    snk = sum(v for k, v in f.items() if k in SINK_LABELS) / elapsed
    people, treasury = econ_snapshot()
    real = [v["worth"] for uid_, v in people.items() if uid_ > 0] or [0]
    supply = max(1, sum(real) + treasury)
    smart_tax_metrics.players = len(real)
    return (src - snk) / supply, max(real) / supply, src, snk, supply


def smart_tax_adjust(force: bool = False) -> str:
    """Один шаг подстройки налогов на ±1 п.п. Возвращает описание решения."""
    if not smart_tax_on():
        return "выключено"
    growth, top1, src, snk, supply = smart_tax_metrics()
    f = flow_sums(2)
    changes = []
    def bump(kind, d):
        floor = TAX_KINDS[kind][1]
        old = tax_pct(kind)
        new = max(floor, min(SMART_CAPS.get(kind, 20), old + d))
        if new != old:
            set_tax(kind, new)
            changes.append(f"{TAX_KINDS[kind][0].split()[0]}{old}→{new}%")
    if growth > SMART_GROWTH_HI:
        step = 2 if growth > SMART_GROWTH_HI * 2.5 else 1
        biggest = sorted(((f.get(sk, 0), kind) for sk, kind in SMART_SOURCE_TAX.items()), reverse=True)[:2]
        for amount, kind in biggest:
            if amount > 0:
                bump(kind, step)
        reason = f"деньги растут {growth * 100:.1f}%/сутки — повышаю налоги на главные источники"
    elif growth < SMART_GROWTH_LO:
        for kind in TAX_KINDS:
            if tax_pct(kind) > TAX_KINDS[kind][1]:
                bump(kind, -1)
        reason = f"деньги растут {growth * 100:.1f}%/сутки — снижаю налоги к обычным"
    elif top1 > SMART_TOP1_SHARE and getattr(smart_tax_metrics, "players", 0) >= 10:
        for kind in ("bank", "luxury"):
            bump(kind, 1)
        reason = f"один игрок держит {top1 * 100:.0f}% денег — повышаю налоги на вклады и роскошь"
    else:
        reason = f"всё в норме (рост {growth * 100:.1f}%/сутки, топ-1 {top1 * 100:.0f}%)"
    line = f"{time.strftime('%d.%m %H:%M', time.gmtime())} UTC · {reason}" + (": " + ", ".join(changes) if changes else "")
    log = [x for x in get_setting("smart_tax_log", "").split("\n") if x][-6:] + [line]
    set_setting("smart_tax_log", "\n".join(log[-7:]))
    return line


def smart_tax_text() -> str:
    if not smart_tax_on():
        return "🤖 <b>Умные налоги: выключены.</b> Включите кнопкой ниже — налоги сами подстроятся под экономику (без ИИ, по правилам)."
    growth, top1, src, snk, supply = smart_tax_metrics()
    log = [x for x in get_setting("smart_tax_log", "").split("\n") if x][-4:]
    return ("🤖 <b>Умные налоги: ВКЛЮЧЕНЫ.</b> Раз в час система смотрит на прирост денег и долю топ-1 и меняет налоги на ±1–2% "
            f"(не ниже обычных и не выше потолка).\n📈 Рост денег: {growth * 100:.1f}%/сутки (норма {SMART_GROWTH_LO * 100:.0f}–{SMART_GROWTH_HI * 100:.0f}%) · "
            f"доля топ-1: {top1 * 100:.0f}%\n" + ("\n".join("• " + x for x in log) if log else "Решений пока нет."))


async def smart_tax_loop() -> None:
    await asyncio.sleep(120)
    while True:
        try:
            if smart_tax_on():
                smart_tax_adjust()
        except Exception:
            logging.exception("smart_tax_loop")
        await asyncio.sleep(SMART_TAX_SEC)


# ───────────────────────── Бот-фармила (играет как игрок, ИИ только для редких реплик) ─────────────────────────

AI_UID = -777
AI_NAME = os.getenv("AI_BOT_NAME", "🤖 Фармила")
AI_TICK_SEC = _env_int("AI_TICK_SEC", 30)            # один «заход» бота
AI_MAX_SHIFTS = 12                                   # потолок смен за заход при скорости 10
AI_XP_BOOST = 6                                      # бот качается быстрее обычных игроков
AI_CHAT_GAP = _env_int("AI_CHAT_GAP_MIN", 45) * 60   # не чаще, чем раз в N минут
AI_CHAT_DAILY = 30
AI_CHATS = set()
_ai_chats_loaded = False
_ai_state = {"top_ts": 0, "top_worth": 0, "last_chat": 0, "was_top": False}
AI_CANNED = {
    "idle": ["Фарм — это образ жизни 💪", "Кто-нибудь знает, где руда пожирнее?", "Экономика скучает без меня 😎", "Ещё одна смена — и в бар!", "Пока вы спите, я копаю ⛏"],
    "top": ["Я теперь на первом месте! Догоняйте 😏", "Топ-1 занят. Спасибо за внимание 🏆", "Не обижайтесь, это просто фарм 🤖"],
    "rob": ["Это был не грабёж, это перераспределение 🥷", "Кто не спрятал деньги, тот не успел 😈", "Привет, жертва! Оружие нужно улучшать 🔫"],
    "fail": ["Эх, поймали… Штраф оплачен 🚔", "Не всё золото, что грабится 😅"],
}


def _load_chats() -> None:
    global _ai_chats_loaded
    if not _ai_chats_loaded:
        _ai_chats_loaded = True
        for x in get_setting("ai_chats", "").split(","):
            if x.lstrip("-").isdigit():
                AI_CHATS.add(int(x))


def note_chat(chat_id: int) -> None:
    _load_chats()
    if chat_id not in AI_CHATS:
        AI_CHATS.add(chat_id)
        set_setting("ai_chats", ",".join(str(x) for x in list(AI_CHATS)[-8:]))


def ai_enabled() -> bool:
    return get_setting("ai_bot_on", "1") == "1"


def ai_speed() -> int:
    try:
        return max(1, min(10, int(get_setting("ai_bot_speed", "5"))))
    except ValueError:
        return 5


def ai_top_worth() -> int:
    """Капитал сильнейшего живого игрока (кэш 5 минут — снимок экономики тяжёлый)."""
    now = time.time()
    if now - _ai_state["top_ts"] > 300:
        people, _ = econ_snapshot()
        real = [v["worth"] for uid_, v in people.items() if uid_ > 0]
        _ai_state["top_worth"] = max(real) if real else 0
        _ai_state["top_ts"] = now
    return _ai_state["top_worth"]


def ai_sell_ore() -> None:
    refresh_market()
    inv = db.execute("SELECT ore_id,amount FROM ore_inventory WHERE user_id=? AND amount>0", (AI_UID,)).fetchall()
    total = sum(r["amount"] * market_price(r["ore_id"]) for r in inv)
    if total <= 0:
        return
    ore_tax = take_tax("ore", total)
    db.execute("DELETE FROM ore_inventory WHERE user_id=?", (AI_UID,))
    db.execute("UPDATE users SET balance=balance+? WHERE id=?", (total - ore_tax, AI_UID))
    db.commit()
    econ_add("ore", total)


ai_say_waiting = {}   # uid админа -> (chat_id где он пишет, чат-цель, время): сообщения уходят от лица фармилы


async def ai_speak(bot, chat_id: int, text: str) -> bool:
    try:
        await bot.send_message(chat_id, f"<b>{html.escape(AI_NAME)}:</b> {html.escape(text[:1000])}")
        return True
    except Exception as e:
        logging.info("ai_speak: %r", e)
        return False


AI_ROB_PHRASES = [
    "фармлю слезки твоей мамы",
    "только заяву не пиши",
    "завтра 3 рубля должен",
    "хана тебе вова",
    "чо там твоя мама тебе дала",
    "попрыгай чушпан",
    "завтра столько же",
    "крути педали пока пизды не дали",
    "твои деньги пойдут нахуй",
    "эй Стейси гони бабки",
    "твои бабки максимум на лавке",
    "слыш бабки гони",
    "ебать ты нищий",
    "вали к своим мажорам",
]


def ai_try_rob():
    """Одно ограбление по тем же правилам, что у игроков. → событие или None."""
    now = int(time.time())
    u = get_user(AI_UID, AI_NAME)
    if u["last_rob"] + ROB_COOLDOWN > now or get_setting("ai_rob_on", "1") != "1":
        return None
    day = now - 3 * 86400
    rows = db.execute(
        "SELECT * FROM users WHERE id>0 AND balance>=? AND rob_shield<=? AND (last_work>=? OR last_bonus>=? OR last_rob>=?) "
        "ORDER BY balance DESC LIMIT 8", (ROB_MIN_TARGET, now, day, day, day)).fetchall()
    mine = weapon_of(u)
    rows = [r for r in rows if rob_chance(mine[0], weapon_of(r)[0]) > 0]
    if not rows:
        return None
    t = random.choice(rows)
    chance = rob_chance(mine[0], weapon_of(t)[0])
    db.execute("UPDATE users SET last_rob=? WHERE id=?", (now, AI_UID))
    db.commit()
    if random.uniform(0, 100) < chance:
        pct = random.randint(8, 15)
        loot = min(t["balance"] * pct // 100, 25_000 * (1 + mine[0]))
        loot = max(1, min(loot, balance_of(t["id"])))
        db.execute("UPDATE users SET balance=balance-? WHERE id=?", (loot, t["id"]))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (loot, AI_UID))
        db.execute("UPDATE users SET rob_shield=? WHERE id=?", (now + ROB_SHIELD, t["id"]))
        db.commit()
        incr_setting("ai_stat_rob_ok")
        incr_setting("ai_stat_loot", loot)
        return {"kind": "rob", "victim": t["id"], "name": t["name"], "loot": loot, "weapon": mine[1]}
    fine = min(balance_of(AI_UID) // 20, 10_000)
    if fine > 0:
        db.execute("UPDATE users SET balance=balance-? WHERE id=?", (fine, AI_UID))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (fine, t["id"]))
        db.commit()
    incr_setting("ai_stat_rob_fail")
    return {"kind": "fail", "victim": t["id"], "name": t["name"], "fine": fine}


def ai_play_tick() -> list:
    """Один заход бота: смены, 5 копаний пачкой, продажа руды, покупки, ограбление. Без обращений к ИИ."""
    events = []
    u = get_user(AI_UID, AI_NAME)
    mining_row(AI_UID)
    top = ai_top_worth()
    target = int(top * 1.05)
    bal = balance_of(AI_UID)
    chill = top > 0 and bal >= target
    lvl_before = level_of(u["xp"])
    if not chill:
        gap = max(0.0, min(1.0, (target - bal) / target)) if target > 0 else 1.0
        shifts = max(1, round(AI_MAX_SHIFTS * ai_speed() / 10 * (0.3 + 0.7 * gap)))
        lvl = level_of(u["xp"])
        idx = max(i for i, j in enumerate(JOBS) if j[2] <= lvl)
        for _ in range(shifts):
            db.execute("UPDATE users SET last_work=0 WHERE id=?", (AI_UID,))
            db.commit()
            ok, _ = do_work(get_user(AI_UID, AI_NAME), idx)
            if not ok:
                break
        db.execute("UPDATE users SET xp=xp+? WHERE id=?", ((AI_XP_BOOST - 1) * WORK_XP * shifts, AI_UID))
        # пачка из 5 копаний за один заход — реалистично и дёшево по ресурсам
        for _ in range(5):
            db.execute("UPDATE mining SET energy=?, energy_ts=0, last_mine=0 WHERE user_id=?", (MINE_ENERGY_MAX, AI_UID))
            db.commit()
            perform_dig(AI_UID)
        db.execute("UPDATE mining SET xp=xp+? WHERE user_id=?", ((AI_XP_BOOST - 1) * 100 * 5, AI_UID))
        db.commit()
        ai_sell_ore()
    # покупки: улучшения, когда денег с большим запасом
    for _ in range(3):
        bal = balance_of(AI_UID)
        pick = mining_row(AI_UID)["pickaxe"] + 1
        pick_cost = PICKAXE_COSTS.get(pick)
        if pick_cost and bal > pick_cost * 4:
            buy_pickaxe(AI_UID)
            continue
        wu = get_user(AI_UID, AI_NAME)
        if wu["weapon"] + 1 < len(WEAPONS) and bal > WEAPONS[wu["weapon"] + 1][2] * 4:
            buy_weapon(AI_UID, AI_NAME)
            continue
        break
    rob = ai_try_rob()
    if rob:
        events.append(rob)
    bal = balance_of(AI_UID)
    is_top = top > 0 and bal >= top
    if is_top and not _ai_state["was_top"]:
        events.append({"kind": "top"})
    _ai_state["was_top"] = is_top
    new_lvl = level_of(get_user(AI_UID, AI_NAME)["xp"])
    if new_lvl > lvl_before and new_lvl % 10 == 0:
        events.append({"kind": "level", "level": new_lvl})
    return events


AI_CHAT_SYS = ("Бот-фармила в игровом чате. Одна реплика по-русски до 12 слов, дерзко, без хэштегов. Ситуация: ")


async def ai_say(bot: Bot, kind: str, detail: str = "", prompt: str = "") -> None:
    """Пишет в один из известных чатов. Редко; ИИ — один маленький запрос, иначе готовая фраза."""
    _load_chats()
    if not AI_CHATS or get_setting("ai_chat_on", "1") != "1":
        return
    day = _ai_day()
    if int(get_setting(f"aiday_{day}_botchat", "0") or 0) >= ai_lim("chat"):
        return
    text = None
    if prompt:
        text = await deepseek_ask(AI_CHAT_SYS + prompt, "Реплика:", 30, None, 240, True, "bot")
    if not text:
        text = random.choice(AI_CANNED.get(kind, AI_CANNED["idle"]))
    chat = random.choice(list(AI_CHATS))
    try:
        await bot.send_message(chat, f"<b>{html.escape(AI_NAME)}:</b> {html.escape(text)}{detail}")
        incr_setting(f"aiday_{day}_botchat")
        _ai_state["last_chat"] = time.time()
    except Exception:
        AI_CHATS.discard(chat)
        set_setting("ai_chats", ",".join(str(x) for x in AI_CHATS))


async def ai_after_tick(bot: Bot, events: list) -> None:
    now = time.time()
    for ev in events:
        if ev["kind"] == "rob":
            phrase = random.choice(AI_ROB_PHRASES)   # одна и та же фраза уходит и в личку жертве, и в чат
            try:
                await bot.send_message(ev["victim"], f"🥷 {html.escape(AI_NAME)} ({ev['weapon']}) ограбил вас на <b>{fmt(ev['loot'])}</b> 💰.\n"
                                       f"<b>{html.escape(AI_NAME)}:</b> «{html.escape(phrase)}»\n\nУлучшите оружие: /weapons")
            except Exception:
                pass
            _load_chats()
            if AI_CHATS and get_setting("ai_chat_on", "1") == "1":
                chat = random.choice(list(AI_CHATS))
                try:
                    await bot.send_message(chat, f"🥷 <b>{html.escape(AI_NAME)}</b> ограбил {mention(ev['victim'], ev['name'])} на <b>{fmt(ev['loot'])}</b> 💰\n"
                                           f"«{html.escape(phrase)}»")
                    _ai_state["last_chat"] = time.time()
                except Exception:
                    AI_CHATS.discard(chat)
                    set_setting("ai_chats", ",".join(str(x) for x in AI_CHATS))
        elif ev["kind"] == "fail" and random.random() < 0.3 and now - _ai_state["last_chat"] > AI_CHAT_GAP / 2:
            await ai_say(bot, "fail", "", "тебя поймали при попытке ограбления")
        elif ev["kind"] == "top":
            await ai_say(bot, "top", "", "ты обогнал всех и занял первое место в топе по деньгам")
        elif ev["kind"] == "level":
            await ai_say(bot, "idle", "", f"ты достиг {ev['level']} уровня")
    if now - _ai_state["last_chat"] > AI_CHAT_GAP * random.uniform(1.0, 2.0):
        await ai_say(bot, "idle", "", "ты фармишь деньги и копаешь руду")


async def ai_player_loop(bot: Bot) -> None:
    await asyncio.sleep(25)
    while True:
        try:
            if ai_enabled():
                events = ai_play_tick()
                await ai_after_tick(bot, events)
        except Exception:
            logging.exception("ai_player_loop")
        await asyncio.sleep(AI_TICK_SEC)


@command("aitest", "ии_тест")
async def cmd_aitest(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    info = (f"🔑 Ключ: {'задан (' + str(len(DEEPSEEK_KEY)) + ' символов)' if DEEPSEEK_KEY else 'НЕ задан'}\n"
            f"🧠 Модель: {html.escape(ai_model())}\n🌐 Адрес: {html.escape(DEEPSEEK_URL)}\n"
            f"📊 Токенов сегодня: {ai_tokens_today()}/{ai_lim('tokens')}")
    await m.reply(info + "\n\n⏳ Отправляю настоящий запрос…")
    t0 = time.time()
    answer = await deepseek_ask("Отвечай одним предложением по-русски.", "Придумай короткую шутку про бармена.", 60)
    dt = time.time() - t0
    if answer:
        await m.reply(f"✅ <b>ИИ работает</b> ({dt:.1f} с)\nОтвет DeepSeek: {html.escape(answer)}")
    else:
        await m.reply(f"❌ <b>ИИ не ответил.</b> Причина:\n<code>{html.escape(_ai_last['err'])}</code>\n\nПока так, бармен отвечает заготовками.")


@command("ailimit", "ии_лимит", "ailimits")
async def cmd_ailimit(m: Message, args: list, u: sqlite3.Row):
    """/ailimit — показать лимиты; /ailimit tokens 30000 — изменить; /ailimit сброс — вернуть стандартные."""
    if u["id"] not in ADMIN_IDS:
        return
    if args and args[0].lower() in ("сброс", "reset"):
        for key, _, _ in AI_LIMITS.values():
            db.execute("DELETE FROM settings WHERE key=?", (key,))
        db.commit()
    elif len(args) >= 2 and args[0].lower() in AI_LIMITS and args[1].isdigit():
        set_setting(AI_LIMITS[args[0].lower()][0], str(min(int(args[1]), 100_000_000)))
    elif args:
        await m.reply("Пример: <code>/ailimit tokens 30000</code> · <code>/ailimit users 20</code> · <code>/ailimit сброс</code>")
        return
    L = ["⚙️ <b>Лимиты ИИ</b> (меняются сразу, хранятся в базе)", f"🧠 Модель: <code>{html.escape(ai_model())}</code>",
         f"📊 Токенов сегодня: {ai_tokens_today()}/{ai_lim('tokens')}", ""]
    for name, (_, _, desc) in AI_LIMITS.items():
        L.append(f"<code>/ailimit {name} {ai_lim(name)}</code> — {desc}")
    await m.reply("\n".join(L))


@command("ailog", "ии_журнал")
async def cmd_ailog(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    try:
        ai_log_add  # noqa
        db.execute("CREATE TABLE IF NOT EXISTS ai_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, tag TEXT NOT NULL, model TEXT NOT NULL, "
                   "prompt INTEGER NOT NULL, completion INTEGER NOT NULL, reasoning INTEGER NOT NULL, total INTEGER NOT NULL, ms INTEGER NOT NULL)")
    except Exception:
        pass
    rows = db.execute("SELECT * FROM ai_log ORDER BY id DESC LIMIT 15").fetchall()
    if not rows:
        await m.reply("📒 Журнал пуст: запросов к ИИ ещё не было.")
        return
    day = db.execute("SELECT tag, COUNT(*) n, SUM(total) t, SUM(reasoning) r FROM ai_log WHERE ts>? GROUP BY tag", (int(time.time()) - 86400,)).fetchall()
    L = ["📒 <b>Журнал ИИ</b>", "<i>вопрос + рассуждения (скрытые) + ответ = всего</i>", ""]
    for r in rows:
        flag = " ⚠️" if r["total"] > 1500 else ""
        L.append(f"{fmt_date(r['ts'])[13:21]} {r['tag']} · {r['prompt']}+{r['reasoning']}+{max(0, r['completion'] - r['reasoning'])} = <b>{r['total']}</b> · {r['ms']} мс{flag}")
    L += ["", "<b>За 24 часа:</b>"] + [f"{r['tag']}: {r['n']} запр., {r['t']} токенов (из них рассуждения {r['r']})" for r in day]
    avg = rows[0]
    L.append(f"\nМодель: <code>{html.escape(rows[0]['model'])}</code>. Если «рассуждения» большие — смените модель: /aimodels")
    await m.reply("\n".join(L))


@command("aimodels", "ии_модели", "aimodel")
async def cmd_aimodels(m: Message, args: list, u: sqlite3.Row):
    """/aimodels — список моделей провайдера; /aimodels <id> — выбрать; /aimodels авто — подобрать само."""
    if u["id"] not in ADMIN_IDS:
        return
    if args and args[0].lower() not in ("авто", "auto"):
        set_setting("ai_model", args[0])
        await m.reply(f"✅ Модель: <code>{html.escape(args[0])}</code>. Проверьте: /aitest")
        return
    try:
        ids = await ai_list_models()
    except Exception as e:
        ids = []
        logging.warning("ai_list_models: %r", e)
    if not ids:
        await m.reply("Не удалось получить список моделей (проверьте ключ и адрес: /aitest).")
        return
    if args:
        pick = ai_choose_model(ids)
        set_setting("ai_model", pick)
        await m.reply(f"✅ Выбрана модель: <code>{html.escape(pick)}</code>")
        return
    await m.reply(f"🧠 Сейчас: <code>{html.escape(ai_model())}</code>\n\nДоступно ({len(ids)}):\n" +
                  "\n".join(f"<code>{html.escape(i)}</code>" for i in ids[:60]) +
                  "\n\nВыбрать: <code>/aimodels название</code> · автоподбор: <code>/aimodels авто</code>")


def ai_money_change(delta: int) -> str:
    """Админ меняет деньги фармилы. Всё идёт в учёт экономики."""
    get_user(AI_UID, AI_NAME)
    if delta > 0:
        delta = min(delta, MAX_MONEY)
        change_balance(AI_UID, delta)
        econ_add("admin_give", delta)
        return f"✅ Фармиле выдано {fmt(delta)} 💰"
    take = min(-delta, balance_of(AI_UID))
    if take <= 0:
        return "У фармилы нечего забирать."
    charge(AI_UID, take, "admin_take")
    return f"✅ У фармилы изъято {fmt(take)} 💰"


def aibot_text(notice: str = "") -> str:
    bot_u = get_user(AI_UID, AI_NAME)
    top = ai_top_worth()
    bal = balance_of(AI_UID)
    mining = mining_row(AI_UID)
    _load_chats()
    wp = weapon_of(bot_u)
    L = [f"🤖 <b>{html.escape(AI_NAME)}</b> · {'🟢 включён' if ai_enabled() else '🔴 выключен'}"]
    if notice:
        L += ["", notice]
    L += [
        "",
        f"💰 Баланс: <b>{fmt(bal)}</b> · топ-1 игроков: {fmt(top)} ({'бот впереди' if bal >= top else 'догоняет'})",
        f"⭐ Ур. {level_of(bot_u['xp'])} · ⛏ шахтёр {mine_level(mining['xp'])} · кирка {mining['pickaxe']} · {wp[1]}",
        f"⚙️ Скорость {ai_speed()}/10 · ограбления {'вкл' if get_setting('ai_rob_on', '1') == '1' else 'выкл'} · чат {'вкл' if get_setting('ai_chat_on', '1') == '1' else 'выкл'}",
        f"🥷 Ограблений: {get_setting('ai_stat_rob_ok', '0')} удачных / {get_setting('ai_stat_rob_fail', '0')} провалов · награблено {fmt_short(int(get_setting('ai_stat_loot', '0') or 0))}",
        f"💬 Известных чатов: {len(AI_CHATS)} · реплик сегодня: {get_setting(f'aiday_{_ai_day()}_botchat', '0')}/{ai_lim('chat')}",
        f"🧠 ИИ: {'ключ есть' if DEEPSEEK_KEY else 'ключа нет (готовые фразы)'} · токенов сегодня {ai_tokens_today()}/{ai_lim('tokens')} · последний запрос: {'✅ ок' if _ai_last['ok'] else '❌ ' + html.escape(_ai_last['err'])[:90]} (проверка: /aitest)",
        "",
        "🏆 В топе, Зале славы и рекордах фармилы нет — он играет «вне зачёта».",
        "Бот сам останавливает фарм, когда обгоняет топ-1 на 5%, и продолжает, если его снова обгонят.",
        "<i>Командами: /aibot give 5кк · take 5кк · set 5кк · speed 1-10</i>",
    ]
    return "\n".join(L)


def aibot_kbd(uid: int):
    on = ai_enabled()
    rob = get_setting("ai_rob_on", "1") == "1"
    chat = get_setting("ai_chat_on", "1") == "1"
    return kbd([
        [("🔴 Выключить фармилу" if on else "🟢 Включить фармилу", f"ab:{uid}:toggle:0")],
        [("⏪ −1", f"ab:{uid}:speed:-1"), (f"⚙️ Скорость {ai_speed()}/10", f"ab:{uid}:noop:0"), ("+1 ⏩", f"ab:{uid}:speed:1")],
        [(f"🥷 Ограбления: {'вкл' if rob else 'выкл'}", f"ab:{uid}:rob:0"), (f"💬 Чат: {'вкл' if chat else 'выкл'}", f"ab:{uid}:chat:0")],
        [("💰 +1 млн", f"ab:{uid}:give:1000000"), ("+100 млн", f"ab:{uid}:give:100000000"), ("+1 млрд", f"ab:{uid}:give:1000000000")],
        [("💸 −1 млн", f"ab:{uid}:give:-1000000"), ("−100 млн", f"ab:{uid}:give:-100000000"), ("−50%", f"ab:{uid}:half:0")],
        [("🎯 Сравнять с топ-1", f"ab:{uid}:match:0"), ("🗑 Обнулить деньги", f"ab:{uid}:zero:0")],
        [("✍️ Написать от лица фармилы", f"ab:{uid}:say:0")],
        [("🔄 Обновить", f"ab:{uid}:menu:0"), ("🧹 Полный сброс", f"ab:{uid}:reset:0")],
    ] + nav_rows(uid))


def ai_top_balance() -> int:
    return db.execute("SELECT COALESCE(MAX(balance),0) m FROM users WHERE id>0").fetchone()["m"]


def ai_full_reset() -> None:
    db.execute("UPDATE users SET xp=0, weapon=0, rod=1, bait=1, last_work=0, last_rob=0, rob_shield=0 WHERE id=?", (AI_UID,))
    for table in ("mining", "ore_inventory", "fish_catches", "fish_baits", "fish_dex"):
        try:
            db.execute(f"DELETE FROM {table} WHERE user_id=?", (AI_UID,))
        except sqlite3.Error:
            pass
    db.commit()
    ai_money_change(START_BALANCE - balance_of(AI_UID))


@command("say", "aisay", "скажи")
async def cmd_say(m: Message, args: list, u: sqlite3.Row):
    """Админ: /say текст — написать в чат от лица фармилы (чат выбирается в меню /aibot)."""
    if u["id"] not in ADMIN_IDS or not args:
        return
    _load_chats()
    chat = get_setting("ai_say_chat", "")
    chat_id = int(chat) if chat.lstrip("-").isdigit() and int(chat) in AI_CHATS else (next(iter(AI_CHATS)) if len(AI_CHATS) == 1 else None)
    if m.chat.type in ("group", "supergroup"):
        chat_id = m.chat.id   # из группы — пишем прямо в неё
    if chat_id is None:
        await m.reply("Выберите чат: /aibot → «✍️ Написать от лица фармилы».")
        return
    ok = await ai_speak(m.bot, chat_id, " ".join(args))
    if not ok:
        await m.reply("❌ Не удалось отправить.")


@command("aibot", "ai", "фармила")
async def cmd_aibot(m: Message, args: list, u: sqlite3.Row):
    if u["id"] not in ADMIN_IDS:
        return
    note = ""
    if args:
        a = args[0].lower()
        v = args[1].lower() if len(args) > 1 else ""
        if a in ("on", "вкл"):
            set_setting("ai_bot_on", "1")
        elif a in ("off", "выкл"):
            set_setting("ai_bot_on", "0")
        elif a in ("speed", "скорость") and v.isdigit():
            set_setting("ai_bot_speed", str(max(1, min(10, int(v)))))
        elif a in ("rob", "грабить") and v in ("on", "off", "вкл", "выкл"):
            set_setting("ai_rob_on", "1" if v in ("on", "вкл") else "0")
        elif a in ("chat", "чат") and v in ("on", "off", "вкл", "выкл"):
            set_setting("ai_chat_on", "1" if v in ("on", "вкл") else "0")
        elif a in ("give", "выдать", "take", "забрать", "set", "баланс") and v:
            amount = parse_amount(v, balance_of(AI_UID))
            if amount is None:
                note = "Сумма — число, например 5кк."
            elif a in ("give", "выдать"):
                note = ai_money_change(amount)
            elif a in ("take", "забрать"):
                note = ai_money_change(-amount)
            else:
                note = ai_money_change(amount - balance_of(AI_UID))
    await m.reply(aibot_text(note), reply_markup=aibot_kbd(u["id"]))


async def cb_aibot(c: CallbackQuery, p: list):
    uid, action = int(p[0]), p[1]
    arg = int(p[2]) if len(p) > 2 and p[2].lstrip("-").isdigit() else 0
    if not await owner_check(c, uid):
        return
    if uid not in ADMIN_IDS:
        await safe_answer(c, "Только для админов", True)
        return
    note = ""
    if action == "toggle":
        set_setting("ai_bot_on", "0" if ai_enabled() else "1")
    elif action == "speed":
        set_setting("ai_bot_speed", str(max(1, min(10, ai_speed() + arg))))
    elif action == "rob":
        set_setting("ai_rob_on", "0" if get_setting("ai_rob_on", "1") == "1" else "1")
    elif action == "chat":
        set_setting("ai_chat_on", "0" if get_setting("ai_chat_on", "1") == "1" else "1")
    elif action == "give":
        note = ai_money_change(arg)
    elif action == "half":
        note = ai_money_change(-(balance_of(AI_UID) // 2))
    elif action == "zero":
        note = ai_money_change(-balance_of(AI_UID))
    elif action == "match":
        top = ai_top_balance()
        note = ai_money_change(top + 1 - balance_of(AI_UID)) + f" (теперь он на 1 💰 выше топ-1: {fmt(top)})"
    elif action == "reset":
        await safe_edit(c.message, "🧹 <b>Полный сброс фармилы</b>\nУровень, шахта, оружие, рыба и инвентарь обнулятся, деньги станут стартовыми. Это нельзя отменить.",
                        kbd([[("⚠️ Да, сбросить", f"ab:{uid}:reset2:0"), ("↩️ Отмена", f"ab:{uid}:menu:0")]]))
        await safe_answer(c)
        return
    elif action == "reset2":
        ai_full_reset()
        note = "🧹 Фармила сброшен и начинает с нуля."
    elif action in ("say", "sayto"):
        _load_chats()
        if action == "sayto":
            set_setting("ai_say_chat", str(arg))
            chosen = arg
        else:
            chats = sorted(AI_CHATS)
            if not chats:
                await safe_answer(c, "Бот ещё не видел ни одного группового чата. Напишите что-нибудь в группе, где он состоит.", True)
                return
            chosen = chats[0] if len(chats) == 1 else None
            if chosen is None:
                rows = []
                for cid in chats:
                    try:
                        title = (await c.bot.get_chat(cid)).title or str(cid)
                    except Exception:
                        title = str(cid)
                    rows.append([(f"💬 {title[:30]}", f"ab:{uid}:sayto:{cid}")])
                await safe_edit(c.message, "✍️ В какой чат писать от лица фармилы?", kbd(rows + [[("↩️ Назад", f"ab:{uid}:menu:0")]]))
                await safe_answer(c)
                return
        ai_say_waiting[uid] = (c.message.chat.id, chosen, time.time())
        await safe_edit(c.message, "✍️ <b>Режим «пишу за фармилу»</b>\nВсё, что вы напишете сюда обычным сообщением, уйдёт в чат от его имени "
                        "(10 минут без сообщений — режим выключится). Выход: /cancel или любая команда.",
                        kbd([[("↩️ Назад", f"ab:{uid}:menu:0")]]))
        await safe_answer(c)
        return
    elif action == "noop":
        await safe_answer(c)
        return
    await safe_edit(c.message, aibot_text(note), aibot_kbd(uid))
    await safe_answer(c)


CALLBACKS = {
    "qg": cb_quick,
    "daily": cb_daily,
    "arc": cb_arcade,
    "nav": cb_nav,
    "cl": cb_clan,
    "help": cb_help,
    "ec": cb_econ,
    "tx": cb_tax,
    "bar": cb_bar,
    "work": cb_work,
    "g": cb_games,
    "sl": cb_slots,
    "rb": cb_roul_bet,
    "dc": cb_dice,
    "fs": cb_fish,
    "rl": cb_roul,
    "allin": cb_allin,
    "duel": cb_duel,
    "biz": cb_biz,
    "bank": cb_bank,
    "promo": cb_promo,
    "mine": cb_mine,
    "factory": cb_factory,
    "crypto": cb_crypto,
    "case": cb_cases,
    "class": cb_class,
    "wp": cb_weapons,
    "sh": cb_shop,
    "aw": cb_bizwipe,
    "ab": cb_aibot,
    "lt": cb_lottery,
    "lux": cb_luxury,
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
        await safe_answer(c, "Не удалось выполнить действие. Откройте /menu и проверьте результат.", True)


# ───────────────────────── Резервная копия базы ─────────────────────────
# На бесплатном Render диск стирается при каждом перезапуске (деплой, сон, обслуживание).
# Поэтому бот хранит копию базы у себя в Telegram: файл в закреплённом сообщении чата BACKUP_CHAT_ID.
# При старте с пустой базой копия скачивается и восстанавливается; при остановке и по мере изменений — обновляется.

BACKUP_FILENAME = "bot-backup.sqlite"
_backup_state = {"msg_id": None, "changes": -1}


def _backup_chat():
    s = BACKUP_CHAT_ID.strip()
    if not s:
        return None
    return int(s) if s.lstrip("-").isdigit() else s


def _users_count() -> int:
    return db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def _make_snapshot():
    """Согласованный снимок базы (SQLite backup API) в виде байтов. None — сохранять нечего."""
    if _users_count() == 0:
        return None
    fd, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    try:
        dst = sqlite3.connect(path)
        try:
            db.backup(dst)
        finally:
            dst.close()
        with open(path, "rb") as f:
            return f.read()
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _valid_snapshot(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                return False
        con = sqlite3.connect(path)
        try:
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return False
            return con.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='users'").fetchone()[0] == 1
        finally:
            con.close()
    except sqlite3.Error:
        return False


async def restore_backup(bot: Bot) -> None:
    """Если база пустая — поднимает её из копии. Если копию не удалось получить — не стартуем (чтобы не затереть её)."""
    chat = _backup_chat()
    if chat is None:
        return
    for attempt in range(1, 6):
        try:
            pinned = (await bot.get_chat(chat)).pinned_message
            has_copy = pinned is not None and pinned.document is not None
            if has_copy:
                _backup_state["msg_id"] = pinned.message_id
            if _users_count() > 0:
                return  # база уже живая (например, подключён постоянный диск) — копию не трогаем
            if not has_copy:
                logging.info("Резервная копия не найдена — начинаем с чистой базы")
                return
            fd, path = tempfile.mkstemp(suffix=".sqlite")
            os.close(fd)
            try:
                await bot.download(pinned.document.file_id, destination=path)
                if not _valid_snapshot(path):
                    raise RuntimeError("файл копии повреждён")
                src = sqlite3.connect(path)
                try:
                    src.backup(db)
                finally:
                    src.close()
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
            init_db()
            _backup_state["changes"] = db.total_changes
            logging.info("База восстановлена из резервной копии: игроков — %s", _users_count())
            return
        except Exception:
            logging.exception("Не удалось получить резервную копию (попытка %s/5)", attempt)
            await asyncio.sleep(3 * attempt)
    raise SystemExit(
        "Не удалось восстановить базу из резервной копии. Запуск остановлен, чтобы не затереть сохранённые данные. "
        "Проверьте BACKUP_CHAT_ID и что вы нажимали /start у бота."
    )


async def backup_now(bot: Bot, force: bool = False) -> bool:
    """Отправляет копию базы в чат. Без force — только если с прошлой копии были изменения."""
    chat = _backup_chat()
    if chat is None:
        return False
    if not force and db.total_changes == _backup_state["changes"]:
        return False
    data = _make_snapshot()
    if data is None:
        return False
    changes = db.total_changes
    caption = time.strftime("💾 Резервная копия базы · %Y-%m-%d %H:%M:%S UTC", time.gmtime())
    msg_id = _backup_state["msg_id"]
    if msg_id:
        try:
            media = InputMediaDocument(media=BufferedInputFile(data, filename=BACKUP_FILENAME), caption=caption)
            await bot.edit_message_media(media=media, chat_id=chat, message_id=msg_id)
            _backup_state["changes"] = changes
            return True
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                _backup_state["changes"] = changes
                return True
            logging.warning("Не удалось обновить сообщение с копией (%s) — отправляю новое", e)
    sent = await bot.send_document(
        chat, BufferedInputFile(data, filename=BACKUP_FILENAME), caption=caption, disable_notification=True
    )
    try:
        await bot.pin_chat_message(chat, sent.message_id, disable_notification=True)
    except Exception:
        logging.exception("Не удалось закрепить сообщение с копией — без этого восстановление не найдёт файл")
    _backup_state["msg_id"] = sent.message_id
    _backup_state["changes"] = changes
    return True


async def potion_notify_loop(bot: Bot) -> None:
    """Отправляет одно личное уведомление по каждому завершившемуся зелью."""
    while True:
        await asyncio.sleep(30)
        now = int(time.time())
        checks = [
            ("xp4_potion_until", "xp4_potion_notified_until", "🔥 Зелье x4 опыта закончилось. Бонус к опыту больше не действует."),
            ("xp_potion_until", "xp_potion_notified_until", "⭐ Зелье x2 опыта закончилось. Бонус к опыту больше не действует."),
            ("money_potion_until", "money_potion_notified_until", "💰 Зелье x2 денег закончилось. Бонус к заработку больше не действует."),
        ]
        for expiry_col, notified_col, message in checks:
            rows = db.execute(
                f"SELECT id, {expiry_col} AS until_ts FROM users "
                f"WHERE {expiry_col}>0 AND {expiry_col}<=? AND {notified_col}<{expiry_col} LIMIT 100",
                (now,),
            ).fetchall()
            for row in rows:
                # Помечаем до отправки, чтобы после сетевой ошибки не спамить при каждом цикле.
                db.execute(f"UPDATE users SET {notified_col}=? WHERE id=?", (row["until_ts"], row["id"]))
                db.commit()
                try:
                    await bot.send_message(row["id"], message)
                except Exception as exc:
                    logging.info("Не удалось отправить уведомление о зелье игроку %s: %s", row["id"], exc)


async def backup_loop(bot: Bot) -> None:
    while True:
        await asyncio.sleep(max(30, BACKUP_INTERVAL))
        try:
            await backup_now(bot)
        except Exception:
            logging.exception("Ошибка резервного копирования")


async def final_backup(bot: Bot) -> None:
    try:
        await asyncio.wait_for(backup_now(bot), timeout=20)
    except Exception:
        logging.exception("Не удалось сохранить итоговую копию при остановке")


# ───────────────────────── Запуск ─────────────────────────


async def keepalive_loop(external_url: str) -> None:
    """Раз в KEEPALIVE_SEC стучится на собственный публичный адрес — Render считает это входящим трафиком и не усыпляет сервис."""
    if KEEPALIVE_SEC <= 0:
        return
    health_url = external_url.rstrip("/") + "/health"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
        while True:
            await asyncio.sleep(KEEPALIVE_SEC)
            try:
                async with session.get(health_url) as resp:
                    logging.debug("keepalive: %s", resp.status)
            except Exception as e:
                logging.warning("keepalive не прошёл: %s", e)


async def start_webhook(bot: Bot, external_url: str) -> None:
    """Запускает HTTP-сервер Render и принимает обновления Telegram через webhook."""
    port = _env_int("PORT", 10000)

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

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError, ValueError):
            pass

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    background = [asyncio.create_task(keepalive_loop(external_url)), asyncio.create_task(backup_loop(bot)),
                  asyncio.create_task(potion_notify_loop(bot)),
                  asyncio.create_task(clan_war_loop(bot)), asyncio.create_task(lottery_loop(bot)),
                  asyncio.create_task(ai_player_loop(bot)), asyncio.create_task(smart_tax_loop())]
    try:
        await bot.set_webhook(
            url=webhook_url,
            secret_token=webhook_secret,
            drop_pending_updates=False,
            allowed_updates=dp.resolve_used_update_types(),
        )
        logging.info("Webhook установлен: %s", external_url.rstrip("/"))
        logging.info("HTTP-сервер запущен на порту %s", port)
        await stop.wait()  # Web Service должен работать, пока Render не пришлёт SIGTERM
        logging.info("Получен сигнал остановки")
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await final_backup(bot)  # webhook НЕ удаляем: новый экземпляр при деплое уже мог поставить свой
        await runner.cleanup()


async def start_polling_mode(bot: Bot) -> None:
    """Локальный запуск без публичного адреса."""
    await bot.delete_webhook(drop_pending_updates=False)
    background = [asyncio.create_task(backup_loop(bot)), asyncio.create_task(potion_notify_loop(bot)),
                  asyncio.create_task(clan_war_loop(bot)), asyncio.create_task(lottery_loop(bot)),
                  asyncio.create_task(ai_player_loop(bot)), asyncio.create_task(smart_tax_loop())]
    try:
        await dp.start_polling(bot, close_bot_session=False)
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        await final_backup(bot)


async def main() -> None:
    global BOT_USERNAME
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not TOKEN:
        raise SystemExit("Укажите токен: переменная окружения BOT_TOKEN (получить у @BotFather)")
    if _backup_chat() is None:
        logging.warning(
            "BACKUP_CHAT_ID/ADMIN_IDS не заданы — резервные копии выключены. "
            "На бесплатном Render база будет стираться при каждом перезапуске!"
        )
    else:
        logging.info("Резервные копии базы включены (чат %s)", BACKUP_CHAT_ID)
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    try:
        BOT_USERNAME = (await bot.get_me()).username or ""
        await restore_backup(bot)
        # Резервная копия могла быть создана старой версией: повторяем миграции ПОСЛЕ восстановления.
        init_db()
        await bot.set_my_commands(
            [
                BotCommand(command="balance", description="Профиль и главное меню"),
                BotCommand(command="daily", description="Задания дня и бесплатный кейс"),
                BotCommand(command="arcade", description="Аркада без ставок"),
                BotCommand(command="fish", description="Рыбалка и коллекция"),
                BotCommand(command="factory", description="Заказы фабрики"),
                BotCommand(command="bonus", description="Ежедневный бонус"),
                BotCommand(command="work", description="Работа с заданиями"),
                BotCommand(command="mine", description="Шахта и рынок руды"),
                BotCommand(command="crypto", description="Майнинг-ферма (BTC)"),
                BotCommand(command="cases", description="Кейсы: деньги или рейтинг"),
                BotCommand(command="weapons", description="Оружие и ограбления"),
                BotCommand(command="shop", description="Магазин"),
                BotCommand(command="rob", description="Ограбить (ответом на сообщение)"),
                BotCommand(command="coin", description="Орёл или решка"),
                BotCommand(command="rps", description="Камень, ножницы, бумага"),
                BotCommand(command="games", description="Меню игр"),
                BotCommand(command="business", description="Бизнесы"),
                BotCommand(command="bar", description="Бар: напитки и бармен"),
                BotCommand(command="clan", description="Кланы и казна"),
                BotCommand(command="war", description="Клубные войны на 24 часа"),
                BotCommand(command="money_stats", description="Статистика денег (админ)"),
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
        external_url = (os.getenv("WEBHOOK_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).strip()
        if external_url:
            await start_webhook(bot, external_url)
        else:
            logging.info("Публичный адрес не задан (WEBHOOK_URL / RENDER_EXTERNAL_URL) — запускаю polling")
            await start_polling_mode(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
