import fcntl
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .config import Error, admins, cloud, data_dir, require

DB = data_dir() / "admarket.db"


@contextmanager
def exclusive():
    """Keep the same lock inode throughout startup, operation and shutdown."""
    # All cloud subdirectories share the mount's lock, even during a path change.
    folder = Path("/data") if cloud() else DB.parent
    if not cloud():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (folder / "bot.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Error("Бот уже запущен или идёт обслуживание базы.") from None
        yield


def healthy():
    # A missing volume must never cause a probe to create an empty SQLite file.
    try:
        with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
            return db.execute("SELECT 1 FROM deployment WHERE id=1").fetchone() is not None
    except (OSError, sqlite3.Error):
        return False


def now():
    return int(time.time())


@contextmanager
def connection(write=False):
    # ponytail: one process, one writer. Move to row locks in PostgreSQL for multiple workers.
    with closing(sqlite3.connect(DB, timeout=3, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.create_function("fold", 1, str.casefold, deterministic=True)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA recursive_triggers=ON")
        with db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db


def one(db, sql, *args):
    return db.execute(sql, args).fetchone()


def read(sql, *args):
    with connection() as db:
        return db.execute(sql, args).fetchall()


def backup(manual=True):
    require(DB.is_file(), "База ещё не создана.")
    folder = DB.parent / "backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    name = ("manual-" if manual else "auto-") + datetime.now(timezone.utc).strftime(
        "%Y%m%d-%H%M%S-%f"
    )
    temp = folder / (name + ".tmp")
    with connection() as db, closing(sqlite3.connect(temp)) as dest:
        db.backup(dest, pages=128)
        require(
            dest.execute("PRAGMA quick_check").fetchone()[0] == "ok",
            "Копия не прошла проверку.",
        )
    result = temp.with_suffix(".db")
    temp.chmod(0o600)
    temp.replace(result)
    if not manual:
        for old in sorted(folder.glob("auto-*.db"))[:-7]:
            old.unlink()
    return result


def init_db():
    init_legacy()
    with connection(True) as db:
        if one(db, "PRAGMA user_version")[0] == 1:
            for sql in Path(__file__).with_name("mini.sql").read_text().split(";"):
                if sql.strip():
                    db.execute(sql)
            db.execute("PRAGMA user_version=2")
        if one(db, "PRAGMA user_version")[0] == 2:
            from .channels import CATEGORIES

            for sql in Path(__file__).with_name("network.sql").read_text().split(";"):
                if sql.strip():
                    db.execute(sql)
            db.executemany("INSERT INTO categories(name) VALUES(?)", ((c,) for c in CATEGORIES))
            for table in ("entries", "ledger", "admin_actions", "order_events"):
                for op in ("UPDATE", "DELETE"):
                    db.execute(f"""CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                    BEGIN SELECT RAISE(ABORT,'immutable journal'); END""")
            db.execute("PRAGMA user_version=3")
        require(
            one(db, "PRAGMA quick_check")[0] == "ok" and not one(db, "PRAGMA foreign_key_check"),
            "Проверка базы не пройдена.",
        )


def init_legacy():
    from .finance import migrate, start_balance

    DB.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    existing = DB.exists() and DB.stat().st_size > 0
    with connection() as db:
        version = one(db, "PRAGMA user_version")[0]
        require(version <= 3, "База от более новой версии. Обновление остановлено.")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if version >= 2:
            require(
                {"wallets", "payments", "entries", "settings", "deployment", "earnings"} <= tables,
                "Неизвестная структура базы Mini App.",
            )
        if version == 3:
            require(
                {"partners", "sessions", "campaigns", "webhooks"} <= tables,
                "Отсутствуют таблицы рекламной сети.",
            )
        if version:
            require(
                {"ledger", "orders", "users", "outbox"} <= tables,
                "Структура базы не соответствует AdMarket 1.0.",
            )
        if existing and version < 3:
            require(not tables or "users" in tables, "Неизвестная база. Изменения не внесены.")
            backup()
        db.execute("PRAGMA journal_mode=WAL")
    if version:
        return
    with connection(True) as db:
        for sql in Path(__file__).with_name("schema.sql").read_text().split(";"):
            if sql.strip():
                db.execute(sql)
        fields = {
            "channels": [
                "paused INTEGER DEFAULT 0",
                "checked INTEGER DEFAULT 0",
                "healthy INTEGER DEFAULT 1",
            ],
            "ad_requests": ["creative TEXT"],
            "orders": [
                "creative TEXT",
                "nonce TEXT",
                "scheduled INTEGER",
                "top INTEGER DEFAULT 3600",
                "duration INTEGER DEFAULT 86400",
                "mid INTEGER",
                "published INTEGER",
                "username TEXT",
                "fingerprint TEXT",
                "last_ok INTEGER",
                "last_top INTEGER",
                "gap INTEGER DEFAULT 0",
                "next_try INTEGER DEFAULT 0",
                "failures INTEGER DEFAULT 0",
                "reason TEXT",
                "cleanup TEXT",
                "legacy INTEGER DEFAULT 0",
                "legacy_status TEXT",
                "cleanup_tries INTEGER DEFAULT 0",
                "attempt INTEGER",
            ],
        }
        for table, columns in fields.items():
            present = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
            for column in columns:
                if column.split()[0] not in present:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        db.execute("CREATE UNIQUE INDEX order_nonce ON orders(buyer_id,nonce)")
        db.execute("CREATE INDEX deadlines ON orders(status,scheduled,next_try)")
        if existing:
            # v0.17 stored only these two fields in whole rubles.
            db.execute("UPDATE ad_requests SET budget=budget*100")
            db.execute("UPDATE ad_offers SET price=price*100")
            for r in db.execute("SELECT telegram_id FROM users"):
                start_balance(db, r[0])
            db.execute("""INSERT INTO admin_actions(actor,target,action,ts)
              SELECT admin_id,chat_id,decision,CAST(strftime('%s',created_at) AS INTEGER)
              FROM moderation_log""")
            migrate(db)
        db.execute("PRAGMA user_version=1")


def register(user):
    from .finance import start_balance

    with connection(True) as db:
        allowed(db, user.id)
        db.execute(
            """INSERT INTO users (telegram_id,first_name,username) VALUES(?,?,?)
            ON CONFLICT(telegram_id) DO UPDATE SET first_name=excluded.first_name,username=excluded.username
            WHERE first_name!=excluded.first_name OR username IS NOT excluded.username""",
            (user.id, user.first_name, user.username),
        )
        if not os.getenv("MINI_APP_URL"):
            start_balance(db, user.id)


def allowed(db, *uids):
    for uid in uids:
        require(not one(db, "SELECT 1 FROM retired WHERE uid=?", uid), "Аккаунт удалён.")
        require(
            not one(db, "SELECT 1 FROM blocked_users WHERE uid=?", uid),
            "Аккаунт заблокирован.",
        )


def notify(db, uid, text, oid=None, kind=None):
    if text:
        db.execute("INSERT INTO notifications(uid,body,ts) VALUES(?,?,?)", (uid, text, now()))
    if kind == "reminder" and not one(
        db, "SELECT 1 FROM users WHERE telegram_id=? AND alerts=1", uid
    ):
        return
    db.execute("INSERT INTO outbox(uid,body,oid,kind) VALUES(?,?,?,?)", (uid, text, oid, kind))


def notify_admins(db, text, oid=None):
    for uid in admins():
        notify(db, uid, text, oid)


def audit(db, uid, target, action):
    db.execute(
        "INSERT INTO admin_actions(actor,target,action,ts) VALUES(?,?,?,?)",
        (uid, target, action, now()),
    )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(backup())
    except (Error, OSError, sqlite3.Error) as exc:
        raise SystemExit(str(exc)) from None
