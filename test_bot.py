"""Offline regression tests. No Telegram requests or live player data."""
import asyncio
import os
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

with patch.dict(os.environ, DB_PATH=":memory:"):
    import bot as b


def callback(uid=123):
    return SimpleNamespace(from_user=SimpleNamespace(id=uid, full_name="Игрок"),
                           message=AsyncMock(), answer=AsyncMock())


class GameTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        self.addCleanup(db.close)
        self.enterContext(patch.object(b, "db", db))
        self.day = self.enterContext(patch.object(b, "game_day", return_value="2026-12-31"))
        b.init_db()
        self.u = b.get_user(123, "Игрок")

    def test_quick_results(self):
        for mode, outcomes in (("coin", [[1, -1], [-1, 1]]),
                               ("rps", [[0, 1, -1], [-1, 0, 1], [1, -1, 0]])):
            for pick, row in enumerate(outcomes):
                for roll, result in enumerate(row):
                    before = b.balance_of(123)
                    token = b.quick_start(123, mode, 100)
                    with patch.object(b.secrets, "randbelow", return_value=roll):
                        self.assertEqual(b.quick_play(123, mode, token, pick)[0], 100)
                        self.assertIsNone(b.quick_play(123, mode, token, pick)[0])
                    self.assertEqual(b.balance_of(123), before + 100 * result)
        self.assertEqual(b.get_user(123, "Игрок")["games"], 13)
        b.init_db()
        stats = b.db.execute("SELECT wins,losses,draws FROM quick_games WHERE mode='rps'").fetchone()
        self.assertEqual(tuple(stats), (3, 3, 3))

    def test_quick_buttons(self):
        _, keys = b.quick_view(123, "coin", 100)
        data = keys.inline_keyboard[0][0].callback_data.split(":")
        before = b.balance_of(123)
        with patch.object(b.secrets, "randbelow", return_value=1):
            for uid in (999, 123, 123):
                asyncio.run(b.CALLBACKS[data[0]](callback(uid), data[1:]))
                self.assertEqual(b.balance_of(123), before if uid == 999 else before - 100)
        token = b.quick_start(123, "coin", 100)
        b.change_balance(123, -b.balance_of(123))
        self.assertEqual(b.quick_play(123, "coin", token, 0)[0], 0)
        self.assertEqual(b.balance_of(123), 0)

    def test_quick_commands(self):
        m = AsyncMock()
        m.from_user = SimpleNamespace(id=123, full_name="Игрок", is_bot=False)
        m.chat = SimpleNamespace(type="private", id=123)
        with patch.object(b.secrets, "randbelow", return_value=0):
            for m.text, expected in [("/coin 1к орел", 2000), ("/rps бумага 500", 2500),
                                     ("/coin решка", 2500), ("/coin 0к орёл", 2500),
                                     ("/coin 5к орёл", 2500)]:
                asyncio.run(b.on_text(m))
                self.assertEqual(b.balance_of(123), expected)
        self.assertEqual(b.get_user(123, "Игрок")["games"], 3)
        self.assertEqual(b.match_phrase("орёл или решка 1к"), ("coin", ["1к"]))

    def test_amounts(self):
        for text, value in [("0к", 0), ("0кк", 0), ("0,5К", 500), ("1.001k", 1001),
                            ("2кK", 2000000), ("1ккк", 10**9), ("1кккк", 10**12),
                            ("1kkkkkk", 10**18), ("всё", 123), ("9007199254740993", 9007199254740993)]:
            self.assertEqual(b.parse_amount(text, 123), value)
        for text in ("-1к", "1e10", "0.001", "9"*100, "10кккккк", "nan", "inf", "к"):
            self.assertIsNone(b.parse_amount(text, 100))
        self.assertFalse(b.charge(123, 0))
        self.assertFalse(b.charge(123, -1))
        self.assertFalse(b.bank_open(123, 0)[0])

    def test_menus(self):
        for self.day.return_value in ("2026-12-31", "2027-02-01"):
            for keyboard in (b.main_keyboard(), b.earn_keyboard(), b.store_keyboard()):
                for row in keyboard.keyboard:
                    for button in row:
                        self.assertIn(b.menu_button_cmd(button.text), b.COMMANDS, button.text)
            for view in b.VIEWS.values():
                text, keyboard = view(self.u)
                self.assertLessEqual(len(text), 4096)
                for row in keyboard.inline_keyboard:
                    for button in row:
                        if button.callback_data:
                            data = button.callback_data
                            self.assertLessEqual(len(data.encode()), 64)
                            self.assertIn(data.split(":")[0], b.CALLBACKS, data)
                            if data.startswith("nav:"):
                                self.assertIn(data.split(":")[2], set(b.VIEWS) | {"bonus"})
            for key, _ in b.HELP_SECTIONS:
                self.assertLessEqual(len(b.help_text(key)), 4096)

    def test_daily(self):
        day = b.game_day()
        self.assertFalse(b.open_case(123, "winter", gift_day=day)[0])
        self.assertTrue(b.do_work(self.u, 0)[0])
        self.assertTrue(b.fish_cast(123)[0])
        self.assertFalse(b.fish_cast(123)[0])
        with patch.object(b, "MINE_INTERVAL", 0):
            for _ in range(3):
                self.assertTrue(b.perform_dig(123)[0])
        self.assertEqual(b.task_progress(123, day), {"mine": 3, "fish": 1, "work": 1})
        before = b.balance_of(123)
        self.assertTrue(b.open_case(123, "winter", gift_day=day)[0])
        self.assertGreaterEqual(b.balance_of(123), before)
        b.init_db()
        self.assertFalse(b.open_case(123, "winter", gift_day=day)[0])
        self.day.return_value = "2027-01-01"
        self.assertFalse(b.open_case(123, "winter", gift_day=day)[0])
        self.assertEqual(b.task_progress(123, b.game_day()), {})

    def test_case_rollback(self):
        b.change_balance(123, 20000)
        before = b.balance_of(123)
        with patch.object(b.random, "choices", side_effect=ValueError):
            with self.assertRaises(ValueError):
                b.open_case(123, "winter")
        self.assertEqual(b.balance_of(123), before)
        with patch.object(b.random, "choices", return_value=[("rating", 2, 2, 30)]):
            self.assertTrue(b.open_case(123, "winter")[0])
        self.assertEqual(b.balance_of(123), before - 15000)
        self.assertTrue(b.sell_rating(123)[0])
        self.assertFalse(b.sell_rating(123)[0])

    def test_season(self):
        for date, expected in [("11-30", False), ("12-01", True), ("01-15", True), ("01-16", False)]:
            self.assertEqual(b.winter("2027-" + date), expected)
        b.change_balance(123, 100000)
        self.day.return_value = "2027-05-01"
        before = b.balance_of(123)
        asyncio.run(b.cb_biz(callback(), ["123", "buy", "tree"]))
        self.assertFalse(b.open_case(123, "winter")[0])
        self.assertEqual(b.balance_of(123), before)
        self.day.return_value = "2027-12-01"
        asyncio.run(b.cb_biz(callback(), ["123", "buy", "tree"]))
        self.day.return_value = "2028-04-04"
        self.assertGreater(b.hourly(b.get_biz(123, "tree")), 0)
        b.set_tax("biz", 100)
        self.assertIn("нет дохода", b.biz_shop_view(self.u)[0])

    def test_arcade(self):
        for mode in ("count", "math"):
            b.arcade_round(123, mode)
            row = b.db.execute("SELECT * FROM arcade").fetchone()
            args = ["123", "pick", row["token"], str(row["answer"])]
            for uid in (999, 123, 123):
                asyncio.run(b.cb_arcade(callback(uid), args))
        self.assertEqual(b.get_user(123, "Игрок")["games"], 2)
        self.assertEqual(b.db.execute("SELECT best FROM arcade").fetchone()[0], 2)

    def test_factory(self):
        for oid in b.ORE_BY_ID:
            self.assertGreater(b.market_price(oid), 0)
            b.db.execute("INSERT INTO ore_inventory VALUES(?,?,?)", (123, oid, 20))
        b.db.commit()
        before = b.balance_of(123)
        asyncio.run(b.cb_factory(callback(), ["123", "order", "0", "expired"]))
        self.assertEqual(b.balance_of(123), before)
        recipe = b.factory_daily_orders()[0][1]
        asyncio.run(b.cb_factory(callback(), ["123", "order", "0", recipe[0]]))
        self.assertEqual(b.balance_of(123), before + b.factory_order_value(recipe))

    def test_roulette_and_dice(self):
        with patch.object(b.random, "randint", return_value=2):
            b.roulette_play(123, 100, "number", 3)
            self.assertEqual(b.balance_of(123), b.START_BALANCE - 100)
            b.roulette_play(123, 100, "number", 2)
            self.assertEqual(b.balance_of(123), b.START_BALANCE + 3400)
            self.assertTrue(b.dice_play(123, 10, "even"))

    def test_duplicate_bonus(self):
        self.assertTrue(b.claim_bonus(self.u)[0])
        self.assertFalse(b.claim_bonus(self.u)[0])


if __name__ == "__main__":
    unittest.main()
