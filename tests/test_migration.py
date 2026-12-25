import fcntl
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from app import database as db
from app import finance
from app.config import Error

from .support import ADMIN, BUYER, CID, SELLER, Case


class Migration(Case):
    def old_db(self):
        db.DB = db.DB.with_name("old.db")
        with db.connection(True) as conn:
            conn.executescript(Path(__file__).with_name("v017.sql").read_text())
            conn.executemany(
                "INSERT INTO users(telegram_id,first_name) VALUES(?,'Иван')",
                [(BUYER,), (SELLER,)],
            )
            conn.execute(
                "INSERT INTO channels(chat_id,owner_id,title,username,subscribers,category,price_kopecks,status) VALUES(?,?,'Канал','test',100,'Игры',12000,'approved')",
                (CID, SELLER),
            )
            conn.execute(
                "INSERT INTO ad_requests(buyer_id,description,category,budget) VALUES(?,'Реклама','Юмор',150)",
                (BUYER,),
            )
            conn.execute(
                "INSERT INTO ad_offers(request_id,channel_id,seller_id,price) VALUES(1,?,?,120)",
                (CID, SELLER),
            )
            for oid in range(1, 5):
                conn.execute(
                    "INSERT INTO orders(id,buyer_id,seller_id,channel_id,price,material,status) VALUES(?,?,?,?,12000,'Материал','accepted')",
                    (oid, BUYER, SELLER, CID),
                )
                if oid < 4:
                    conn.execute(
                        "INSERT INTO order_plans VALUES(?,?,'reserved')",
                        (oid, db.now()),
                    )
                    conn.execute(
                        "INSERT INTO publications VALUES(?,'published',?,?,NULL)",
                        (oid, oid + 50, db.now() - 90000),
                    )
            conn.execute("INSERT INTO settlements VALUES(1,'ok',?,10800,1200,0,1,1)", (SELLER,))
            conn.execute("INSERT INTO settlements VALUES(2,'refund',?,0,0,0,1,0)", (SELLER,))

    async def test_upgrade_v017(self):
        self.old_db()
        db.init_db()
        db.init_db()
        self.assertEqual(self.wallet()[1], 12000)
        self.assertEqual(self.wallet(SELLER)[2], 10800)
        self.assertEqual(self.wallet(0)[0], 1200)
        self.assertEqual(
            [r[0] for r in db.read("SELECT status FROM orders ORDER BY id")],
            ["paid", "refund", "review", "archived"],
        )
        self.assertEqual(db.read("SELECT budget FROM ad_requests")[0][0], 15000)
        self.assertEqual(db.read("SELECT price FROM ad_offers")[0][0], 12000)
        finance.resolve(ADMIN, 3, False)
        self.assertEqual(self.wallet()[1], 0)
        old = list((db.DB.parent / "backups").glob("manual-*.db"))
        self.assertEqual(len(old), 1)
        with closing(sqlite3.connect(old[0])) as backup:
            self.assertEqual(backup.execute("SELECT price FROM ad_offers").fetchone()[0], 120)
            self.assertEqual(backup.execute("PRAGMA quick_check").fetchone()[0], "ok")

    async def test_failed_upgrade_rolls_back(self):
        self.old_db()
        with db.connection(True) as conn:
            conn.execute("UPDATE settlements SET fee=0 WHERE decision='ok'")
        with self.assertRaises(Error):
            db.init_db()
        self.assertEqual(db.read("SELECT budget FROM ad_requests")[0][0], 150)
        self.assertEqual(db.read("PRAGMA user_version")[0][0], 0)

    async def test_rotation(self):
        for _ in range(9):
            db.backup(False)
        self.assertEqual(len(list((db.DB.parent / "backups").glob("auto-*.db"))), 7)
        with closing(sqlite3.connect(db.backup())) as backup:
            self.assertEqual(backup.execute("SELECT count(*) FROM users").fetchone()[0], 4)

    async def test_import_copy_not_overwrite(self):
        from app.setup import import_database

        self.old_db()
        source = db.DB
        db.DB = source.parent / "clean" / "admarket.db"
        db.DB.parent.mkdir()
        with (db.DB.parent / "bot.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(Error):
                import_database(source)
            self.assertFalse(db.DB.exists())
        # Android builds of Python can omit os.link entirely.
        link = getattr(os, "link", None)
        if link is not None:
            del os.link
        try:
            import_database(source)
        finally:
            if link is not None:
                os.link = link
        self.assertEqual(db.DB.stat().st_mode & 0o777, 0o600)
        db.init_db()
        self.assertEqual(db.read("SELECT legacy_status FROM orders WHERE id=4")[0][0], "accepted")
        with self.assertRaises(Error):
            import_database(source)
        with closing(sqlite3.connect(source)) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT price FROM ad_offers").fetchone()[0], 120)
