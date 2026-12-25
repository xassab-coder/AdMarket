import asyncio
import os

from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.methods import DeleteMessage, SendMessage

from app import creative, finance, monitor, orders, publication
from app import database as db
from app.config import Error

from .support import (
    ADMIN,
    BUYER,
    CID,
    OTHER,
    PRICE,
    SELLER,
    Case,
    message,
    photo,
    video,
)


class Placement(Case):
    async def test_complete_fast_with_restart(self):
        await self.live()
        self.assertIn(
            f"https://t.me/testchannel{abs(CID)}/{self.mid}",
            db.read("SELECT body FROM outbox WHERE uid=? ORDER BY id DESC", BUYER)[0][0],
        )
        for t in range(0, 300, 10):
            if t == 100:
                db.init_db()
                publication.recover()
                await publication.tick(self.tg)
            await self.check(t)
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)
        self.assertFalse(self.tg.sent("deleteMessage"))
        await self.check(300)
        self.assertEqual(self.row()["status"], "closing")
        await self.check(310)
        await self.check(340)
        self.assertEqual(self.row()["status"], "paid")
        self.assertEqual(len(self.tg.sent("deleteMessage")), 1)
        self.assertEqual(self.wallet(), (100000000 - PRICE, 0, 0))
        self.assertEqual(self.wallet(SELLER), (100011110, 0, 11110))
        self.assertEqual(self.wallet(0)[0], 1235)
        with self.assertRaises(Error):
            finance.resolve(ADMIN, self.oid, False)

    async def test_complete_normal(self):
        os.environ["TEST_FAST_REVIEW"] = "0"
        await self.live()
        self.assertEqual((self.row()["top"], self.row()["duration"]), (3600, 86400))
        for t in range(0, 3600, 60):
            await self.check(t)
        for t in range(3600, 86400, 300):
            await self.check(t)
        await self.check(86400)
        await self.check(86460)
        self.assertEqual(self.row()["status"], "paid")
        self.assertEqual(self.tg.sent("deleteMessage")[0].message_id, self.mid)

    async def test_photo(self):
        await self.live(creative.pack(message(text=None, photo=[photo()], caption="Картинка")))
        self.assertEqual(self.tg.sent("sendPhoto")[0].caption, creative.PREFIX + "Картинка")

    async def test_video(self):
        await self.live(creative.pack(message(text=None, video=video())))
        self.assertEqual(self.tg.sent("sendVideo")[0].video, "video")

    async def test_entities_and_buttons(self):
        d = creative.pack(
            message(
                text="👍 Сайт",
                entities=[dict(type="text_link", offset=3, length=4, url="https://example.org")],
            )
        )
        d["buttons"] = [
            ["Сайт", "https://example.org"],
            ["Бот", "https://t.me/example"],
        ]
        await self.live(d)
        req = self.tg.sent("sendMessage")[0]
        self.assertEqual(req.entities[0].offset, 3 + creative.units(creative.PREFIX))
        self.assertEqual(len(req.reply_markup.inline_keyboard), 2)

    async def test_event_top_violation_and_refund(self):
        await self.live()
        self.t += 10
        monitor.event(message(CID, mid=self.mid + 1))
        await self.check(11)
        self.assertEqual(self.row()["status"], "dispute")
        self.assertEqual(self.wallet()[1], PRICE)
        with self.assertRaises(Error):
            finance.resolve(OTHER, self.oid, True)
        with self.assertRaises(Error):
            finance.resolve(ADMIN, self.oid, True)
        finance.resolve(ADMIN, self.oid, False)
        with self.assertRaises(Error):
            finance.resolve(ADMIN, self.oid, False)
        self.assertEqual(self.wallet(), (100000000, 0, 0))
        await self.check(300)
        self.assertEqual(len(self.tg.sent("deleteMessage")), 1)

    async def test_edits_and_after_top(self):
        await self.live()
        self.t += 60
        monitor.event(message(CID, mid=self.mid + 1))
        monitor.event(
            message(
                CID,
                mid=self.mid,
                edit_date=self.t,
                text=creative.PREFIX + self.mat["text"],
            ),
            True,
        )
        await self.check(65)
        self.assertEqual(self.row()["status"], "live")
        monitor.event(message(CID, mid=self.mid, edit_date=self.t, text="Подмена ссылки"), True)
        await self.check(90)
        self.assertEqual(self.row()["status"], "dispute")
        await self.check(300)
        finance.resolve(ADMIN, self.oid, True)
        with self.assertRaises(Error):
            finance.resolve(ADMIN, self.oid, False)
        self.assertEqual(self.wallet(0)[0], 1235)

    async def test_public_top(self):
        await self.live()
        await self.check(20, {self.mid, self.mid + 1})
        self.assertEqual(self.row()["status"], "dispute")

    async def test_temporary_timeout_not_dispute(self):
        await self.live()

        class Offline:
            def get(self, *a, **kw):
                raise TimeoutError

        self.t += 5
        await monitor.tick(self.tg, Offline())
        self.assertEqual(self.row()["failures"], 1)
        self.assertEqual(self.row()["status"], "live")
        for t in range(10, 300, 10):
            await self.check(t, None if t in (50, 100) else True)
        await self.check(300)
        await self.check(310)
        self.assertEqual(self.row()["status"], "paid")

    async def test_inconclusive_only_review(self):
        await self.live()
        for t in (1, 50, 100, 200, 290):
            await self.check(t, set())
            self.assertEqual(self.row()["status"], "live")
        await self.check(300)
        self.assertEqual(self.row()["status"], "review")
        self.assertEqual(self.wallet()[1], PRICE)
        self.assertEqual(self.wallet(0)[0], 0)

    async def test_missing_delete(self):
        await self.live()
        self.tg.errors["deleteMessage"] = [
            TelegramBadRequest(
                method=DeleteMessage(chat_id=CID, message_id=self.mid),
                message="Bad Request: message to delete not found",
            )
        ]
        with self.assertLogs(level="WARNING"):
            await self.check(300)
        self.assertEqual(self.row()["status"], "review")
        self.assertEqual(self.row()["cleanup"], "manual")

    async def test_delete_retry(self):
        await self.live()
        for t in range(0, 300, 10):
            await self.check(t)
        self.tg.errors["deleteMessage"] = [TimeoutError()]
        with self.assertLogs(level="WARNING"):
            await self.check(300)
        await self.check(306)
        await self.check(320)
        self.assertEqual(self.row()["status"], "paid")
        self.assertEqual(len(self.tg.sent("deleteMessage")), 2)

    async def test_manual_complaint(self):
        await self.live()
        with self.assertRaises(Error):
            orders.complain(OTHER, self.oid, "Не видно")
        orders.complain(BUYER, self.oid, "Нет рекламы")
        self.assertEqual(self.row()["status"], "dispute")
        with self.assertRaises(Error):
            orders.complain(BUYER, self.oid, "Нет рекламы")
        await self.check(310)
        self.assertEqual(self.wallet()[1], PRICE)

    async def test_pending_expiration(self):
        await self.add()
        self.oid = self.order()
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "pending")
        self.t += 601
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "cancelled")
        self.assertEqual(self.wallet()[1], 0)

    async def test_schedule_and_race(self):
        self.oid = await self.accepted()
        self.t -= 1
        await publication.tick(self.tg)
        self.assertFalse(self.tg.sent("sendMessage"))
        self.t += 1
        await asyncio.gather(publication.tick(self.tg), publication.tick(self.tg))
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)
        with self.assertRaises(Error):
            await orders.decide(self.tg, SELLER, self.oid, "accept")

    async def test_no_retry_ambiguous(self):
        self.oid = await self.accepted()
        self.tg.errors["sendMessage"] = [TimeoutError()]
        with self.assertLogs(level="WARNING"):
            await publication.tick(self.tg)
        publication.recover()
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "review")
        self.assertEqual(self.wallet()[1], PRICE)
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)

    async def test_crash_in_send(self):
        self.oid = await self.accepted()
        with db.connection(True) as conn:
            conn.execute("UPDATE orders SET status='sending',attempt=?", (self.t,))
        publication.recover()
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "review")
        self.assertFalse(self.tg.sent("sendMessage"))

    async def test_preflight_retry(self):
        self.oid = await self.accepted()
        self.tg.errors["getChat"] = [TimeoutError()]
        with self.assertLogs(level="WARNING"):
            await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "accepted")
        self.t += 3
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "live")

    async def test_lost_rights(self):
        self.oid = await self.accepted()
        self.tg.post = False
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "refund")
        self.assertFalse(self.tg.sent("sendMessage"))

    async def test_expired(self):
        self.oid = await self.accepted()
        self.t += 121
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "refund")

    async def test_rate_limit(self):
        self.oid = await self.accepted()
        self.tg.errors["sendMessage"] = [
            TelegramRetryAfter(
                method=SendMessage(chat_id=CID, text="Тест"),
                message="retry",
                retry_after=5,
            )
        ]
        await publication.tick(self.tg)
        self.t += 2
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "accepted")
        self.t += 4
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "live")

    async def test_age_guard(self):
        self.oid = await self.accepted()
        os.environ["TEST_CHANNEL_ID"] = str(CID - 1)
        await publication.tick(self.tg)
        self.assertFalse(self.tg.sent("sendMessage"))
        self.assertEqual(self.wallet()[1], 0)

    async def test_persistent_deletion_failure(self):
        await self.live()
        self.tg.errors["deleteMessage"] = [TimeoutError() for _ in range(3)]
        with self.assertLogs(level="WARNING"):
            for t in (300, 305, 315):
                await self.check(t)
        self.assertEqual(self.row()["status"], "review")
        self.assertEqual(self.wallet()[1], PRICE)
        await self.check(340)
        self.assertEqual(self.row()["cleanup"], "done")
        self.assertEqual(self.row()["status"], "review")

    async def test_restart_in_delete(self):
        await self.live()
        with db.connection(True) as conn:
            conn.execute("UPDATE orders SET cleanup='deleting',next_try=?", (self.ts + 480,))
        publication.recover()
        await self.check(301)
        self.assertEqual(self.row()["cleanup"], "done")
        self.assertEqual(self.row()["status"], "review")

    async def test_no_events_feed(self):
        await self.live()
        for t in range(0, 301, 10):
            await self.check(t)
        self.assertEqual(self.row()["status"], "closing")
        self.t += 150
        await monitor.tick(self.tg, None)
        self.assertEqual(self.row()["status"], "review")

    async def test_very_long_throttle(self):
        self.oid = await self.accepted()
        self.tg.errors["sendMessage"] = [
            TelegramRetryAfter(
                method=SendMessage(chat_id=CID, text="Тест"), message="retry", retry_after=600
            )
        ]
        await publication.tick(self.tg)
        self.t += 25
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "refund")
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)

    async def test_payout_rolls_back_on_failure(self):
        import sqlite3

        await self.live()
        orders.complain(BUYER, self.oid, "Не вижу материал")
        await self.check(300)
        with db.connection(True) as conn:
            conn.execute("""CREATE TRIGGER fail_commission BEFORE INSERT ON ledger WHEN NEW.kind='fee'
                BEGIN SELECT RAISE(ABORT,'test rollback'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            finance.resolve(ADMIN, self.oid, True)
        self.assertEqual(self.row()["status"], "dispute")
        self.assertEqual(self.wallet()[1], PRICE)
        self.assertEqual(self.wallet(SELLER)[2], 0)
        self.assertEqual(self.wallet(0)[0], 0)
        self.assertFalse(db.read("SELECT * FROM admin_actions WHERE action='paid'"))
        with db.connection(True) as conn:
            conn.execute("DROP TRIGGER fail_commission")
        finance.resolve(ADMIN, self.oid, True)
        self.assertEqual(self.wallet(SELLER)[2], 11110)

    async def test_new_owner(self):
        self.oid = await self.accepted()
        self.tg.owner = OTHER
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "refund")
        self.assertEqual(self.wallet()[1], 0)
        self.assertFalse(self.tg.sent("sendMessage"))

    async def test_telegram_rejects_creative(self):
        self.oid = await self.accepted()
        self.tg.errors["sendMessage"] = [
            TelegramBadRequest(method=SendMessage(chat_id=CID, text="Тест"), message="Bad Request")
        ]
        await publication.tick(self.tg)
        await publication.tick(self.tg)
        self.assertEqual(self.row()["status"], "refund")
        self.assertEqual(self.wallet()[1], 0)
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)

    async def test_ambiguous_retry_cannot_double_pay(self):
        from concurrent.futures import ThreadPoolExecutor

        await self.live()
        orders.complain(BUYER, self.oid, "Проверить публикацию")
        await self.check(300)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(finance.resolve, ADMIN, self.oid, pay) for pay in (True, False)]
        self.assertEqual(sum(f.exception() is None for f in jobs), 1)
        self.assertEqual(sum(isinstance(f.exception(), Error) for f in jobs), 1)
        self.assertEqual(self.wallet()[1], 0)
        self.assertEqual(self.wallet()[0] + self.wallet(SELLER)[2] + self.wallet(0)[0], 100000000)
