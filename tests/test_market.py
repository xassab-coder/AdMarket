import asyncio
import json
import os
import sqlite3

from app import (
    analytics,
    channels,
    config,
    control,
    creative,
    finance,
    market,
    notifications,
    orders,
)
from app import database as db
from app.config import Error

from .support import ADMIN, BUYER, CID, OTHER, PRICE, SELLER, Case, message, user, video


class Market(Case):
    async def test_registration_and_money(self):
        db.register(user(BUYER))
        self.assertEqual(self.wallet(), (100000000, 0, 0))
        self.assertEqual(channels.parse_price("100,05"), 10005)
        for t in ("100.001", "1e4", "-100", "1000001", "", "١٠٠"):
            with self.assertRaises(Error):
                channels.parse_price(t)
        self.assertEqual(finance.money(-123456789), "-1 234 567,89 ₽")
        self.assertEqual(finance.parts(12345), (11110, 1235))

    async def test_access_and_rights(self):
        for who in (OTHER, BUYER):
            with self.assertRaises(Error):
                await channels.add(self.tg, who, CID, "Новости", PRICE)
        self.tg.delete = False
        with self.assertRaises(Error):
            await self.add()
        self.tg.delete = True
        await channels.add(self.tg, SELLER, CID, "Новости", PRICE)
        self.assertFalse(channels.catalog(BUYER))
        with self.assertRaises(Error):
            await channels.moderate(self.tg, OTHER, CID, True)
        await channels.moderate(self.tg, ADMIN, CID, True)
        with self.assertRaises(Error):
            await channels.change(self.tg, OTHER, CID, "price", 20000)
        with self.assertRaises(Error):
            self.order(uid=SELLER)
        await channels.change(self.tg, SELLER, CID, "pause")
        self.assertFalse(channels.catalog(BUYER))
        with self.assertRaises(Error):
            self.order()
        await channels.change(self.tg, SELLER, CID, "resume")
        await channels.change(self.tg, SELLER, CID, "price", 33333)
        with self.assertRaises(Error):
            self.order()
        self.assertEqual(channels.catalog(BUYER)[0]["price_kopecks"], 33333)

    async def test_search_filter_sort_pages(self):
        for i in range(5):
            await self.add(CID - i, PRICE + 100 * i)
        with db.connection(True) as conn:
            conn.execute("INSERT INTO channel_stats VALUES(?,?,?,?)", (CID, 200, 5, db.now()))
            conn.execute("INSERT INTO channel_stats VALUES(?,?,?,?)", (CID - 2, 600, 4, db.now()))
            conn.execute("UPDATE channels SET subscribers=1500 WHERE chat_id=?", (CID - 1,))
        self.assertEqual(
            len(channels.catalog(BUYER, query="рОСсии", category="Новости", budget=PRICE + 100)),
            2,
        )
        self.assertFalse(channels.catalog(BUYER, query="' OR 1=1 --"))
        self.assertFalse(channels.catalog(BUYER, category="Игры"))
        self.assertEqual(len(channels.catalog(BUYER, offset=3)), 2)
        self.assertEqual(len(channels.catalog(BUYER, query="@TESTCHANNEL" + str(abs(CID)))), 1)
        for sort, i in {"cheap": 0, "high": 4, "aud": 1, "views": 2, "cpm": 2}.items():
            self.assertEqual(channels.catalog(BUYER, sort=sort)[0]["chat_id"], CID - i)
        self.assertIn("нет данных", channels.card(channels.channel(CID - 1)))
        self.assertIn("ERR ≈20.0%", channels.card(channels.channel(CID)))
        with self.assertRaises(Error):
            channels.catalog(BUYER, sort="1; DROP TABLE users")

    async def test_board_same_order(self):
        await self.add()
        v = creative.pack(message(text=None, video=video()))
        rid = market.create(BUYER, v, "Спорт", 15000)
        with self.assertRaises(Error):
            market.offer(OTHER, rid, CID, PRICE)
        aid = market.offer(SELLER, rid, CID, PRICE)
        with self.assertRaises(Error):
            market.offer(SELLER, rid, CID, PRICE)
        with self.assertRaises(Error):
            market.close(OTHER, rid)
        with self.assertRaises(Error):
            orders.create(OTHER, "o", aid, PRICE, self.mat, self.t + 100, "a", 60)
        oid = orders.create(BUYER, "o", aid, PRICE, self.mat, self.t + 100, "a", 60)
        self.assertEqual(json.loads(orders.get(BUYER, oid)["creative"]), v)
        with self.assertRaises(Error):
            orders.create(BUYER, "o", aid, PRICE, self.mat, self.t + 100, "b", 60)
        self.assertEqual(self.wallet()[1], PRICE)
        await orders.decide(self.tg, SELLER, oid, "reject")
        self.assertEqual(self.wallet()[0], 100000000)

    async def test_double_click_and_balance(self):
        await self.add(price=100000000)
        oid = self.order(price=100000000)
        with self.assertRaises(Error):
            self.order(price=100000000)
        with self.assertRaises(Error):
            self.order(nonce="b", price=100000000)
        self.assertEqual(len(db.read("SELECT * FROM orders")), 1)
        for uid, op in [
            (OTHER, "cancel"),
            (SELLER, "cancel"),
            (BUYER, "reject"),
            (BUYER, "accept"),
        ]:
            with self.assertRaises(Error):
                await orders.decide(self.tg, uid, oid, op)
        await orders.decide(self.tg, BUYER, oid, "cancel")
        with self.assertRaises(Error):
            await orders.decide(self.tg, BUYER, oid, "cancel")
        self.assertEqual(self.wallet(), (100000000, 0, 0))
        with self.assertRaises(sqlite3.IntegrityError):
            with db.connection(True) as conn:
                finance.entry(conn, BUYER, oid, "release", 0, -PRICE)

    async def test_concurrent_confirmation(self):
        await self.add()
        results = await asyncio.gather(
            *[asyncio.to_thread(self.order) for _ in range(5)], return_exceptions=True
        )
        self.assertEqual(sum(isinstance(x, int) for x in results), 1)
        self.assertEqual(self.wallet()[1], PRICE)
        self.assertEqual(sum(isinstance(x, Error) for x in results), 4)

    async def test_overlapping_slots(self):
        await self.add()
        a = self.order()
        b = self.order("b", uid=OTHER)
        await orders.decide(self.tg, SELLER, a, "accept")
        with self.assertRaises(Error):
            await orders.decide(self.tg, SELLER, b, "accept")
        with self.assertRaises(Error):
            self.order("c", delay=659)
        self.order("d", delay=660)

    async def test_block_and_audit(self):
        await self.add()
        with self.assertRaises(Error):
            control.block(BUYER, SELLER, True)
        with self.assertRaises(Error):
            control.block(ADMIN, ADMIN, True)
        control.block(ADMIN, SELLER, True)
        self.assertFalse(channels.catalog(BUYER))
        with self.assertRaises(Error):
            self.order()
        with self.assertRaises(Error):
            db.register(user(SELLER))
        control.block(ADMIN, SELLER, False)
        self.assertTrue(channels.catalog(BUYER))
        self.assertEqual(
            db.read("SELECT action FROM admin_actions ORDER BY id DESC")[0][0],
            "unblock",
        )

    async def test_sandbox_binding(self):
        self.assertEqual(config.durations(CID - 1), (3600, 86400))
        self.assertEqual(config.durations(CID), (60, 300))
        os.environ["TEST_CHANNEL_ID"] = "@test"
        with self.assertRaises(Error):
            config.fast_channel()

    async def test_button_limits(self):
        for invalid in (
            "x|http://example.org",
            "x|https://a:b@example.org",
            "x|javascript:alert()",
            "x|https://bad host",
            "x|https://t.me:abc",
            "|https://t.me",
        ):
            with self.assertRaises(Error):
                creative.parse_button(invalid)
        with self.assertRaises(Error):
            creative.pack(message(text="👍" * 2048))
        with self.assertRaises(Error):
            creative.pack(message(media_group_id="111"))

    async def test_stats_parser(self):
        p = analytics.Views("Name")
        p.feed(
            '<div class="tgme_widget_message" data-post="name/123"><span class="tgme_widget_message_views">1.2K</span></div><div class="tgme_widget_message" data-post="other/321"><span class="tgme_widget_message_views">42</span></div>'
        )
        self.assertEqual(p.values, {123: 1200})
        self.assertEqual(p.ids, {123})

    async def test_notifications_retry(self):
        with db.connection(True) as conn:
            db.notify(conn, BUYER, "Тест")
        self.tg.errors["sendMessage"] = [TimeoutError()]
        with self.assertLogs(level="WARNING"):
            await notifications.tick(self.tg)
        self.assertTrue(db.read("SELECT * FROM outbox WHERE tries=1"))
        self.t += 10
        await notifications.tick(self.tg)
        self.assertFalse(db.read("SELECT * FROM outbox"))
