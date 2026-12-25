import json

from . import finance
from .channels import AVAILABLE, verify
from .config import admins, display, durations, format_name, require
from .database import allowed, connection, notify, now, one

LABELS = {
    "pending": "Ждёт продавца",
    "accepted": "Запланирован",
    "sending": "Отправка",
    "live": "Опубликован",
    "closing": "Проверяем итоги",
    "paid": "Выполнен",
    "review": "Ручная проверка",
    "refund": "Возврат",
    "dispute": "Спор",
    "cancelled": "Отменён",
    "rejected": "Отклонён",
    "archived": "Архив v0.17",
}


def source(db, uid, kind, key):
    allowed(db, uid)
    if kind == "c":
        row = one(
            db,
            """SELECT c.*,price_kopecks AS price,NULL AS rid,NULL AS creative,NULL AS description
            FROM channels c WHERE chat_id=? AND owner_id!=? AND """
            + AVAILABLE,
            key,
            uid,
        )
    else:
        require(kind == "o")
        row = one(
            db,
            """SELECT c.*,a.price,r.id AS rid,r.creative,r.description FROM ad_offers a
            JOIN ad_requests r ON r.id=a.request_id JOIN channels c ON c.chat_id=a.channel_id
            WHERE a.id=? AND r.buyer_id=? AND r.status='open' AND c.owner_id=a.seller_id
            AND c.owner_id!=r.buyer_id AND a.price<=r.budget AND """
            + AVAILABLE,
            key,
            uid,
        )
    require(row, "Площадка или предложение недоступны.")
    return row


def valid_time(ts, top):
    seconds = ts - now()
    require(
        (30 if top == 60 else 300) <= seconds <= 366 * 86400,
        "Выберите время от " + ("30 секунд" if top == 60 else "5 минут") + " до года вперёд.",
    )


def create(uid, kind, key, price, creative, ts, nonce, top):
    with connection(True) as db:
        r = source(db, uid, kind, key)
        cid, seller = r["chat_id"], r["owner_id"]
        require(
            r["price"] == price and durations(cid)[0] == top,
            "Условия изменились. Оформите заказ заново.",
        )
        valid_time(ts, top)
        require(not one(db, "SELECT 1 FROM orders WHERE buyer_id=? AND nonce=?", uid, nonce))
        duration = durations(cid)[1]
        if r["creative"]:
            creative = json.loads(r["creative"])
        require(not conflict(db, cid, ts, top, holds=True), "Время занято. Укажите другое.")
        oid = db.execute(
            """INSERT INTO orders(buyer_id,seller_id,channel_id,offer_id,price,material,
            creative,scheduled,top,duration,nonce,username) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                uid,
                seller,
                cid,
                key if kind == "o" else None,
                price,
                creative["text"],
                json.dumps(creative),
                ts,
                top,
                duration,
                nonce,
                r["username"],
            ),
        ).lastrowid
        finance.reserve(db, uid, oid, price)
        if r["rid"]:
            require(
                db.execute(
                    "UPDATE ad_requests SET status='closed' WHERE id=? AND status='open'",
                    (r["rid"],),
                ).rowcount
            )
        notify(db, seller, "", oid, "creative")
        notify(
            db,
            seller,
            f"Новый заказ №{oid} · @{r['username']}\n{display(ts)} · {format_name(top)}\n"
            f"Ваш тестовый заработок {finance.money(finance.parts(price)[0])} после комиссии 10%. "
            "После принятия бот сам опубликует и удалит пост. Соблюдайте время в топе.",
            oid,
            "proposal",
        )
        return oid


def occupied(db, cid, start, finish, exclude=0, holds=False):
    """Half-open top intervals; retention time is not a reservation."""
    return db.execute(
        """SELECT start,finish FROM (
          SELECT COALESCE(published,attempt,scheduled) AS start,
                 COALESCE(published,attempt,scheduled)+top AS finish
          FROM orders WHERE channel_id=? AND id!=?
          AND (status IN ('accepted','sending')
            OR (published IS NOT NULL AND legacy=0 AND cleanup='pending')
            OR (status='review' AND attempt IS NOT NULL AND published IS NULL)
            OR (? AND stage IN ('PENDING_APPROVAL','PENDING_PAYMENT') AND deadline>?
                AND EXISTS(SELECT 1 FROM bookings WHERE oid=orders.id)))
        ) WHERE start<? AND finish>? ORDER BY start,finish""",
        (cid, exclude, holds, now(), finish, start),
    ).fetchall()


def conflict(db, cid, ts, top, exclude=0, holds=False):
    return bool(occupied(db, cid, ts, ts + top, exclude, holds))


def get(uid, oid):
    with connection() as db:
        allowed(db, uid)
        o = one(db, "SELECT * FROM orders WHERE id=?", oid)
        require(
            o and (uid in (o["buyer_id"], o["seller_id"]) or uid in admins()),
            "Нет доступа.",
        )
        return o


async def decide(bot, uid, oid, action):
    if get(uid, oid)["stage"]:
        from .stars import decide as decide_stars

        return await decide_stars(bot, uid, oid, action)
    require(action in ("accept", "reject", "cancel"))
    if action == "accept":
        o = get(uid, oid)
        require(o["seller_id"] == uid and o["status"] == "pending")
        await verify(bot, o["channel_id"], uid)
    with connection(True) as db:
        allowed(db, uid)
        o = one(db, "SELECT * FROM orders WHERE id=? AND status='pending'", oid)
        require(o and uid == o["buyer_id" if action == "cancel" else "seller_id"])
        if action == "accept":
            allowed(db, o["buyer_id"])
            require(o["scheduled"] > now(), "Время уже прошло.")
            require(
                one(
                    db,
                    "SELECT 1 FROM channels c WHERE chat_id=? AND owner_id=? AND " + AVAILABLE,
                    o["channel_id"],
                    uid,
                )
            )
            require(
                not conflict(db, o["channel_id"], o["scheduled"], o["top"], holds=True),
                "Время занято. Отклоните заказ.",
            )
            db.execute("UPDATE orders SET status='accepted' WHERE id=?", (oid,))
            notify(
                db,
                o["buyer_id"],
                f"Заказ №{oid} принят. Публикация {display(o['scheduled'])}.",
                oid,
            )
        elif action == "cancel":
            finance.close(db, oid, "cancelled", "Отменён покупателем")
        else:
            finance.close(db, oid, "rejected", "Продавец отклонил заказ")


def complain(uid, oid, text):
    require(5 <= len(text) <= 500, "Опишите проблему в 5–500 символах.")
    with connection(True) as db:
        allowed(db, uid)
        o = one(db, "SELECT * FROM orders WHERE id=?", oid)
        require(o and uid in (o["buyer_id"], o["seller_id"]) and o["status"] in ("live", "closing"))
        finance.freeze(db, oid, f"Обращение участника {uid} · {text}", True)
