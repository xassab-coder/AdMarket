"""Orders with an XTR price. The legacy scheduler reads orders.status."""

import json
import os
import secrets

from aiogram.exceptions import TelegramAPIError
from aiogram.types import LabeledPrice

from . import channels, finance, orders
from .config import Error, admins, can_publish, display, durations, require
from .database import allowed, audit, connection, notify, notify_admins, now, one, read

DEFAULTS = dict(
    approval=43200,
    payment=1800,
    hold_days=21,
    change_delay=86400,
    paused=0,
    payout_stop=1,
    rate=0,
    rate_per=1,
    rounding=0,
    minimum=0,
    maximum=0,
    daily=0,
    reserve_nano=0,
    seller_fee=0,
    fragment_min=0,
    available_xtr=0,
    sim_balance=0,
    session=3600,
    network_fee_pct=10,
    referrals=1,
    remind=300,
    lead=300,
    fast_lead=30,
    late=120,
    fast_late=20,
    horizon_days=366,
)
NEXT = {
    "CREATED": {"PENDING_APPROVAL"},
    "PENDING_APPROVAL": {"PENDING_PAYMENT", "REJECTED", "EXPIRED", "CANCELLED"},
    "PENDING_PAYMENT": {"PAID", "EXPIRED", "CANCELLED"},
    "PAID": {"SCHEDULED", "FAILED"},
    "SCHEDULED": {"PUBLISHED", "FAILED", "DISPUTED"},
    "PUBLISHED": {"MONITORING", "DISPUTED"},
    "MONITORING": {"COMPLETED", "DISPUTED", "FAILED"},
    "DISPUTED": {"COMPLETED", "FAILED"},
    "FAILED": {"REFUNDED"},
}
TERMINAL = {"REFUNDED", "COMPLETED", "EXPIRED", "REJECTED", "CANCELLED", "FAILED"}


def mode():
    return os.getenv("PAYMENT_MODE", "sandbox")


def check_mode():
    require(
        mode() in ("sandbox", "telegram-test"), "Production заблокирован до юридической проверки."
    )


def bind(bot_id):
    check_mode()
    with connection(True) as db:
        db.execute("INSERT OR IGNORE INTO deployment VALUES(1,?,?)", (mode(), bot_id))
        require(
            tuple(one(db, "SELECT mode,bot_id FROM deployment")) == (mode(), bot_id),
            "База привязана к другому боту или режиму. Используйте отдельную базу.",
        )


def options(db):
    return {**DEFAULTS, **dict(db.execute("SELECT name,value FROM settings"))}


def configure(uid, values):
    check_mode()
    require(uid in admins())
    with connection(True) as db:
        allowed(db, uid)
        for k, v in values.items():
            require(k in DEFAULTS and type(v) is int and 0 <= v <= 10**15)
            if k == "network_fee_pct":
                require(v in (0, 10, 20), "Допустимая комиссия сети 0, 10 или 20%.")
            if k in ("paused", "payout_stop", "referrals"):
                require(v in (0, 1))
            if k in (
                "approval",
                "payment",
                "session",
                "lead",
                "fast_lead",
                "remind",
                "change_delay",
            ):
                require(1 <= v <= 2592000)
            if k == "session":
                require(v <= 3600, "Вход действует не более часа.")
            if k == "hold_days":
                require((21 if mode() == "live" else 0) <= v <= 365)
            if k == "horizon_days":
                require(1 <= v <= 366)
            if k in ("late", "fast_late"):
                require(1 <= v <= (120 if k == "late" else 20))
            if k == "sim_balance":
                require(mode() == "sandbox")
            if k == "rate_per":
                require(1 <= v <= 1000000)
            if k == "rounding":
                require(v in (0, 1, 2))
            if k == "rate":
                require(v <= 10**12)
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, v))
            audit(db, uid, v, "setting:" + k)
        cfg = options(db)
        require(
            not cfg["rate"] or cfg["rate_per"] <= cfg["rate"] <= cfg["rate_per"] * 10**9,
            "Проверьте курс и размер партии.",
        )
        if not cfg["payout_stop"]:
            require(
                0 < cfg["minimum"] <= cfg["maximum"] <= cfg["daily"]
                and cfg["reserve_nano"] > 0
                and cfg["seller_fee"] < cfg["minimum"],
                "Укажите лимиты, резерв и допустимое удержание.",
            )


def move(db, oid, stage):
    old = one(db, "SELECT stage FROM orders WHERE id=?", oid)[0]
    require(stage in NEXT.get(old, ()), "Статус заказа изменился.")
    db.execute("UPDATE orders SET stage=? WHERE id=?", (stage, oid))
    db.execute("INSERT INTO order_events(oid,stage,ts) VALUES(?,?,?)", (oid, stage, now()))
    if stage in TERMINAL:
        db.execute("DELETE FROM bookings WHERE oid=?", (oid,))


def post(db, ref, uid, kind, amount, unit="XTR"):
    require(db.in_transaction and type(amount) is int)
    db.execute(
        "INSERT INTO entries(ref,uid,kind,amount,unit,ts) VALUES(?,?,?,?,?,?)",
        (ref, uid, kind, amount, unit, now()),
    )


def available(db, cid):
    c = one(
        db,
        "SELECT * FROM channels c WHERE chat_id=? AND stars IS NOT NULL AND " + channels.AVAILABLE,
        cid,
    )
    require(c and not options(db)["paused"], "Продажи временно недоступны.")
    require(
        can_publish(cid),
        "Публикации выключены. Нужен разрешённый тестовый канал.",
    )
    return c


def expire(db):
    for o in db.execute(
        """SELECT * FROM orders WHERE stage IN ('PENDING_APPROVAL','PENDING_PAYMENT')
                           AND deadline<=?""",
        (now(),),
    ).fetchall():
        move(db, o["id"], "EXPIRED")
        db.execute("UPDATE orders SET status='cancelled' WHERE id=?", (o["id"],))
        finance.announce(db, o, "Срок истёк, время освобождено.")


def availability(db, cid):
    top, duration = durations(cid)
    cfg = options(db)
    current = now()
    earliest = current + cfg["fast_lead" if top == 60 else "lead"]
    latest = current + cfg["horizon_days"] * 86400
    slots = orders.occupied(db, cid, current, latest + top, holds=True)
    # Choose the earliest minute that fits the entire top interval.
    candidate = (earliest // 60 + 1) * 60
    for slot in slots:
        if candidate + top <= slot["start"]:
            break
        if candidate < slot["finish"]:
            candidate = (slot["finish"] + 59) // 60 * 60
    return dict(
        top=top,
        duration=duration,
        server_now=current,
        earliest=earliest,
        latest=latest,
        next=candidate if candidate <= latest else None,
        slots=[dict(slot) for slot in slots],
    )


def create(uid, cid, creative, ts, quote, nonce):
    with connection(True) as db:
        allowed(db, uid)
        expire(db)
        old = one(db, "SELECT id FROM orders WHERE nonce=? AND buyer_id=?", nonce, uid)
        if old:
            return old[0]
        c = available(db, cid)
        settings = options(db)
        price = c["stars"]
        top, duration = durations(cid)
        require(
            quote == price and price % 10 == 0 and 10 <= price <= 1000000,
            "Цена изменилась. Обновите карточку.",
        )
        require(uid != c["owner_id"])
        require(
            settings["fast_lead" if top == 60 else "lead"]
            <= ts - now()
            <= settings["horizon_days"] * 86400,
            "Выберите более позднее время в пределах года.",
        )
        if orders.conflict(db, cid, ts, top, holds=True):
            nearest = availability(db, cid)["next"]
            raise Error(
                "Время занято другой рекламой. "
                + (
                    "Ближайшее свободное: " + display(nearest) + "."
                    if nearest
                    else "Свободного времени пока нет."
                )
            )
        deadline = min(now() + settings["approval"], ts)
        oid = db.execute(
            """INSERT INTO orders(buyer_id,seller_id,channel_id,price,creative,material,
            scheduled,nonce,top,duration,username,stage,deadline,payload,mode)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,'CREATED',?,?,?)""",
            (
                uid,
                c["owner_id"],
                cid,
                price,
                json.dumps(creative),
                creative["text"],
                ts,
                nonce,
                top,
                duration,
                c["username"],
                deadline,
                "ad:" + secrets.token_urlsafe(24),
                mode(),
            ),
        ).lastrowid
        db.execute("INSERT INTO bookings VALUES(?,?,?,?)", (oid, cid, ts, ts + top))
        db.execute("INSERT INTO order_events(oid,stage,ts) VALUES(?,'CREATED',?)", (oid, now()))
        move(db, oid, "PENDING_APPROVAL")
        notify(db, c["owner_id"], "", oid, "creative")
        notify(
            db,
            c["owner_id"],
            f"Заказ №{oid} · @{c['username']} · {display(ts)}\nВаша доля {price * 9 // 10} ⭐. Ответ до {display(deadline)}.",
            oid,
            "proposal",
        )
        return oid


async def decide(bot, uid, oid, action):
    require(action in ("accept", "reject", "cancel"))
    if action == "accept":
        o = orders.get(uid, oid)
        require(o["seller_id"] == uid and o["stage"] == "PENDING_APPROVAL")
        await channels.verify(bot, o["channel_id"], uid)
    with connection(True) as db:
        allowed(db, uid)
        o = one(db, "SELECT * FROM orders WHERE id=?", oid)
        require(o and o["mode"] == mode() and o["deadline"] > now())
        require(o["buyer_id" if action == "cancel" else "seller_id"] == uid)
        if action == "accept":
            c = available(db, o["channel_id"])
            require(c["owner_id"] == uid and c["stars"] == o["price"], "Цена изменилась.")
            allowed(db, o["buyer_id"])
            move(db, oid, "PENDING_PAYMENT")
            deadline = min(now() + options(db)["payment"], o["scheduled"])
            db.execute(
                "UPDATE orders SET status='waiting',deadline=?,reminded=0 WHERE id=?",
                (deadline, oid),
            )
            notify(
                db,
                o["buyer_id"],
                f"Заказ №{oid} принят. Оплатите {o['price']} ⭐ до {display(deadline)}.",
                oid,
            )
        else:
            move(db, oid, "CANCELLED" if action == "cancel" else "REJECTED")
            db.execute("UPDATE orders SET status='cancelled' WHERE id=?", (oid,))
            finance.announce(
                db, o, "Заказ отменён." if action == "cancel" else "Продавец отклонил заказ."
            )


def validate(db, uid, payload, amount, currency):
    check_mode()
    o = one(db, "SELECT * FROM orders WHERE payload=?", payload)
    require(
        o
        and o["buyer_id"] == uid
        and o["stage"] == "PENDING_PAYMENT"
        and o["deadline"] > now()
        and o["mode"] == mode()
        and amount == o["price"]
        and currency == "XTR",
        "Счёт устарел или сумма изменилась.",
    )
    allowed(db, uid, o["seller_id"])
    c = available(db, o["channel_id"])
    require(
        c["stars"] == amount
        and c["owner_id"] == o["seller_id"]
        and one(db, "SELECT 1 FROM bookings WHERE oid=?", o["id"]),
        "Проверьте актуальную цену.",
    )
    return o


async def invoice(bot, uid, oid):
    o = orders.get(uid, oid)
    with connection() as db:
        validate(db, uid, o["payload"], o["price"], "XTR")
    if mode() == "sandbox":
        return {"sandbox": True}
    require(mode() == "telegram-test")
    url = await bot.create_invoice_link(
        title=f"AdMarket №{oid}",
        description=f"Размещение @{o['username']} · {display(o['scheduled'])}",
        payload=o["payload"],
        currency="XTR",
        provider_token="",
        prices=[LabeledPrice(label="Размещение", amount=o["price"])],
    )
    return {"link": url}


def checkout(uid, payload, amount, currency, qid):
    with connection(True) as db:
        o = validate(db, uid, payload, amount, currency)
        require(o["checkout"] in (None, qid), "Оплата уже обрабатывается.")
        db.execute("UPDATE orders SET checkout=? WHERE id=?", (qid, o["id"]))


def queue_refund(db, charge, uid, oid):
    db.execute(
        "INSERT OR IGNORE INTO refunds(charge,uid,oid,state,due) VALUES(?,?,?,'queued',0)",
        (charge, uid, oid),
    )


def receive(uid, payload, amount, currency, charge):
    check_mode()
    require(charge and type(amount) is int and amount > 0)
    with connection(True) as db:
        if one(db, "SELECT 1 FROM payments WHERE charge=?", charge):
            return
        try:
            o = validate(db, uid, payload, amount, currency)
            require(o["checkout"])
        except Error:
            db.execute(
                "INSERT INTO payments VALUES(?,NULL,?,?,?,'exception',?)",
                (charge, uid, amount, currency, now()),
            )
            if currency == "XTR":
                post(db, charge, uid, "received", amount)
                queue_refund(db, charge, uid, None)
            notify_admins(db, "Получен платёж вне условий заказа. Требуется сверка.")
            return
        oid = o["id"]
        db.execute(
            "INSERT INTO payments VALUES(?,?,?,?,?,'held',?)",
            (charge, oid, uid, amount, currency, now()),
        )
        post(db, charge, uid, "received", amount)
        move(db, oid, "PAID")
        move(db, oid, "SCHEDULED")
        db.execute("UPDATE orders SET status='accepted' WHERE id=?", (oid,))
        finance.announce(
            db, o, f"Оплата {amount} ⭐ подтверждена. Публикация {display(o['scheduled'])}."
        )


def simulate(uid, oid):
    require(mode() == "sandbox")
    o = orders.get(uid, oid)
    require(o["buyer_id"] == uid and o["mode"] == "sandbox")
    checkout(uid, o["payload"], o["price"], "XTR", "local")
    receive(uid, o["payload"], o["price"], "XTR", "local:" + str(oid))


def dispute(db, o, reason, violation):
    move(db, o["id"], "DISPUTED")
    db.execute("INSERT INTO disputes(oid,reason,ts) VALUES(?,?,?)", (o["id"], reason, now()))
    db.execute(
        "UPDATE orders SET status=?,reason=? WHERE id=?",
        ("dispute" if violation else "review", reason, o["id"]),
    )
    finance.announce(db, o, "Расчёт заморожен. " + reason)
    notify_admins(db, f"Проверка №{o['id']} · {reason}", o["id"])


def finish(db, o, pay, reason):
    oid = o["id"]
    p = one(db, "SELECT * FROM payments WHERE oid=? AND state='held'", oid)
    require(p and p["amount"] == o["price"])
    db.execute("UPDATE disputes SET decision=? WHERE oid=?", (reason, oid))
    if pay:
        move(db, oid, "COMPLETED")
        seller, fee = finance.parts(o["price"])
        post(db, p["charge"], o["seller_id"], "seller", seller)
        post(db, p["charge"], 0, "commission", fee)
        db.execute(
            "INSERT INTO earnings(oid,uid,stars,unlock) VALUES(?,?,?,?)",
            (oid, o["seller_id"], seller, p["ts"] + 86400 * options(db)["hold_days"]),
        )
        db.execute("UPDATE payments SET state='earned' WHERE charge=?", (p["charge"],))
        finance.announce(db, o, f"Размещение завершено. Продавцу {seller} ⭐, комиссия {fee} ⭐.")
    else:
        move(db, oid, "FAILED")
        queue_refund(db, p["charge"], p["uid"], oid)
        finance.announce(db, o, reason + ". Возврат поставлен в очередь.")
    db.execute(
        "UPDATE orders SET status=?,reason=? WHERE id=?", ("paid" if pay else "failed", reason, oid)
    )


def admin_refund(actor, oid):
    require(actor in admins())
    with connection(True) as db:
        allowed(db, actor)
        o = one(
            db, "SELECT * FROM orders WHERE id=? AND stage='SCHEDULED' AND status='accepted'", oid
        )
        require(o, "Автоматический возврат доступен до начала отправки.")
        finish(db, o, False, "Возврат до публикации по решению администратора")
        audit(db, actor, oid, "refund")


def refunded(charge, uid, amount, currency):
    with connection(True) as db:
        p = one(db, "SELECT * FROM payments WHERE charge=?", charge)
        if not (
            p and p["uid"] == uid and p["amount"] == amount and currency == p["currency"] == "XTR"
        ):
            # Never keep replaying an unmatchable update in the polling loop.
            if db.execute(
                "INSERT OR IGNORE INTO unmatched_refunds VALUES(?,?,?,?,?)",
                (charge, uid, amount, currency, now()),
            ).rowcount:
                db.execute("INSERT OR REPLACE INTO settings VALUES('payout_stop',1)")
                notify_admins(
                    db,
                    "Не удалось сопоставить возврат Telegram. Выплаты остановлены, нужна сверка.",
                )
            return
        if p["state"] == "refunded":
            return
        r = one(db, "SELECT * FROM refunds WHERE charge=?", charge)
        if not r:
            db.execute("INSERT OR REPLACE INTO settings VALUES('payout_stop',1)")
            notify_admins(db, "Внешний возврат. Выплаты остановлены до сверки.")
            if p["state"] == "held":
                o = one(db, "SELECT * FROM orders WHERE id=?", p["oid"])
                finish(db, o, False, "Возврат Telegram")
        post(db, charge, uid, "refund", -amount)
        db.execute("UPDATE refunds SET state='done' WHERE charge=?", (charge,))
        db.execute("UPDATE payments SET state='refunded' WHERE charge=?", (charge,))
        if p["oid"] and p["state"] == "held":
            move(db, p["oid"], "REFUNDED")
            db.execute("UPDATE orders SET status='refund' WHERE id=?", (p["oid"],))
        notify(db, uid, f"Подтверждён возврат {amount} ⭐.", p["oid"])


async def tick(bot):
    check_mode()
    with connection(True) as db:
        expire(db)
        for o in db.execute(
            """SELECT * FROM orders WHERE stage IN ('PENDING_PAYMENT','PENDING_APPROVAL')
            AND reminded=0 AND deadline<=?""",
            (now() + options(db)["remind"],),
        ).fetchall():
            db.execute("UPDATE orders SET reminded=1 WHERE id=?", (o["id"],))
            notify(
                db,
                o["buyer_id"] if o["stage"] == "PENDING_PAYMENT" else o["seller_id"],
                f"№{o['id']} · срок ответа до {display(o['deadline'])}.",
                o["id"],
                "reminder",
            )
    for r in read(
        """SELECT r.*,p.amount FROM refunds r JOIN payments p USING(charge)
           WHERE r.state='queued' AND r.due<=? LIMIT 10""",
        now(),
    ):
        try:
            if mode() != "sandbox":
                require(
                    await bot.refund_star_payment(
                        user_id=r["uid"], telegram_payment_charge_id=r["charge"]
                    )
                )
        except (TelegramAPIError, Error, TimeoutError) as exc:
            if "CHARGE_ALREADY_REFUNDED" not in str(exc):
                with connection(True) as db:
                    db.execute(
                        "UPDATE refunds SET tries=tries+1,due=? WHERE charge=?",
                        (now() + min(3600, 5 * 2 ** min(10, r["tries"])), r["charge"]),
                    )
                    if r["tries"] == 2:
                        notify_admins(db, "Задержка возврата. Проверьте платежи.", r["oid"])
                continue
        refunded(r["charge"], r["uid"], r["amount"], "XTR")
