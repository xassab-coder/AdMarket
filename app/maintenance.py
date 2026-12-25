"""Offline recovery and test settings. Never execute the supplied .env as shell code."""

import argparse
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values

from . import database as db
from .config import Error, require


def restore(source):
    target = db.DB
    require(
        source.is_file() and target.is_file() and source.resolve() != target.resolve(),
        "Укажите другую существующую копию SQLite.",
    )
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        require(
            src.execute("PRAGMA quick_check").fetchone()[0] == "ok"
            and src.execute("PRAGMA user_version").fetchone()[0] == 3
            and not src.execute("PRAGMA foreign_key_check").fetchone(),
            "Нужна исправная копия схемы 3.",
        )
        require(
            src.execute("SELECT mode,bot_id FROM deployment").fetchall()
            == [tuple(r) for r in db.read("SELECT mode,bot_id FROM deployment")],
            "Другая привязка бота или режима.",
        )
        # Restoring a pre-broadcast state can duplicate payments or publications.
        for table in (
            "entries",
            "order_events",
            "ledger",
            "orders",
            "payments",
            "refunds",
            "unmatched_refunds",
            "earnings",
            "conversions",
            "withdrawals",
            "wallets",
            "sessions",
            "webhooks",
            "outbox",
            "retired",
            "blocked_users",
        ):
            with db.connection() as live:
                saved = src.execute(f"SELECT * FROM {table} ORDER BY rowid")
                for row in live.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                    require(
                        tuple(row) == saved.fetchone(),
                        "После снимка изменились операции. Нужна ручная сверка.",
                    )
                require(saved.fetchone() is None, "Копия содержит другой набор операций.")
        require(
            not db.read("""SELECT 1 FROM orders WHERE status IN
           ('sending','accepted','live','closing','waiting','pending') OR cleanup IN ('pending','deleting','unknown')""")
            and not db.read("SELECT 1 FROM withdrawals WHERE state!='done'")
            and not db.read("SELECT 1 FROM refunds WHERE state!='done'"),
            "Сначала завершите заказы, возвраты и выплаты.",
        )
        previous = db.backup()
        with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
            path = Path(tmp) / "restored.db"
            with closing(sqlite3.connect(path)) as dest:
                src.backup(dest)
                require(dest.execute("PRAGMA quick_check").fetchone()[0] == "ok")
                dest.execute("UPDATE partners SET key_hash=NULL")
                dest.execute("INSERT OR REPLACE INTO settings VALUES('payout_stop',1)")
                dest.execute("INSERT OR REPLACE INTO settings VALUES('paused',1)")
                dest.commit()
                dest.execute("PRAGMA journal_mode=DELETE")
            with db.connection() as live:
                require(live.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0)
                require(live.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete")
            path.chmod(0o600)
            path.replace(target)
    return previous


def change_settings(path, args):
    values = dotenv_values(path, interpolate=False) if path.exists() else {}
    if args.url:
        require(re.fullmatch(r"https://[A-Za-z0-9.-]+", args.url), "Нужен HTTPS-адрес без пути.")
        values["MINI_APP_URL"] = args.url
    if args.test_channel:
        require(
            re.fullmatch(r"-100[0-9]{5,13}", args.test_channel) and args.format,
            "Укажите числовой ID отдельного тестового канала и --format 1/5 или 1/24.",
        )
        values.update(
            TEST_CHANNEL_ID=args.test_channel,
            TEST_FAST_REVIEW=str(int(args.format == "1/5")),
            ALLOW_TEST_POSTS="yes",
        )
    if args.extra:
        require(
            all(re.fullmatch(r"-100[0-9]{5,13}", x) for x in args.extra),
            "Нужны числовые ID тестовых каналов.",
        )
        require(args.test_channel, "Укажите основной тестовый канал.")
        values["EXTRA_TEST_CHANNELS"] = ",".join(args.extra)
    elif args.test_channel:
        values["EXTRA_TEST_CHANNELS"] = ""
    if args.disable:
        values["ALLOW_TEST_POSTS"] = "no"
    if args.hook_host:
        require(re.fullmatch(r"[a-zA-Z0-9.-]+", args.hook_host), "Нужен домен без пути.")
        values["WEBHOOK_HOSTS"] = args.hook_host
    require(all(v is not None and not any(x in v for x in "\n\r'\\") for v in values.values()))
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        for k, v in values.items():
            f.write(f"{k}='{v}'\n")
    Path(f.name).replace(path)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--restore", type=Path)
    parser.add_argument("--url")
    parser.add_argument("--test-channel")
    parser.add_argument("--format", choices=["1/5", "1/24"])
    parser.add_argument("--extra", action="append")
    parser.add_argument("--disable", action="store_true")
    parser.add_argument("--hook-host")
    args = parser.parse_args()
    folder = db.DB.parent
    with db.exclusive():
        if args.restore:
            print("Восстановлено. Прежняя база сохранена в", restore(args.restore))
            print("Продажи и выплаты остановлены. Выпустите новые ключи площадок.")
        else:
            change_settings(folder / "runtime.env", args)
            print("Настройки сохранены в data/runtime.env. Файл .env не изменялся.")


if __name__ == "__main__":
    try:
        main()
    except (Error, sqlite3.Error) as e:
        raise SystemExit(str(e)) from None
