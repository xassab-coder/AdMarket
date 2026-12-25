"""Журнал тестовых копеек. Все записи делаются в транзакции изменения заказа."""

from .config import admins, require
from .database import allowed, audit, connection, notify, notify_admins, now, one

LABELS = {
    "start": "Стартовый баланс",
    "legacy": "Покрытие резерва v0.17",
    "hold": "Резерв",
    "release": "Списание резерва",
    "refund": "Возврат",
    "payout": "Заработок",
    "fee": "Комиссия",
}
FROZEN = ("review", "dispute")


def money(n):
    rub, kop = divmod(abs(n), 100)
    sign = "-" if n < 0 else ""
    return f"{sign}{rub:,}".replace(",", " ") + f",{kop:02d} ₽"


def parts(price):
    fee = (price + 5) // 10
    return price - fee, fee


def balance(db, uid):
    return one(
        db,
        """SELECT COALESCE(sum(available),0),COALESCE(sum(held),0),
        COALESCE(sum(CASE WHEN kind='payout' THEN available END),0) FROM ledger WHERE uid=?""",
        uid,
    )


def start_balance(db, uid):
    db.execute(
        """INSERT INTO ledger(uid,oid,kind,available,held,ts) VALUES(?,0,'start',100000000,0,?)
        ON CONFLICT(uid,oid,kind) DO NOTHING""",
        (uid, now()),
    )


def entry(db, uid, oid, kind, available, held=0):
    require(db.in_transaction and type(available) is int and type(held) is int)
    db.execute(
        "INSERT INTO ledger(uid,oid,kind,available,held,ts) VALUES(?,?,?,?,?,?)",
        (uid, oid, kind, available, held, now()),
    )


def reserve(db, uid, oid, price):
    require(0 < price <= balance(db, uid)[0], "Недостаточно тестовых средств.")
    entry(db, uid, oid, "hold", -price, price)


def announce(db, o, text):
    for uid in (o["buyer_id"], o["seller_id"]):
        notify(db, uid, f"Заказ №{o['id']} · {text}", o["id"])


def freeze(db, oid, reason, violation=False):
    o = one(db, "SELECT * FROM orders WHERE id=?", oid)
    require(o and o["status"] in ("live", "sending", "accepted", "closing"))
    if o["stage"]:
        from .stars import dispute

        return dispute(db, o, reason, violation)
    status = "dispute" if violation else "review"
    db.execute("UPDATE orders SET status=?,reason=? WHERE id=?", (status, reason, oid))
    title = "Спор" if violation else "Нужна ручная проверка"
    announce(db, o, f"{title}. {reason}. Тестовый резерв заморожен.")
    notify_admins(db, f"№{oid} · {title}. {reason}", oid)


def close(db, oid, outcome, reason, actor=None):
    o = one(db, "SELECT * FROM orders WHERE id=?", oid)
    require(o and outcome in ("paid", "refund", "cancelled", "rejected"))
    pay = outcome == "paid"
    if actor is not None:
        require(actor in admins() and o["status"] in FROZEN, "Нет доступа или уже решено.")
        require(outcome in ("paid", "refund"))
        if pay:
            require(
                (o["published"] or o["attempt"])
                and now() >= (o["published"] or o["attempt"]) + o["duration"],
                "Срок размещения ещё не истёк или публикации не было.",
            )
        audit(db, actor, oid, outcome)
    else:
        require(o["status"] in (("closing",) if pay else ("pending", "accepted", "sending")))
    if o["stage"]:
        from .stars import finish

        return finish(db, o, pay, reason)
    buyer, price = o["buyer_id"], o["price"]
    require(
        one(db, "SELECT sum(held) FROM ledger WHERE uid=? AND oid=?", buyer, oid)[0] == price
        and price > 0,
        "Резерв не совпадает. Нужна проверка.",
    )
    if pay:
        payout, fee = parts(price)
        entry(db, buyer, oid, "release", 0, -price)
        entry(db, o["seller_id"], oid, "payout", payout)
        entry(db, 0, oid, "fee", fee)
        message = f"Тестовое начисление продавцу {money(payout)}, комиссия 10% · {money(fee)}."
    else:
        entry(db, buyer, oid, "refund", price, -price)
        message = f"Возвращено {money(price)} на тестовый баланс."
    db.execute("UPDATE orders SET status=?,reason=? WHERE id=?", (outcome, reason, oid))
    announce(db, o, reason + ". " + message)


def resolve(actor, oid, pay):
    with connection(True) as db:
        allowed(db, actor)
        close(
            db,
            oid,
            "paid" if pay else "refund",
            f"Решение администратора №{actor}",
            actor,
        )


def migrate(db):
    """Import v0.17 once. Its 'reserved' stage had no underlying wallet."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def old(table, oid):
        return (
            dict(one(db, f"SELECT * FROM {table} WHERE order_id=?", oid) or {})
            if table in tables
            else {}
        )

    for o in db.execute("SELECT * FROM orders").fetchall():
        oid, buyer, price = o["id"], o["buyer_id"], o["price"]
        plan, pub, s = (old(t, oid) for t in ("order_plans", "publications", "settlements"))
        status = "archived"
        reason = "Архив v0.17 · без резерва"
        if plan.get("stage") == "reserved" or s:
            entry(db, buyer, oid, "legacy", price)
            reserve(db, buyer, oid, price)
            decision = s.get("decision")
            reason = "Перенос из v0.17"
            if decision == "ok":
                require(s["fee"] + s["payout"] == price, "Расхождение в старом расчёте.")
                entry(db, buyer, oid, "release", 0, -price)
                entry(db, o["seller_id"], oid, "payout", s["payout"])
                entry(db, 0, oid, "fee", s["fee"])
                status = "paid"
            elif decision == "refund":
                entry(db, buyer, oid, "refund", price, -price)
                status = "refund"
            else:
                status = "review"
                reason = "Резерв v0.17 · проверьте размещение и удаление вручную"
        db.execute(
            """UPDATE orders SET legacy=1,legacy_status=status,status=?,reason=?,scheduled=?,mid=?,published=?,
            username=(SELECT username FROM channels WHERE chat_id=orders.channel_id) WHERE id=?""",
            (
                status,
                reason,
                plan.get("scheduled"),
                pub.get("message_id"),
                pub.get("published_at"),
                oid,
            ),
        )
