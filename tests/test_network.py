import asyncio
import os
import sqlite3
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from app import api, config, hooks, network, stars, ton
from app import database as db
from examples import demo
from sdk.admarket import Client, verify

from .support import ADMIN, BUYER, OTHER, SELLER, Case, user


class Ads(Case):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        api.hits.clear()
        api.app.state.bot = self.tg
        api.app.state.bot_name = "market_bot"
        os.environ["MINI_APP_URL"] = "https://example.test"
        self.t = int(time.time())
        self.partner = network.manage(
            SELLER,
            "partner",
            network.Input(
                title="Sample_developer_bot", category="Игры", target="bot", reward="Одна попытка"
            ),
        )
        self.pid = self.partner["id"]
        network.moderate(
            ADMIN, "partner", network.Input(id=self.pid, title=self.partner["challenge"], flag=True)
        )
        self.keys = network.manage(SELLER, "rotate", network.Input(id=self.pid))
        self.client = Client(
            "https://example.test",
            self.keys["key"],
            self.keys["webhook_secret"],
            transport=httpx.ASGITransport(app=api.app),
        )
        self.addAsyncCleanup(self.client.close)
        self.campaign = network.Input(
            nonce="unique-campaign",
            category="Игры",
            title="Весна",
            body="Зелёный сад",
            question="Какого цвета сад?",
            choices=["Зелёного", "Синего"],
            price=100,
            budget=100,
        )
        self.cid = network.manage(BUYER, "campaign", self.campaign)["id"]
        network.moderate(ADMIN, "campaign", network.Input(id=self.cid, flag=True))
        network.manage(BUYER, "start", network.Input(id=self.cid))

    async def issue(self, uid=OTHER, ref="request-id-123"):
        a = await self.client.ad(uid, ref, consent=True)
        return a["link"].split("ad_")[-1]

    async def open(self):
        token = await self.issue()
        m = await self.ui(OTHER, "/start ad_" + token)
        self.assertIn("Зелёный сад", m.text)
        return token

    async def test_sdk_flow_and_payment(self):
        self.assertIsNone(await self.client.next_event())
        await self.client.test()
        e = await self.client.next_event()
        self.assertEqual(e["kind"], "integration.test")
        await self.client.ack(e["id"])
        token = await self.open()
        self.assertEqual((await self.client.stats())["delivered"], 1)
        self.t += 5
        await self.ui(OTHER, key="quiz:" + token + ":0")
        with self.assertRaises(config.Error):
            network.answer(OTHER, token, 0)
        e = await self.client.next_event()
        self.assertEqual(e["kind"], "task.verified")
        self.assertEqual((await self.client.stats())["billed"], 0)
        with patch.object(demo, "DB", db.DB.parent / "test-demo.db"):
            demo.setup()
            demo.store("INSERT INTO requests VALUES(?,?,NULL)", e["reference"], OTHER)
            demo.grant(e)
            demo.grant(e)
            self.assertEqual(demo.balance(OTHER), 1)
        self.assertTrue((await self.client.ack(e["id"]))["ok"])
        self.assertTrue((await self.client.ack(e["id"]))["duplicate"])
        self.assertEqual((await self.client.next_event())["earned"], 90)
        self.assertEqual((await self.client.stats())["commission"], 10)
        self.assertEqual(
            network.manage(BUYER, "overview", network.Input())["stats"][0]["spend"], 100
        )
        self.assertEqual(db.read("SELECT sum(amount) FROM entries WHERE unit='TEST'")[0][0], 0)
        with db.connection() as c:
            self.assertEqual(ton.balances(c, SELLER)["waiting"], 90)
            self.assertEqual(ton.totals(c)["gap"], 0)
        self.t += 22 * 86400
        stars.configure(
            ADMIN,
            dict(
                rate=1000,
                maximum=100000,
                daily=100000,
                minimum=1,
                reserve_nano=1,
                sim_balance=100000,
                payout_stop=0,
            ),
        )
        ton.convert(ADMIN, "trial", 90, 1000)
        with db.connection(True) as c:
            c.execute("INSERT INTO wallets VALUES(?,?,0)", (SELLER, "0:" + "e" * 64))
        ton.request(SELLER, 90000, -1, 0)
        await ton.tick()
        self.assertTrue(db.read("SELECT 1 FROM withdrawals WHERE state='done' AND tx LIKE 'SIM-%'"))

    async def test_risk_review(self):
        token = await self.open()
        network.answer(OTHER, token, 0)
        await self.client.ack((await self.client.next_event())["id"])
        self.assertEqual((await self.client.stats())["frozen"], 1)
        db.init_db()
        entry = network.moderate(ADMIN, "risk", network.Input())[0]
        network.moderate(ADMIN, "adjudicate", network.Input(id=entry["id"], flag=True))
        self.assertEqual((await self.client.stats())["billed"], 1)
        with self.assertRaises(config.Error):
            network.moderate(ADMIN, "adjudicate", network.Input(id=entry["id"], flag=True))

    async def test_concurrent_budget(self):
        def request(n):
            with db.connection(True) as c:
                return network.request_ad(
                    c,
                    network.site_for(c, self.keys["key"]),
                    network.RequestAd(
                        telegram_id=n + 500, reference=f"test-refer-{n:03}", consent=True
                    ),
                    "market_bot",
                )

        result = await asyncio.gather(*(asyncio.to_thread(request, n) for n in range(8)))
        self.assertEqual(sum(bool(x["ad"]) for x in result), 1)
        self.t += 601
        self.assertTrue(request(9)["ad"])

    async def test_pause_mismatch_replay(self):
        t = await self.issue()
        with self.assertRaises(config.Error):
            await network.show_task(AsyncMock(), ADMIN, t)
        with self.assertRaises(config.Error):
            network.answer(OTHER, t, 0)
        network.manage(BUYER, "pause", network.Input(id=self.cid))
        with self.assertRaises(config.Error):
            await network.show_task(AsyncMock(), OTHER, t)
        network.manage(BUYER, "start", network.Input(id=self.cid))
        await network.show_task(AsyncMock(), OTHER, t)
        with self.assertRaises(config.Error):
            await network.show_task(AsyncMock(), OTHER, t)
        self.t += 5
        network.answer(OTHER, t, 1)
        self.assertIsNone(await self.client.next_event())
        with self.assertRaises(httpx.HTTPStatusError):
            await self.issue(ref="next-request-9000")
        self.t += 70
        self.assertIsNone(await self.client.ad(OTHER, "next-request-9000", consent=True))
        self.assertFalse(db.read("SELECT * FROM entries"))

    async def test_isolation(self):
        for uid in (SELLER, BUYER):
            with self.assertRaises(config.Error):
                network.moderate(uid, "campaign", network.Input(id=self.cid, flag=True))
        os.environ["MODERATOR_IDS"] = str(OTHER)
        with self.assertRaises(config.Error):
            network.moderate(OTHER, "clear-risk", network.Input(id=self.pid))
        with self.assertRaises(config.Error):
            network.manage(OTHER, "rotate", network.Input(id=self.pid))
        for uid, consent in ((SELLER, True), (OTHER, False)):
            with self.assertRaises(httpx.HTTPStatusError):
                await self.client.ad(uid, "consent-test-00", consent=consent)
        self.assertIsNone(await self.client.ad(BUYER, "advertiser-test", consent=True))
        network.manage(SELLER, "rotate", network.Input(id=self.pid))
        with self.assertRaises(httpx.HTTPStatusError):
            await self.client.stats()
        network.manage(SELLER, "revoke", network.Input(id=self.pid))
        self.assertIsNone(db.read("SELECT key_hash FROM partners")[0][0])
        os.environ["PAYMENT_MODE"] = "telegram-test"
        with self.assertRaises(config.Error):
            network.manage(BUYER, "campaign", self.campaign)

    async def test_permission_and_modes(self):
        os.environ["ALLOW_TEST_POSTS"] = "no"
        self.assertFalse(config.can_publish(-1001234567890))
        os.environ.update(PAYMENT_MODE="production", ENABLE_LIVE_STARS="yes", ENABLE_TON_SEND="yes")
        with self.assertRaises(config.Error):
            stars.bind(self.tg.id)
        with self.assertRaises(config.Error):
            await ton.api("accounts/test")
        with self.assertRaises(config.Error):
            stars.receive(BUYER, "bad", 1, "XTR", "unwanted")
        with self.assertRaises(config.Error):
            await stars.tick(self.tg)

    async def test_journal(self):
        with db.connection(True) as c:
            stars.post(c, "example", SELLER, "commission", 1)
            for sql in (
                "UPDATE entries SET amount=3",
                "DELETE FROM entries",
                "INSERT OR REPLACE INTO entries(id,amount) VALUES(1,2)",
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute(sql)

    async def test_webhook_sign_and_retry(self):
        await self.client.test()
        r = await self.client.http.get("events")
        for raw, clock in ((r.content + b" ", self.t), (r.content, self.t + 301)):
            with self.assertRaises(ValueError):
                verify(self.client.secret, raw, r.headers, clock)
        with self.assertRaises(config.Error):
            network.hook_host("https://127.0.0.1/hook")
        with db.connection(True) as c:
            c.execute("UPDATE partners SET hook='https://demo.invalid/hook'")
        with patch.object(hooks, "push", side_effect=[TimeoutError(), True]) as push:
            await hooks.tick()
            self.t += 11
            await hooks.tick()
            self.assertEqual(push.await_count, 2)
        self.assertIsNone(await self.client.next_event())

    async def test_category_and_campaign(self):
        self.assertEqual(network.manage(BUYER, "campaign", self.campaign)["id"], self.cid)
        for kwargs in (
            dict(url="javascript:alert(1)"),
            dict(price=13),
            dict(budget=20),
            dict(choices=["x", "X"]),
        ):
            with self.assertRaises(config.Error):
                network.manage(
                    BUYER,
                    "campaign",
                    self.campaign.model_copy(update={**kwargs, "nonce": "other-unique-nonce"}),
                )
        network.moderate(ADMIN, "category", network.Input(category="Игры", flag=False))
        self.assertIsNone(await self.client.ad(OTHER, "disabled-0001", consent=True))

    async def test_referral(self):
        ref = network.invite(BUYER)["code"]
        await self.ui(501, "/start ref_" + ref)
        await self.ui(501, "/start ref_" + ref)
        await self.ui(SELLER, "/start ref_" + ref)
        self.assertEqual(network.invite(BUYER)["count"], 1)

    async def test_video_upload(self):
        import hmac
        from urllib.parse import urlencode

        data = dict(auth_date=str(self.t), user=user(OTHER).model_dump_json(exclude_none=True))
        key = hmac.digest(b"WebAppData", self.tg.token.encode(), "sha256")
        msg = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        raw = urlencode({**data, "hash": hmac.digest(key, msg.encode(), "sha256").hex()})
        r = await self.client.http.post(
            "https://example.test/api/upload",
            headers={"X-Telegram-Init-Data": raw},
            files={
                "file": ("a.mp4", Path(__file__).with_name("sample.mp4").read_bytes(), "video/mp4")
            },
        )
        self.assertEqual(r.json()["kind"], "video")
        self.assertEqual(len(self.tg.sent("sendVideo", OTHER)), 1)

    async def test_signed_webhook_demo(self):
        from types import SimpleNamespace

        token = await self.open()
        self.t += 5
        network.answer(OTHER, token, 0)
        response = await self.client.http.get("events")
        with (
            patch.object(demo, "DB", db.DB.parent / "hooks.db"),
            patch.object(demo, "client", SimpleNamespace(secret=self.client.secret), create=True),
        ):
            demo.setup()
            demo.store("INSERT INTO requests VALUES(?,?,NULL)", response.json()["reference"], OTHER)
            headers = {k: v for k, v in response.headers.items() if k.startswith("x-admarket-")}
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=demo.demo), base_url="https://publisher.test"
            ) as publisher:
                for _ in range(2):
                    self.assertEqual(
                        (
                            await publisher.post("/hook", content=response.content, headers=headers)
                        ).status_code,
                        200,
                    )
                self.assertEqual(
                    (
                        await publisher.post(
                            "/hook", content=response.content + b" ", headers=headers
                        )
                    ).status_code,
                    403,
                )
                self.assertEqual(demo.balance(OTHER), 1)

    async def test_fees_and_rejection(self):
        token = await self.open()
        network.answer(OTHER, token, 0)
        await self.client.ack((await self.client.next_event())["id"])
        network.moderate(ADMIN, "adjudicate", network.Input(id=1, flag=False))
        self.assertEqual((await self.client.stats())["billed"], 0)
        self.assertFalse(db.read("SELECT * FROM entries"))
        self.t += 86401
        stars.configure(ADMIN, dict(network_fee_pct=20))
        token = await self.issue(ref="new-request-002")
        await network.show_task(AsyncMock(), OTHER, token)
        self.t += 4
        network.answer(OTHER, token, 0)
        # Both endpoints advance one day in this scenario, including signature validation.
        with patch("sdk.admarket.time") as clock:
            clock.time.return_value = self.t
            await self.client.ack((await self.client.next_event())["id"])
        self.assertEqual((await self.client.stats())["commission"], 10)
        self.t += 22 * 86400
        stars.configure(ADMIN, dict(rate=100))
        ton.convert(ADMIN, "testbatch", 90, 100, expense_nano=8)
        with db.connection() as c:
            t = ton.totals(c)
            self.assertEqual(
                (t["network_gap"], t["result_nano"], t["expected_balance"]), (0, -8, 0)
            )

    async def test_moderator_boundaries(self):
        os.environ["MODERATOR_IDS"] = str(OTHER)
        self.assertTrue(network.moderate(OTHER, "campaigns", network.Input()))
        self.assertFalse(api.dashboard(OTHER)["owner"])
        for section in ("referrals", "delivery", "notify", "category"):
            with self.assertRaises(config.Error):
                network.moderate(OTHER, section, network.Input())
        with self.assertRaises(config.Error):
            await api.admin("stats", api.Data(), OTHER)
        self.assertEqual(await api.admin("channels", api.Data(), OTHER), [])
