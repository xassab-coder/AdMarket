"""Integration with an in-process ASGI client, isolated DB and fake Bot API."""

import asyncio
import hmac
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlencode

import httpx

from app import api, bot, channels, config, finance, orders, publication, stars, ton
from app import database as db

from .support import ADMIN, BUYER, CID, OTHER, SELLER, Case, user

DEST = "0:" + "b" * 64


class Mini(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        os.environ["MINI_APP_URL"] = "https://example.test"
        self.tg.get_chat = AsyncMock(
            return_value=SimpleNamespace(
                id=CID,
                username="mywork_testing",
                type="channel",
                title="Наш канал",
                photo=None,
                description="Описание",
            )
        )
        api.app.state.bot = self.tg
        api.hits.clear()
        self.http = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app), base_url="https://example.test"
        )
        self.addAsyncCleanup(self.http.aclose)
        await api.seller(
            SELLER, api.Data(label="@mywork_testing", category="Новости", price=1000), True
        )
        await channels.moderate(self.tg, ADMIN, CID, True)

    def signed(self, uid, age=0):
        d = dict(
            auth_date=str(self.t - age),
            user=user(uid).model_dump_json(exclude={"is_bot"}, exclude_none=True),
        )
        data = "\n".join(f"{k}={d[k]}" for k in sorted(d))
        key = hmac.digest(b"WebAppData", self.tg.token.encode(), "sha256")
        return urlencode({**d, "hash": hmac.digest(key, data.encode(), "sha256").hex()})

    async def call(self, path, uid=BUYER, code=200, **body):
        r = await self.http.post(
            "/api/" + path, json=body, headers={"X-Telegram-Init-Data": self.signed(uid)}
        )
        self.assertEqual(r.status_code, code, r.text[:200])
        return r.json()

    def create(self, delay=600):
        self.oid = stars.create(BUYER, CID, self.mat, self.t + delay, 1000, "admarket-test")
        return self.oid

    async def approve(self):
        await stars.decide(self.tg, SELLER, self.create(), "accept")
        return self.row()["payload"]

    async def publish(self):
        await self.approve()
        stars.simulate(BUYER, self.oid)
        self.t += 600
        await publication.tick(self.tg)
        o = self.row()
        self.assertEqual(o["stage"], "MONITORING")
        self.ts, self.mid = o["published"], o["mid"]

    async def finish(self):
        stars.configure(
            ADMIN,
            dict(
                hold_days=0,
                rate=1000,
                minimum=1,
                maximum=10000000,
                daily=10000000,
                reserve_nano=1,
                payout_stop=0,
            ),
        )
        await self.publish()
        for i in range(0, 321, 10):
            if i == 60:
                db.init_db()
                publication.recover()
                await publication.tick(self.tg)
            await self.check(i)
        self.assertEqual(self.row()["stage"], "COMPLETED")
        self.assertEqual(len(self.tg.sent("sendMessage")), 1)

    async def request(self):
        await self.finish()
        ton.convert(ADMIN, "batch-001", 900, 1000)
        with db.connection(True) as conn:
            conn.execute("INSERT INTO wallets VALUES(?,?,0)", (SELLER, DEST))
        return ton.request(SELLER, 900000)

    async def test_auth_and_policy(self):
        for raw in [
            "",
            self.signed(OTHER, 3601),
            self.signed(BUYER) + "0",
            self.signed(ADMIN) + "&auth_date=0",
        ]:
            r = await self.http.post("/api/home", headers={"X-Telegram-Init-Data": raw}, json={})
            self.assertEqual(r.status_code, 403)
        self.assertFalse((await self.call("home"))["admin"])
        await self.call("admin/stats", code=403)
        await self.call("admin/block", ADMIN, id=OTHER, flag=True)
        await self.call("home", OTHER, code=403)
        await self.call("withdraw", price=100, address=DEST, code=422)
        await self.call("create", price=90.3, code=422)
        await self.call("create", text="Тест", buttons=["Кнопка | javascript:alert(1)"], code=403)
        await self.call("delete")
        await self.call("home", code=403)

    async def test_admin_views(self):
        self.create()
        for view in "stats users orders channels reviews disputes support entries withdrawals refunds errors audit".split():
            await self.call("admin/" + view, ADMIN)
        await self.call("admin/settings", ADMIN, values={"paused": 1})
        await self.call("admin/settings", ADMIN, values={"admin_id": OTHER}, code=403)
        await self.call("admin/moderate", BUYER, id=CID, flag=False, code=403)
        self.assertTrue((await self.call("home"))["cfg"]["paused"])

    async def test_catalog(self):
        self.assertFalse(await self.call("catalog", values={"ratingMin": 1}))
        self.assertFalse(await self.call("catalog", values={"starsMax": 900}))
        self.assertFalse(await self.call("catalog", text="' OR 1=1 --"))
        await self.call("catalog", sort="stars;delete", code=403)
        await self.call("favorite", id=CID, flag=True)
        result = await self.call(
            "catalog", text="НАШ", flag=True, category="Новости", sort="popular"
        )
        self.assertEqual(result[0]["chat_id"], CID)
        self.assertIsNone(result[0]["err"])
        await self.call("pause", BUYER, id=CID, flag=True, code=403)
        await self.call("pause", SELLER, id=CID, flag=True)
        self.assertFalse(await self.call("catalog"))
        self.tg.delete = False
        await self.call("pause", SELLER, id=CID, flag=False, code=403)

    async def test_upload_and_order(self):
        for body, code in [(b"wrong", 403), (b"\xff\xd8\xfftest", 200)]:
            r = await self.http.post(
                "/api/upload",
                headers={"X-Telegram-Init-Data": self.signed(BUYER)},
                files={"file": ("a.jpg", body, "image/jpeg")},
            )
            self.assertEqual(r.status_code, code, r.text)
        self.assertEqual(len(self.tg.sent("deleteMessage", BUYER)), 1)
        data = dict(
            id=CID,
            text="Пример",
            ts=self.t + 600,
            price=1000,
            upload=r.json()["token"],
            nonce="abcdefghijklm",
        )
        await self.call("create", OTHER, code=403, **data)
        k = (await self.call("create", **data))["id"]
        self.assertEqual((await self.call("create", **data))["id"], k)
        await self.call("order", OTHER, id=k, code=403)
        await self.call("accept", BUYER, id=k, code=403)
        await self.call("accept", SELLER, id=k)
        await self.call("accept", SELLER, id=k, code=403)
        await self.call("delete", code=403)
        self.assertTrue((await self.call("invoice", id=k))["sandbox"])
        await self.call("simulate", SELLER, id=k, code=403)
        await self.call("simulate", id=k)
        await self.call("simulate", id=k, code=403)
        await self.call("review", id=k, price=5, text="Хорошо", code=403)
        info = await self.call("order", id=k)
        self.assertEqual(info["stage"], "SCHEDULED")
        self.t += 600
        await publication.tick(self.tg)
        self.assertEqual(len(self.tg.sent("sendPhoto")), 1)

    async def test_slots_expiry(self):
        self.create()
        with self.assertRaises(config.Error):
            stars.create(OTHER, CID, self.mat, self.t + 650, 1000, "different")
        await stars.decide(self.tg, BUYER, self.oid, "cancel")
        self.assertEqual(self.row()["stage"], "CANCELLED")
        self.oid = stars.create(OTHER, CID, self.mat, self.t + 650, 1000, "different")
        self.t += 651
        await stars.tick(self.tg)
        self.assertEqual(orders.get(OTHER, self.oid)["stage"], "EXPIRED")
        self.assertFalse(db.read("SELECT 1 FROM bookings"))

    async def test_daily_slots_and_actual_top(self):
        os.environ["TEST_FAST_REVIEW"] = "0"
        self.create()
        start = self.t + 600
        calendar = await self.call("availability", id=CID)
        self.assertEqual(calendar["slots"], [dict(start=start, finish=start + 3600)])
        self.assertEqual(calendar["next"], start + 3600)
        self.assertEqual(calendar["duration"], 86400)
        with self.assertRaisesRegex(config.Error, "Время занято"):
            stars.create(OTHER, CID, self.mat, start + 3599, 1000, "overlap")
        second = stars.create(OTHER, CID, self.mat, start + 3600, 1000, "second")
        self.assertNotEqual(second, self.oid)
        # Releasing an unconfirmed slot makes it available again.
        await stars.decide(self.tg, OTHER, second, "cancel")
        await stars.decide(self.tg, SELLER, self.oid, "accept")
        stars.simulate(BUYER, self.oid)
        self.t = start + 10
        await publication.tick(self.tg)
        self.assertEqual(self.row()["stage"], "MONITORING")
        calendar = await self.call("availability", id=CID)
        self.assertEqual(calendar["slots"], [dict(start=start + 10, finish=start + 3610)])
        self.assertEqual(calendar["next"], start + 3660)
        with self.assertRaisesRegex(config.Error, "Время занято"):
            stars.create(OTHER, CID, self.mat, start + 3600, 1000, "late-overlap")
        second = stars.create(OTHER, CID, self.mat, start + 3660, 1000, "after-top")
        await stars.decide(self.tg, SELLER, second, "accept")
        stars.simulate(OTHER, second)
        self.t = start + 3660
        await publication.tick(self.tg)
        self.assertEqual(orders.get(OTHER, second)["stage"], "MONITORING")
        self.assertEqual(self.row()["stage"], "MONITORING")
        self.assertEqual(len(self.tg.sent("sendMessage")), 2)
        self.assertEqual(self.row()["duration"], 86400)
        self.assertEqual(self.row()["top"], 3600)

    async def test_parallel_slot_claim_and_expired_visibility(self):
        start = self.t + 600
        results = await asyncio.gather(
            *(
                asyncio.to_thread(stars.create, uid, CID, self.mat, start, 1000, nonce)
                for uid, nonce in ((BUYER, "race-1"), (OTHER, "race-2"))
            ),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, int) for r in results), 1)
        self.assertEqual(sum(isinstance(r, config.Error) for r in results), 1)
        self.assertEqual(len((await self.call("availability", id=CID))["slots"]), 1)
        # An expired approval must not block the calendar even before the worker runs.
        with db.connection(True) as conn:
            conn.execute("UPDATE orders SET deadline=?", (self.t,))
        self.assertEqual((await self.call("availability", id=CID))["slots"], [])
        stars.create(BUYER, CID, self.mat, start, 1000, "new-after-expiry")

    async def test_payment_timeout(self):
        await stars.decide(self.tg, SELLER, self.create(86400), "accept")
        self.assertEqual(self.row()["deadline"] - self.t, 1800)
        self.t += 1800
        await stars.tick(self.tg)
        self.assertEqual(self.row()["stage"], "EXPIRED")
        with self.assertRaises(config.Error):
            stars.simulate(BUYER, self.oid)

    async def test_reject(self):
        await stars.decide(self.tg, SELLER, self.create(), "reject")
        self.assertEqual(self.row()["stage"], "REJECTED")
        self.assertFalse(db.read("SELECT 1 FROM bookings"))

    async def test_price(self):
        p = await self.approve()
        await self.call("edit", SELLER, id=CID, price=1100, category="Новости")
        with self.assertRaises(config.Error):
            stars.checkout(BUYER, p, 1000, "XTR", "q")

    async def test_telegram_events(self):
        os.environ["PAYMENT_MODE"] = "telegram-test"
        p = await self.approve()
        self.tg.create_invoice_link = AsyncMock(return_value="https://t.me/$test")
        await stars.invoice(self.tg, BUYER, self.oid)
        self.assertEqual(self.tg.create_invoice_link.call_args.kwargs["currency"], "XTR")
        for args in [
            (BUYER, p, 999, "XTR"),
            (OTHER, p, 1000, "XTR"),
            (BUYER, p, 1000, "USD"),
            (BUYER, "bad", 1000, "XTR"),
        ]:
            with self.assertRaises(config.Error):
                stars.checkout(*args, "q")
        q = SimpleNamespace(
            from_user=user(BUYER),
            invoice_payload=p,
            total_amount=1000,
            currency="XTR",
            id="query",
            answer=AsyncMock(),
            telegram_payment_charge_id="charge",
        )
        await bot.pay_check(q)
        q.answer.assert_awaited_once_with(ok=True)
        with self.assertRaises(config.Error):
            stars.checkout(BUYER, p, 1000, "XTR", "another")
        m = SimpleNamespace(chat=SimpleNamespace(id=BUYER, type="private"), successful_payment=q)
        for _ in range(2):
            bot.process_receipt(m)
        self.assertEqual(len(db.read("SELECT 1 FROM entries")), 1)
        self.assertEqual(self.row()["stage"], "SCHEDULED")
        stars.receive(BUYER, p, 1000, "XTR", "extra")
        self.tg.refund_star_payment = AsyncMock(side_effect=[TimeoutError(), True])
        await stars.tick(self.tg)
        self.t += 10
        await stars.tick(self.tg)
        stars.refunded("extra", BUYER, 1000, "XTR")
        self.assertEqual(db.read("SELECT state FROM refunds")[0][0], "done")
        self.assertEqual(db.read("SELECT sum(amount) FROM entries")[0][0], 1000)

    async def test_finance_and_review(self):
        await self.finish()
        self.assertEqual(
            [r[0] for r in db.read("SELECT amount FROM entries ORDER BY id")], [1000, 900, 100]
        )
        with db.connection() as conn:
            self.assertEqual(ton.totals(conn)["gap"], 0)
        await self.call("review", SELLER, id=self.oid, price=5, text="Отзыв", code=403)
        await self.call("review", id=self.oid, price=4, text="Отзыв")
        await self.call("review", id=self.oid, price=5, text="Отзыв", code=403)
        self.assertIsNone((await self.call("channel", id=CID))["rating"])
        await self.call("admin/review", ADMIN, id=self.oid, flag=True)
        self.assertEqual((await self.call("channel", id=CID))["rating"], 4)

    async def test_dispute(self):
        await self.publish()
        orders.complain(BUYER, self.oid, "Проверьте пост")
        self.assertEqual(self.row()["stage"], "DISPUTED")
        self.assertFalse(db.read("SELECT 1 FROM earnings"))
        with self.assertRaises(config.Error):
            finance.resolve(ADMIN, self.oid, True)
        await self.call("admin/resolve", OTHER, id=self.oid, code=403)
        await self.call("admin/resolve", ADMIN, id=self.oid, flag=False)
        await stars.tick(self.tg)
        await stars.tick(self.tg)
        self.assertEqual(self.row()["stage"], "REFUNDED")
        self.assertEqual(db.read("SELECT sum(amount) FROM entries")[0][0], 0)

    async def test_missing_rights(self):
        await self.approve()
        stars.simulate(BUYER, self.oid)
        self.tg.post = False
        self.t += 600
        await publication.tick(self.tg)
        await stars.tick(self.tg)
        self.assertEqual(self.row()["stage"], "REFUNDED")

    async def test_shortage_restart_and_duplicate(self):
        await self.request()
        with self.assertRaises(config.Error):
            ton.request(SELLER, 900000)
        await ton.tick()
        self.assertEqual(db.read("SELECT state FROM withdrawals")[0][0], "queued")
        stars.configure(ADMIN, dict(sim_balance=1000000, payout_stop=1))
        await ton.tick()
        self.assertFalse(db.read("SELECT 1 FROM entries WHERE kind='sent'"))
        db.init_db()
        stars.configure(ADMIN, dict(payout_stop=0))
        await asyncio.gather(ton.tick(), ton.tick())
        self.assertEqual(
            len(db.read("SELECT 1 FROM entries WHERE kind='sent' AND amount=-900000")), 1
        )
        self.assertEqual((await self.call("admin/stats", ADMIN))["totals"]["nano_gap"], 0)

    async def test_connect_proof_bound_to_user(self):
        nonce = ton.challenge(SELLER)
        proof = dict(
            payload=nonce, timestamp=self.t, domain={"value": "example.test", "lengthBytes": 12}
        )
        with (
            patch.object(
                ton,
                "api",
                side_effect=[{"status": "active", "is_wallet": True}, {"public_key": "a" * 64}],
            ),
            patch.object(ton, "wallet_tool", return_value=True),
        ):
            with self.assertRaises(config.Error):
                await ton.connect(OTHER, DEST, "-3", proof)
            await ton.connect(SELLER, DEST, "-3", proof)
            with self.assertRaises(config.Error):
                await ton.connect(SELLER, DEST, "-3", proof)

    async def test_identity_lock(self):
        stars.bind(self.tg.id)
        with self.assertRaises(config.Error):
            stars.bind(self.tg.id + 1)
        os.environ["PAYMENT_MODE"] = "live"
        with self.assertRaises(config.Error):
            stars.bind(self.tg.id)

    async def test_admin_before_publish(self):
        await self.approve()
        stars.simulate(BUYER, self.oid)
        await self.call("admin/refund", SELLER, id=self.oid, code=403)
        await self.call("admin/refund", ADMIN, id=self.oid)
        await self.call("admin/refund", ADMIN, id=self.oid, code=403)
        await stars.tick(self.tg)
        self.t += 600
        await publication.tick(self.tg)
        self.assertEqual(self.row()["stage"], "REFUNDED")
        self.assertFalse(self.tg.sent("sendMessage"))

    async def test_unmatched_refunds_stop(self):
        stars.configure(ADMIN, dict(minimum=1, maximum=10, daily=10, reserve_nano=1, payout_stop=0))
        for _ in range(2):
            stars.refunded("unknown", BUYER, 50, "XTR")
        self.assertEqual(len(await self.call("admin/unmatched", ADMIN)), 1)
        self.assertEqual((await self.call("home"))["cfg"]["payout_stop"], 1)

    async def test_broadcast_timeout_then_receipt(self):
        wid = await self.request()
        source = "0:" + "e" * 64
        os.environ.update(PAYMENT_MODE="telegram-test", TON_SOURCE=source, ENABLE_TON_SEND="yes")
        with (
            patch.object(ton, "wallet_tool", return_value="fixture"),
            patch.object(
                ton,
                "api",
                side_effect=[
                    dict(status="active", is_wallet=True),
                    dict(balance=1000000),
                    dict(seqno=22),
                    TimeoutError(),
                ],
            ) as http,
        ):
            with self.assertRaises(TimeoutError):
                await ton.tick()
            self.assertEqual(http.await_count, 4)
        w = db.read("SELECT * FROM withdrawals WHERE id=?", wid)[0]
        self.assertEqual(w["state"], "sent")
        db.init_db()
        msg = dict(
            decoded_body=dict(text=w["tag"]),
            hash="msg",
            value=w["nano"],
            destination=dict(address=DEST),
            bounced=False,
            fwd_fee=12,
        )
        tx = dict(
            account=dict(address=source),
            utime=self.t,
            hash="tx",
            success=True,
            aborted=False,
            out_msgs=[msg],
            total_fees=200,
        )
        dest = dict(account=dict(address=DEST), in_msg=msg, success=True, aborted=False)
        trace = dict(transaction=tx, children=[dict(transaction=dest)])
        with patch.object(
            ton,
            "api",
            side_effect=[
                dict(transactions=[]),
                dict(transactions=[tx]),
                dict(trace, emulated=True),
                dict(transactions=[tx]),
                trace,
            ],
        ) as http:
            await ton.tick()
            await ton.tick()
            self.assertFalse(db.read("SELECT 1 FROM withdrawals WHERE state='done'"))
            await ton.tick()
            await ton.tick()
            self.assertTrue(all(len(r.args) == 1 for r in http.await_args_list))
        self.assertEqual(tuple(db.read("SELECT tx,network_fee FROM withdrawals")[0]), ("tx", 212))

    async def test_legacy_upgrade(self):
        original = db.DB
        db.DB = original.parent / "legacy.db"
        db.init_legacy()
        with db.connection(True) as conn:
            conn.execute(
                "INSERT INTO users(telegram_id,first_name) VALUES(?,?)", (BUYER, "Старое имя")
            )
            finance.start_balance(conn, BUYER)
        db.init_db()
        db.init_db()
        self.assertEqual(db.read("PRAGMA user_version")[0][0], 3)
        self.assertEqual(self.wallet()[0], 100000000)
        self.assertFalse(db.read("SELECT 1 FROM entries"))
        self.assertTrue(list((db.DB.parent / "backups").glob("manual-*.db")))

    async def test_mini_bot(self):
        msg = await self.ui(BUYER, "/start")
        self.assertEqual(
            msg.reply_markup.inline_keyboard[0][0].web_app.url, os.environ["MINI_APP_URL"]
        )
        await self.ui(BUYER, "/paysupport")
        await self.ui(BUYER, "Проверьте оплату заказа")
        self.assertTrue(await self.call("admin/support", ADMIN))
        await self.ui(SELLER, key=f"accept:{self.create()}")
        self.assertEqual(self.row()["stage"], "PENDING_PAYMENT")

    async def test_rounding_and_change_after_conversion(self):
        self.assertEqual([ton.converted(1, 5, 2, r) for r in range(3)], [2, 3, 3])
        self.assertEqual([ton.converted(1, 7, 3, r) for r in range(3)], [2, 2, 3])
        await self.finish()
        await self.call(
            "admin/settings",
            ADMIN,
            values=dict(rate=1000, rate_per=7, rounding=2, available_xtr=1000, fragment_min=100),
        )
        stats = await self.call("admin/stats", ADMIN)
        self.assertEqual(stats["totals"]["recommended"], 900)
        await self.call("admin/convert", ADMIN, price=900, ts=1000, text="wrongquote", code=403)
        args = dict(price=900, ts=1000, text="batch-5", values={"rate_per": 7, "rounding": 2})
        await self.call("admin/convert", ADMIN, **args)
        await self.call("admin/convert", ADMIN, **args, code=403)
        await self.call("admin/settings", ADMIN, values=dict(rate=500))
        funds = (await self.call("home", SELLER))["funds"]
        self.assertEqual(funds["available"], 128572)
        self.assertEqual((await self.call("admin/stats", ADMIN))["settings"]["available_xtr"], 0)

    async def test_withdraw_quote_and_cooldown(self):
        await self.finish()
        ton.convert(ADMIN, "batch-002", 900, 1000)
        with db.connection(True) as conn:
            conn.execute("INSERT INTO wallets VALUES(?,?,?)", (SELLER, DEST, self.t + 3600))
        data = dict(price=900000, id=self.oid, values=dict(fee=0))
        await self.call("withdraw", SELLER, code=403, **data)
        self.t += 3601
        await self.call(
            "admin/settings", ADMIN, values=dict(seller_fee=10, minimum=11, sim_balance=1000000)
        )
        await self.call("withdraw", SELLER, code=403, **data)
        data["values"]["fee"] = 10
        await self.call("withdraw", SELLER, **data)
        await self.call("withdraw", SELLER, code=403, **data)
        await ton.tick()
        self.assertEqual(
            tuple(db.read("SELECT nano,address,fee FROM withdrawals")[0]), (899990, DEST, 10)
        )
        self.assertEqual(db.read("SELECT amount FROM entries WHERE kind='withheld'")[0][0], 10)

    async def test_live_guards(self):
        os.environ["PAYMENT_MODE"] = "live"
        with self.assertRaises(config.Error):
            stars.configure(ADMIN, dict(hold_days=0))
        with self.assertRaises(config.Error):
            stars.configure(ADMIN, dict(payout_stop=0))
        with self.assertRaises(config.Error):
            stars.simulate(BUYER, 1)
        with patch.object(ton, "api", side_effect=AssertionError):
            await ton.tick()

    async def test_sandbox_destination_changed(self):
        await self.approve()
        stars.simulate(BUYER, self.oid)
        self.tg.get_chat.return_value.username = "elsewhere"
        self.t += 600
        await publication.tick(self.tg)
        self.assertFalse(self.tg.sent("sendMessage"))
        self.assertEqual(self.row()["stage"], "FAILED")
        await stars.tick(self.tg)
        self.assertEqual(self.row()["stage"], "REFUNDED")

    async def test_rate_limit(self):
        for _ in range(6):
            await self.call("challenge")
        await self.call("challenge", code=403)
        await self.call("challenge", SELLER)
        self.t += 61
        await self.call("challenge")
