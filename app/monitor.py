"""Наблюдения Telegram. Отсутствие публичного снимка не доказывает удаление."""

import asyncio
import logging

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from . import analytics, creative, finance
from .channels import verify
from .config import Error, can_publish
from .database import connection, notify_admins, now, one, read

last_poll = 0


def poll_ok():
    global last_poll
    last_poll = now()


def event(m, edited=False):
    dt = m.edit_date if edited else m.date
    if not dt:
        return
    with connection(True) as db:
        if one(
            db,
            "SELECT 1 FROM orders WHERE channel_id=? AND status IN ('sending','live','closing')",
            m.chat.id,
        ):
            db.execute(
                "INSERT OR IGNORE INTO events VALUES(?,?,?,?,?)",
                (
                    m.chat.id,
                    m.message_id,
                    dt if isinstance(dt, int) else int(dt.timestamp()),
                    int(edited),
                    creative.fingerprint(m) if edited else "",
                ),
            )


def evidence(db, o):
    ts, mid, cid = o["published"], o["mid"], o["channel_id"]
    if one(
        db,
        """SELECT 1 FROM events WHERE cid=? AND edited=1 AND mid=? AND ts>=? AND ts<?
                  AND fingerprint!=?""",
        cid,
        mid,
        ts,
        ts + o["duration"],
        o["fingerprint"],
    ):
        return "Изменено содержимое рекламы"
    if one(
        db,
        """SELECT 1 FROM events WHERE cid=? AND edited=0 AND mid>? AND ts>=? AND ts<?""",
        cid,
        mid,
        ts,
        ts + o["top"],
    ):
        return "Новая публикация в период топа"


async def snapshot(session, o):
    p = await analytics.page(session, o["username"])
    if p and o["mid"] not in p.ids and now() >= o["published"] + o["top"]:
        # Older posts can fall out of the public feed.
        p = await analytics.page(session, o["username"], o["mid"] + 1)
    return p.ids if p else None


def observe(db, o, ids):
    ts = now()
    elapsed = ts - o["published"]
    fast = o["top"] == 60
    in_top = elapsed < o["top"]
    if ids and o["mid"] in ids:
        if in_top and max(ids) > o["mid"]:
            finance.freeze(db, o["id"], "В период топа виден более новый пост", True)
            return
        interval = (8 if fast else 45) if in_top else (15 if fast else 240)
        gap = ts - last_poll > 40 or ts - o["last_ok"] > (
            45 if fast else 900 if not in_top else 180
        )
        due = min(ts + interval, o["published"] + o["duration"])
        if in_top and elapsed < o["top"] - 5:
            due = min(due, o["published"] + o["top"] - 5)
        db.execute(
            """UPDATE orders SET last_ok=?,last_top=CASE WHEN ? THEN ? ELSE last_top END,
            gap=max(gap,?),failures=0,next_try=? WHERE id=?""",
            (ts, in_top, ts, int(gap), due, o["id"]),
        )
    else:
        if o["failures"] == 4:
            notify_admins(
                db,
                f"Заказ №{o['id']} · пост не виден при повторных проверках. Наблюдение продолжается.",
                o["id"],
            )
        wait = min(20 if fast else 90, 2 ** min(7, o["failures"] + 2))
        db.execute(
            "UPDATE orders SET next_try=?,failures=failures+1 WHERE id=?",
            (min(ts + wait, o["published"] + o["duration"]), o["id"]),
        )


def enough(o):
    fast = o["top"] == 60
    return (
        not o["gap"]
        and o["last_top"]
        and o["last_top"] >= o["published"] + o["top"] - (30 if fast else 100)
        and now() - o["last_ok"] <= (45 if fast else 900)
        and abs(o["published"] - o["scheduled"]) <= (20 if fast else 120)
    )


def flag(db, o, why):
    if o["status"] == "live":
        finance.freeze(db, o["id"], why)
    else:
        notify_admins(db, f"№{o['id']} · {why}", o["id"])


async def finish(bot, o):
    oid, cid = o["id"], o["channel_id"]
    if not can_publish(cid):
        with connection(True) as db:
            if o["status"] == "live":
                finance.freeze(db, oid, "Нет разрешения на удаление. Проверьте канал вручную.")
            db.execute("UPDATE orders SET next_try=? WHERE id=?", (now() + 3600, oid))
        return
    # Successful deleteMessage at expiry is a final independent presence signal.
    reason = None
    if o["status"] == "live":
        try:
            chat = await verify(bot, cid, o["seller_id"])
            if chat.username.lower() != o["username"].lower():
                reason = "Изменилась ссылка канала"
        except (Error, TelegramForbiddenError, TelegramBadRequest):
            reason = "Не подтверждены права на канал"
        except Exception as exc:
            logging.warning("Итоговая проверка %s (%s)", oid, type(exc).__name__)
            if o["cleanup_tries"] < 3:
                with connection(True) as db:
                    db.execute(
                        "UPDATE orders SET cleanup_tries=cleanup_tries+1,next_try=? WHERE id=?",
                        (now() + 5, oid),
                    )
                return
            reason = "Не удалось проверить права"
    with connection(True) as db:
        if not db.execute(
            """UPDATE orders SET cleanup='deleting', next_try=? WHERE id=? AND cleanup IN ('pending','unknown')
              AND published+duration<=? AND next_try<=?""",
            (now() + 180, oid, now(), now()),
        ).rowcount:
            return
    try:
        result = await bot.delete_message(cid, o["mid"])
        if not result:
            raise Error("Не подтверждено удаление.")
    except Exception as exc:
        missing = (
            isinstance(exc, TelegramBadRequest)
            and "message to delete not found" in exc.message.lower()
        )
        terminal = missing or now() >= o["published"] + 47 * 3600
        delay = (
            exc.retry_after
            if isinstance(exc, TelegramRetryAfter)
            else min(600, 5 * 2 ** min(7, o["cleanup_tries"]))
        )
        with connection(True) as db:
            current = one(db, "SELECT * FROM orders WHERE id=?", oid)
            db.execute(
                "UPDATE orders SET cleanup_tries=cleanup_tries+1,cleanup=?,next_try=? WHERE id=?",
                ("manual" if terminal else "unknown", now() + delay, oid),
            )
            if (
                terminal
                or current["cleanup_tries"] == 2
                or (current["status"] == "live" and current["cleanup_tries"] > 2)
            ):
                flag(
                    db,
                    current,
                    "Возможное досрочное удаление. Telegram не нашёл пост"
                    if missing
                    else "Удаление не подтверждено. Проверьте права и пост",
                )
        logging.warning("Не удалось удалить пост %s (%s)", oid, type(exc).__name__)
        return
    with connection(True) as db:
        current = one(db, "SELECT * FROM orders WHERE id=?", oid)
        db.execute("UPDATE orders SET cleanup='done' WHERE id=?", (oid,))
        if current["status"] != "live":
            return
        issue = evidence(db, current)
        if issue:
            finance.freeze(db, oid, issue, True)
        elif reason or not enough(current):
            finance.freeze(db, oid, reason or "Недостаточно наблюдений за размещением")
        else:
            db.execute(
                "UPDATE orders SET status='closing',next_try=? WHERE id=?",
                (now() + (10 if o["top"] == 60 else 60), oid),
            )


async def check(bot, session, o):
    oid = o["id"]
    with connection(True) as db:
        o = one(db, "SELECT * FROM orders WHERE id=?", oid)
        if o["status"] in ("live", "closing"):
            issue = evidence(db, o)
            if issue:
                finance.freeze(db, oid, issue, True)
                return
            if o["status"] == "closing":
                if now() >= o["next_try"]:
                    if now() - last_poll > 40:
                        if now() - o["next_try"] > 120:
                            finance.freeze(db, oid, "Нет связи с потоком событий Telegram")
                        return
                    finance.close(db, oid, "paid", "Размещение завершено, пост удалён")
                return
        if o["next_try"] > now():
            return
    if now() >= o["published"] + o["duration"]:
        await finish(bot, o)
    elif o["status"] == "live":
        ids = await snapshot(session, o)
        if o["stage"] and ids and o["mid"] in ids:
            try:
                current_chat = await verify(bot, o["channel_id"], o["seller_id"])
                if current_chat.username.lower() != o["username"].lower():
                    ids = None
            except (Error, TelegramForbiddenError, TelegramBadRequest):
                with connection(True) as db:
                    if one(db, "SELECT 1 FROM orders WHERE id=? AND status='live'", oid):
                        finance.freeze(db, oid, "Требуется проверка прав канала")
                return
            except Exception as exc:
                logging.warning("Не удалось проверить канал %s (%s)", oid, type(exc).__name__)
                ids = None
        if ids and o["mid"] in ids and max(ids) > o["mid"] and now() < o["published"] + o["top"]:
            # An old username can be reassigned to another channel.
            try:
                chat = await bot.get_chat(o["channel_id"])
                if (chat.username or "").lower() != o["username"].lower():
                    ids = None
            except Exception as exc:
                logging.warning("Проверка имени канала %s (%s)", oid, type(exc).__name__)
                ids = None
        with connection(True) as db:
            current = one(db, "SELECT * FROM orders WHERE id=? AND status='live'", oid)
            if current:
                observe(db, current, ids)


async def tick(bot, session):
    with connection(True) as db:
        db.execute(
            "UPDATE orders SET cleanup='unknown' WHERE cleanup='deleting' AND next_try<=?", (now(),)
        )
    jobs = read(
        """SELECT * FROM orders WHERE (status IN ('live','closing') OR
        (cleanup IN ('pending','unknown') AND published+duration<=?)) AND next_try<=?
        ORDER BY next_try LIMIT 32""",
        now(),
        now(),
    )

    async def run(o):
        try:
            await check(bot, session, o)
        except Exception as exc:
            logging.error("Мониторинг №%s (%s)", o["id"], type(exc).__name__)

    await asyncio.gather(*(run(o) for o in jobs))
