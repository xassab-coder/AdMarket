import json

from .channels import AVAILABLE, CATEGORIES
from .config import require
from .database import allowed, connection, notify, one


def create(uid, creative, category, budget):
    require(category in CATEGORIES and 10000 <= budget <= 100000000)
    with connection(True) as db:
        allowed(db, uid)
        return db.execute(
            """INSERT INTO ad_requests(buyer_id,description,category,budget,creative)
            VALUES(?,?,?,?,?)""",
            (uid, creative["text"], category, budget, json.dumps(creative)),
        ).lastrowid


def close(uid, rid):
    with connection(True) as db:
        allowed(db, uid)
        require(
            db.execute(
                "UPDATE ad_requests SET status='closed' WHERE id=? AND buyer_id=? AND status='open'",
                (rid, uid),
            ).rowcount
        )


def offer(uid, rid, cid, price):
    with connection(True) as db:
        row = one(
            db,
            """SELECT r.buyer_id FROM ad_requests r JOIN channels c ON c.chat_id=?
            WHERE r.id=? AND r.status='open' AND r.buyer_id!=? AND c.owner_id=?
            AND c.price_kopecks<=r.budget AND c.price_kopecks=? AND """
            + AVAILABLE,
            cid,
            rid,
            uid,
            uid,
            price,
        )
        require(row, "Заявка или цена изменились.")
        allowed(db, uid, row[0])
        cur = db.execute(
            """INSERT INTO ad_offers(request_id,channel_id,seller_id,price)
            VALUES(?,?,?,?) ON CONFLICT(request_id,channel_id) DO NOTHING""",
            (rid, cid, uid, price),
        )
        require(cur.rowcount, "Вы уже отправили предложение.")
        notify(db, row[0], f"Новый отклик на заявку №{rid}.", rid, "request")
        return cur.lastrowid
