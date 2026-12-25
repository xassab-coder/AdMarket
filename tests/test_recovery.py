import os
from pathlib import Path
from unittest.mock import patch

from app import config, maintenance, setup, stars
from app import database as db

from .support import ADMIN, BUYER, Case


class Recovery(Case):
    async def test_restore_guard(self):
        before = db.backup()
        stars.configure(ADMIN, {"rate": 100})
        previous = maintenance.restore(before)
        self.assertTrue(previous.exists())
        db.init_db()
        with db.connection(True) as c:
            self.assertEqual(stars.options(c)["rate"], 0)
            self.assertEqual(stars.options(c)["paused"], 1)
            stars.post(c, "simulator", BUYER, "received", 10)
        with self.assertRaises(config.Error):
            maintenance.restore(before)
        self.assertEqual(db.read("SELECT amount FROM entries")[0][0], 10)

    async def test_env_preserved(self):
        old = Path(self.tmp.name) / "old"
        new = Path(self.tmp.name) / "new"
        old.mkdir()
        new.mkdir()
        raw = b"# local\nPORT=8765\nEXTRA=test\n"
        (old / ".env").write_bytes(raw)
        with patch.object(setup, "ROOT", new):
            setup.configure(old)
            (old / ".env").write_bytes(b"PORT=9999")
            setup.configure(old)
        self.assertEqual((new / ".env").read_bytes(), raw)

    async def test_bind_guard(self):
        stars.bind(123456)
        snapshot = db.backup()
        with db.connection(True) as c:
            c.execute("UPDATE deployment SET bot_id=654321")
        with self.assertRaises(config.Error):
            maintenance.restore(snapshot)
        self.assertEqual(db.read("SELECT bot_id FROM deployment")[0][0], 654321)

    async def test_testnet_guard(self):
        os.environ["PAYMENT_MODE"] = "telegram-test"
        stars.bind(123456)
        with self.assertRaises(config.Error):
            stars.simulate(BUYER, 1)
        with self.assertRaises(config.Error):
            stars.configure(ADMIN, {"sim_balance": 100})
