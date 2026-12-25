"""Cloud startup, health and state transfer with synthetic users and no Telegram traffic."""

import asyncio
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from aiogram.exceptions import TelegramConflictError
from aiogram.methods import GetUpdates

from app import api, bot, config, finance, monitor, network, stars, transfer
from app import database as db

from .support import BUYER, Case


class Cloud(Case):
    def cloud_env(self, **values):
        return patch.dict(
            os.environ,
            clear=True,
            ADMARKET_CLOUD="1",
            BOT_TOKEN=self.tg.token,
            ADMIN_IDS="123",
            RAILWAY_PUBLIC_DOMAIN="app.example.org",
            **values,
        )

    async def test_cloud_uses_only_environment(self):
        with self.cloud_env(PORT="39393"), patch.object(config, "load_dotenv") as load:
            self.assertEqual(config.load(), self.tg.token)
            self.assertEqual(config.data_dir(), Path("/data"))
            self.assertEqual(os.environ["MINI_APP_URL"], "https://app.example.org")
            self.assertEqual(config.port(), 39393)
            load.assert_not_called()
        with self.cloud_env(DATA_DIR="/data/main", MINI_APP_URL="https://ads.example.org"):
            config.load()
            self.assertEqual(config.data_dir(), Path("/data/main"))
            self.assertEqual(os.environ["MINI_APP_URL"], "https://ads.example.org")

    async def test_refuse_invalid_configuration(self):
        for value in ("0", "8000/tcp", "65536", "-1", ""):
            with self.cloud_env(PORT=value), self.assertRaises(config.Error):
                config.load()
        for value in ("/tmp/data", "/data/../etc", "temp", "/data2"):
            with self.cloud_env(DATA_DIR=value), self.assertRaises(config.Error):
                config.data_dir()
        for settings in (
            {"ENABLE_TON_SEND": "yes"},
            {"ENABLE_LIVE_STARS": "yes"},
            {"TON_KEY_FILE": "seed"},
            {"MINI_APP_URL": "http://unsafe"},
        ):
            with self.cloud_env(**settings), self.assertRaises(config.Error):
                config.load()
        with self.cloud_env(PAYMENT_MODE="production"), self.assertRaises(config.Error):
            await bot.run(config.load())

    def test_termux_default_and_data_dir(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(config.cloud())
            self.assertEqual(config.data_dir(), config.ROOT / "data")
            os.environ["DATA_DIR"] = self.tmp.name
            self.assertEqual(config.data_dir(), Path(self.tmp.name).resolve())
            self.assertEqual(config.port(), 8765)

    def test_local_env_path_is_shared_by_offline_commands(self):
        root = Path(self.tmp.name)
        with patch.dict(os.environ, {}, clear=True), patch.object(config, "ROOT", root):
            (root / ".env").write_text(f"DATA_DIR={root}/custom\n")
            self.assertEqual(config.data_dir(), root.resolve() / "custom")
            os.environ["DATA_DIR"] = str(root)
            self.assertEqual(config.data_dir(), root.resolve())

    async def test_missing_network_key_aborts_startup(self):
        with db.connection(True) as conn:
            conn.execute(
                """INSERT INTO partners(owner,handle,kind,category,reward,hook,challenge,
                          key_hash,created) VALUES(?,'test_bot','bot','news','x','','x','hash',0)""",
                (BUYER,),
            )
        with self.assertRaisesRegex(config.Error, "network.key"):
            await bot.run(self.tg.token)
        self.assertFalse((db.DB.parent / "network.key").exists())
        with self.assertRaisesRegex(config.Error, "network.key"):
            transfer.export(Path(self.tmp.name) / "invalid")

    async def test_require_existing_db_never_creates_one(self):
        missing = db.DB.with_name("lost.db")
        with patch.object(db, "DB", missing), self.cloud_env(REQUIRE_EXISTING_DB="yes"):
            with self.assertRaisesRegex(config.Error, "база не найдена"):
                await bot.run(config.load())
            self.assertFalse(missing.exists())

    async def test_health_readiness_and_stale_poll(self):
        stars.bind(self.tg.id)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app), base_url="https://test.invalid"
        ) as client:
            with patch.object(api.app.state, "ready", False):
                self.assertEqual((await client.get("/health")).status_code, 503)
                api.app.state.ready = True
                response = await client.get("/health")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"status": "ok"})
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual((await client.get("/api/me")).status_code, 403)
                with patch.object(monitor, "last_poll", self.t - 41):
                    self.assertEqual((await client.get("/health")).status_code, 503)
                missing = db.DB.with_name("missing.db")
                with patch.object(db, "DB", missing):
                    self.assertEqual((await client.get("/health")).status_code, 503)
                    self.assertFalse(missing.exists())

    async def test_lock_excludes_bot_and_exporter(self):
        with db.exclusive():
            with self.assertRaises(config.Error), db.exclusive():
                self.fail("duplicate lock")
            with self.assertRaises(config.Error):
                transfer.export(db.DB.parent / "copy")
        with db.exclusive():
            self.assertTrue(db.DB.exists())

    async def test_offline_snapshot_reopens_without_credentials(self):
        dst = Path(self.tmp.name) / "transfer"
        secret = network.secret("test")
        (db.DB.parent / "runtime.env").write_text("EXTRA=test")
        stars.bind(self.tg.id)
        with db.connection(True) as conn:
            db.notify(conn, BUYER, "queued")
            conn.execute("INSERT INTO bookings VALUES(1,1,1,2)")
        transfer.export(dst)
        self.assertEqual({p.name for p in dst.iterdir()}, {"network.key", "admarket.db"})
        self.assertEqual((dst / "network.key").stat().st_mode & 0o777, 0o600)
        self.assertEqual((dst / "admarket.db").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(config.Error):
            transfer.export(dst)
        with patch.object(db, "DB", dst / "admarket.db"):
            db.init_db()
            self.assertEqual(network.secret("test"), secret)
            self.assertTrue(db.healthy())
            self.assertTrue(db.read("SELECT 1 FROM outbox WHERE body='queued'"))
            self.assertTrue(db.read("SELECT 1 FROM bookings WHERE oid=1"))
            self.assertEqual(db.backup().parent, dst / "backups")

    async def test_snapshot_without_key_and_invalid_key(self):
        target = Path(self.tmp.name) / "copy"
        transfer.export(target)
        self.assertEqual(len(list(target.iterdir())), 1)
        with closing(sqlite3.connect(target / "admarket.db")) as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        (db.DB.parent / "network.key").write_bytes(b"bad")
        other = target.with_name("copy2")
        with self.assertRaises(config.Error):
            transfer.export(other)
        self.assertFalse(other.exists())

    async def test_stop_during_startup(self):
        stop = asyncio.get_running_loop().create_future()
        starting = asyncio.Event()

        async def offline(*args):
            starting.set()
            await asyncio.sleep(90)

        with patch.object(bot, "connect", offline), patch.object(bot, "supervise") as workers:
            task = asyncio.create_task(bot.run(self.tg.token, stop))
            await asyncio.wait_for(starting.wait(), 2)
            stop.set_result(None)
            await asyncio.wait_for(task, 2)
            workers.assert_not_called()

    async def test_conflicting_poll_stops_workers(self):
        stop = asyncio.get_running_loop().create_future()
        method = GetUpdates()
        conflict = TelegramConflictError(method=method, message="conflict")
        with self.assertRaises(TelegramConflictError):
            await bot.polling_status(AsyncMock(side_effect=conflict), self.tg, method, stop=stop)
        self.assertIsInstance(stop.result(), config.Error)

    async def test_stop_drains_current_job_once(self):
        stop = asyncio.get_running_loop().create_future()
        calls = []

        async def action():
            stop.set_result(None)
            await asyncio.sleep(0.01)
            calls.append(1)

        await asyncio.wait_for(bot.periodic(stop, action, 3600), 1)
        self.assertEqual(calls, [1])

    async def test_http_failure_prevents_jobs(self):
        stop = asyncio.get_running_loop().create_future()
        with (
            patch.object(bot.LocalServer, "serve", side_effect=config.Error("port")),
            patch.object(bot.dp, "start_polling") as poll,
        ):
            with self.assertRaisesRegex(config.Error, "port"):
                await bot.supervise(self.tg, None, "https://test.invalid", stop)
            poll.assert_not_called()
        self.assertFalse(api.app.state.ready)

    async def test_default_commission_unchanged(self):
        self.assertEqual(finance.parts(100), (90, 10))
        with db.connection() as conn:
            self.assertEqual(stars.options(conn)["network_fee_pct"], 10)
