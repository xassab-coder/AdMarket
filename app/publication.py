import asyncio
import logging

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from . import creative, finance
from .channels import verify
from .config import Error, can_publish, fast_channel
from .database import connection, now, one, read
from .orders import conflict


def recover():
    with connection(True) as db:
        for row in db.execute("SELECT id FROM orders WHERE status='sending'").fetchall():
            finance.freeze(
                db,
                row[0],
                "Перезапуск во время отправки. Проверьте канал и удаление вручную",
            )
        db.execute("UPDATE orders SET cleanup='unknown',next_try=0 WHERE cleanup='deleting'")


def eligible(db, o):
    if not can_publish(o["channel_id"]):
        return False
    if o["stage"]:
        from .stars import mode

        if o["mode"] != mode() or o["stage"] != "SCHEDULED":
            return False
    return one(
        db,
        """SELECT 1 FROM channels WHERE chat_id=? AND owner_id=? AND status='approved'
        AND NOT EXISTS(SELECT 1 FROM blocked_users WHERE uid IN (?,?))""",
        o["channel_id"],
        o["seller_id"],
        o["seller_id"],
        o["buyer_id"],
    ) and (
        (o["top"] == 3600 and o["duration"] == 86400)
        or (o["top"] == 60 and o["duration"] == 300 and o["channel_id"] == fast_channel())
    )


def retry(db, o, exc):
    delay = (
        exc.retry_after
        if isinstance(exc, TelegramRetryAfter)
        else min(30, 2 ** min(5, o["failures"] + 1))
    )
    db.execute(
        """UPDATE orders SET status='accepted',attempt=NULL,next_try=?,failures=failures+1
        WHERE id=? AND status IN ('accepted','sending')""",
        (now() + delay, o["id"]),
    )


async def publish(bot, o):
    oid, cid = o["id"], o["channel_id"]
    from .stars import options

    with connection(True) as db:
        late = options(db)["fast_late" if o["top"] == 60 else "late"]
        current = one(
            db,
            "SELECT * FROM orders WHERE id=? AND status='accepted' AND scheduled<=?",
            oid,
            now(),
        )
        if not current:
            return
        if not eligible(db, o) or now() > o["scheduled"] + late:
            finance.close(db, oid, "refund", "Время пропущено или публикация запрещена")
            return
        if current["next_try"] > now():
            return
    try:
        chat = await verify(bot, cid, o["seller_id"])
        if o["stage"] and chat.username.lower() != o["username"].lower():
            raise Error("Изменился адрес канала.")
    except (TelegramBadRequest, TelegramForbiddenError, Error):
        with connection(True) as db:
            if one(db, "SELECT 1 FROM orders WHERE id=? AND status='accepted'", oid):
                finance.close(db, oid, "refund", "Не подтверждены права на публикацию и удаление")
        return
    except Exception as exc:
        logging.warning("Проверка канала заказа %s (%s)", oid, type(exc).__name__)
        with connection(True) as db:
            if one(db, "SELECT 1 FROM orders WHERE id=? AND status='accepted'", oid):
                retry(db, o, exc)
        return
    with connection(True) as db:
        if not one(
            db,
            "SELECT 1 FROM orders WHERE id=? AND status='accepted' AND next_try<=?",
            oid,
            now(),
        ):
            return
        if not eligible(db, o) or now() > o["scheduled"] + late:
            finance.close(db, oid, "refund", "Время пропущено или канал недоступен")
            return
        if conflict(db, cid, now(), 1, oid):
            db.execute("UPDATE orders SET next_try=? WHERE id=?", (now() + 2, oid))
            return
        db.execute(
            "UPDATE orders SET status='sending',attempt=?,username=? WHERE id=?",
            (now(), chat.username, oid),
        )
    # No retries after an ambiguous send. Bot API has no idempotency key.
    try:
        msg = await creative.send(bot, cid, o["creative"], o["material"])
        if msg.message_id <= 0:
            raise Error("Telegram отложил отправку.")
        ts = int(msg.date.timestamp())
        digest = creative.fingerprint(msg)
    except TelegramRetryAfter as exc:
        with connection(True) as db:
            retry(db, o, exc)
    except (TelegramForbiddenError, TelegramBadRequest):
        with connection(True) as db:
            finance.close(db, oid, "refund", "Telegram отклонил публикацию")
    except Exception as exc:
        logging.warning("Неопределённая отправка %s (%s)", oid, type(exc).__name__)
        with connection(True) as db:
            finance.freeze(db, oid, "Нет подтверждения отправки. Проверьте пост и удаление вручную")
    else:
        with connection(True) as db:
            saved = db.execute(
                """UPDATE orders SET status='live',mid=?,published=?,last_ok=?,fingerprint=?,
              next_try=0,failures=0,cleanup='pending' WHERE id=? AND status='sending'""",
                (msg.message_id, ts, ts, digest, oid),
            )
            if not saved.rowcount:
                # A reversal may have arrived while Telegram was accepting sendMessage.
                db.execute(
                    "UPDATE orders SET mid=?,published=?,cleanup='pending',next_try=0 WHERE id=? AND mid IS NULL",
                    (msg.message_id, ts, oid),
                )
                from .database import notify_admins

                notify_admins(
                    db,
                    f"Публикация №{oid} подтверждена после изменения статуса. Нужна проверка.",
                    oid,
                )
                return
            if o["stage"]:
                from .stars import move

                move(db, oid, "PUBLISHED")
                move(db, oid, "MONITORING")
            finance.announce(
                db,
                o,
                f"Реклама опубликована · https://t.me/{chat.username}/{msg.message_id}",
            )


async def tick(bot):
    with connection(True) as db:
        for row in db.execute(
            "SELECT id FROM orders WHERE stage IS NULL AND status='pending' AND scheduled<=? LIMIT 100",
            (now(),),
        ).fetchall():
            finance.close(db, row[0], "cancelled", "Срок ответа продавца истёк")
        for r in db.execute(
            "SELECT id FROM orders WHERE status='sending' AND attempt<?", (now() - 180,)
        ).fetchall():
            finance.freeze(db, r[0], "Отправка не завершена. Проверьте канал вручную")
    jobs = read(
        """SELECT * FROM orders WHERE status='accepted' AND scheduled<=?
        AND (next_try<=? OR scheduled+CASE WHEN top=60 THEN
        COALESCE((SELECT value FROM settings WHERE name='fast_late'),20) ELSE
        COALESCE((SELECT value FROM settings WHERE name='late'),120) END<?)
        ORDER BY scheduled LIMIT 16""",
        now(),
        now(),
        now(),
    )

    async def run(o):
        try:
            await publish(bot, o)
        except Exception as exc:
            logging.error("Задание публикации %s (%s)", o["id"], type(exc).__name__)

    await asyncio.gather(*(run(o) for o in jobs))
