"""Private same-origin Mini App API. The bot, workers and ASGI share one event loop."""

import hashlib
import hmac
import json
import os
import re
import secrets
from collections import defaultdict, deque
from urllib.parse import parse_qsl

from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile
from aiogram.utils.web_app import WebAppUser
from fastapi import Depends, FastAPI, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import channels, control, creative, finance, monitor, network, orders, stars, ton
from . import database as db
from .config import (
    ROOT,
    Error,
    admins,
    can_publish,
    durations,
    moderators,
    require,
    test_channels,
)
from .database import allowed, audit, connection, now, one, read

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.state.ready = False
hits = defaultdict(deque)


@app.get("/health")
async def health():
    ready = app.state.ready and 0 <= now() - monitor.last_poll <= 40 and db.healthy()
    return JSONResponse(
        {"status": "ok" if ready else "unavailable"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_max_length=4096)
    id: int = Field(default=0, ge=-(10**17), le=10**17)
    price: int = Field(default=0, ge=0, le=10**15)
    ts: int = Field(default=0, ge=0, le=10**12)
    text: str = ""
    label: str = ""
    category: str = ""
    nonce: str = ""
    upload: str = ""
    buttons: list[str] = Field(default_factory=list, max_length=5)
    proof: dict = Field(default_factory=dict)
    values: dict[str, int] = Field(default_factory=dict, max_length=25)
    offset: int = Field(default=0, ge=0, le=1000000)
    sort: str = ""
    flag: bool = False


def verify_init(raw, token, ttl):
    pairs = parse_qsl(raw, strict_parsing=True, max_num_fields=40)
    data = dict(pairs)
    require(len(data) == len(pairs))
    require(
        all(re.fullmatch(r"[a-zA-Z0-9_]+", k) and "\n" not in v and "\r" not in v for k, v in pairs)
    )
    signature = data.pop("hash")
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    message = "\n".join(f"{k}={data[k]}" for k in sorted(data))
    require(
        hmac.compare_digest(signature, hmac.new(key, message.encode(), hashlib.sha256).hexdigest())
    )
    require(-15 <= now() - int(data["auth_date"]) <= ttl)
    user = WebAppUser.model_validate(json.loads(data["user"]))
    require(0 < user.id < 2**53 and not user.is_bot)
    return user


def limit(key, count):
    q = hits[key]
    while q and q[0] < now() - 60:
        q.popleft()
    require(len(q) < count, "Слишком много запросов. Повторите через минуту.")
    q.append(now())
    if len(hits) > 5000:
        for k in list(hits):
            if not hits[k] or hits[k][-1] < now() - 60:
                del hits[k]


async def auth(request: Request):
    try:
        with connection() as conn:
            ttl = min(3600, stars.options(conn)["session"])
        user = verify_init(
            request.headers.get("X-Telegram-Init-Data", ""), app.state.bot.token, ttl
        )
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeError):
        raise Error("Откройте приложение заново через Telegram.") from None
    limit(user.id, 150)
    if request.url.path.endswith("/upload"):
        limit(("file", user.id), 8)
    if request.url.path in ("/api/connect", "/api/challenge", "/api/support", "/api/add"):
        limit((request.url.path, user.id), 6)
    db.register(user)
    return user.id


def record_error(body):
    with connection(True) as conn:
        conn.execute("INSERT INTO errors(ts,body) VALUES(?,?)", (now(), body))
        conn.execute("DELETE FROM errors WHERE id<(SELECT max(id)-500 FROM errors)")


@app.middleware("http")
async def protect(req: Request, next_handler):
    if req.url.path.startswith(("/api/", "/v1/")):
        if not req.url.path.startswith("/v1/") and (
            not req.headers.get("X-Telegram-Init-Data")
            or len(req.headers["X-Telegram-Init-Data"]) > 8192
        ):
            return JSONResponse({"error": "Откройте приложение через Telegram."}, 403)
        try:
            limit(("all", req.url.path.startswith("/v1/")), 1800)
            if req.url.path == "/api/upload":
                # Multipart processing precedes FastAPI dependencies.
                verify_init(req.headers["X-Telegram-Init-Data"], app.state.bot.token, 3600)
                limit("uploads", 60)
        except (ValueError, TypeError, KeyError, OverflowError):
            return JSONResponse({"error": "Проверьте вход или повторите через минуту."}, 403)
        length = req.headers.get("content-length", "0")
        if (
            len(length) > 10
            or not length.isdecimal()
            or int(length) > (10500000 if req.url.path == "/api/upload" else 65536)
            or req.headers.get("transfer-encoding")
        ):
            return JSONResponse({"error": "Слишком большой запрос."}, 413)
    try:
        response = await next_handler(req)
    except Exception as exc:
        record_error(type(exc).__name__)
        response = JSONResponse({"error": "Сбой сервиса. Проверьте статус операции."}, 500)
    if req.url.path in ("/tonconnect-manifest.json", "/icon.png"):
        response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' https://telegram.org; style-src 'self' 'unsafe-inline'; connect-src 'self' https: wss:; img-src 'self' data: blob: https:; media-src 'self' blob:; frame-src https:; base-uri 'none'; object-src 'none'"
    )
    if req.url.path.startswith(("/api/", "/v1/")):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Error)
async def error(req, exc):
    return JSONResponse({"error": str(exc)}, 403)


@app.exception_handler(RequestValidationError)
@app.exception_handler(KeyError)
@app.exception_handler(ValueError)
@app.exception_handler(TypeError)
async def invalid(req, exc):
    return JSONResponse({"error": "Проверьте введённые данные."}, 422)


@app.exception_handler(TelegramAPIError)
async def telegram_error(req, exc):
    record_error("Telegram · " + type(exc).__name__)
    return JSONResponse(
        {"error": "Telegram не подтвердил действие. Проверьте права бота и канал."}, 502
    )


def rows(sql, *args):
    return [dict(r) for r in read(sql, *args)]


def wallet(db, uid):
    return dict(one(db, "SELECT * FROM wallets WHERE uid=?", uid) or {})


def dashboard(uid):
    with connection() as conn:
        profile = dict(
            one(
                conn,
                "SELECT telegram_id,first_name,username,alerts FROM users WHERE telegram_id=?",
                uid,
            )
        )
        cfg = stars.options(conn)
        funds = ton.balances(conn, uid)
        address = wallet(conn, uid)
    return dict(
        user=profile,
        bot_name=getattr(app.state, "bot_name", ""),
        admin=uid in moderators(),
        owner=uid in admins(),
        posting=any(map(can_publish, test_channels())),
        categories=[r[0] for r in read("SELECT name FROM categories WHERE active=1")],
        mode=stars.mode(),
        cfg={
            k: cfg[k]
            for k in (
                "network_fee_pct",
                "rate",
                "rate_per",
                "rounding",
                "minimum",
                "maximum",
                "seller_fee",
                "payout_stop",
                "hold_days",
                "paused",
                "lead",
                "fast_lead",
            )
        },
        funds=funds,
        wallet=address,
        unread=read("SELECT count(*) FROM notifications WHERE uid=? AND seen=0", uid)[0][0],
        active=rows(
            """SELECT id,username,price,scheduled,stage,buyer_id FROM orders WHERE (buyer_id=? OR seller_id=?)
          AND stage IN ('PENDING_APPROVAL','PENDING_PAYMENT','SCHEDULED','MONITORING','DISPUTED') ORDER BY scheduled LIMIT 5""",
            uid,
            uid,
        ),
        popular=catalog(uid, Data(sort="popular"))[:6],
    )


def catalog(uid, d, detail=False, mine=False):
    sort = {
        "": "stars",
        "price": "stars",
        "expensive": "stars DESC",
        "reach": "avg_views DESC",
        "subs": "subscribers DESC",
        "rating": "rating DESC",
        "cpm": "cpm IS NULL,cpm",
        "popular": "completed DESC,subscribers DESC",
        "err": "err DESC",
    }
    require(d.sort in sort)
    where = (
        "c.owner_id=? AND c.removed=0" if mine else channels.AVAILABLE + " AND c.stars IS NOT NULL"
    )
    args = [uid] + ([uid] if mine else [])
    if not mine:
        ids = sorted(test_channels())
        if not ids:
            return []
        where += " AND c.chat_id IN (" + ",".join("?" for _ in ids) + ")"
        args.extend(ids)
    if detail:
        where += " AND c.chat_id=?"
        args.append(d.id)
    if d.category:
        where += " AND c.category=?"
        args.append(d.category)
    if d.text:
        where += " AND (instr(fold(c.title),?) OR instr(fold(c.username),?))"
        args += [d.text.casefold().strip().lstrip("@")] * 2
    sql = (
        """SELECT * FROM (SELECT c.chat_id,c.username,c.title,c.description,c.terms,c.category,c.subscribers,c.stars,
        c.owner_id,c.paused,c.healthy,c.status,c.avatar IS NOT NULL has_avatar,s.avg_views,
        s.avg_views*100.0/nullif(c.subscribers,0) err,c.stars*1000.0/nullif(s.avg_views,0) cpm,
        (SELECT avg(rating) FROM reviews WHERE cid=c.chat_id AND state='approved') rating,
        (SELECT count(*) FROM orders o WHERE o.channel_id=c.chat_id AND stage='COMPLETED') completed,
        EXISTS(SELECT 1 FROM favorites WHERE uid=? AND cid=c.chat_id) favorite
        FROM channels c LEFT JOIN channel_stats s ON s.chat_id=c.chat_id WHERE """
        + where
        + ") WHERE 1"
    )
    if d.flag:
        sql += " AND favorite=1"
    require(all(0 <= v <= 10**12 for v in d.values.values()))
    for field in ("stars", "subscribers", "avg_views", "err", "cpm", "rating"):
        for suffix, op in [("Min", ">="), ("Max", "<=")]:
            if field + suffix in d.values:
                sql += f" AND {field}{op}?"
                args.append(d.values[field + suffix])
    data = rows(sql + " ORDER BY " + sort[d.sort] + ",chat_id LIMIT 12 OFFSET ?", *args, d.offset)
    for c in data:
        c["top"] = durations(c["chat_id"])[0]
    return data


def order_info(uid, oid):
    o = orders.get(uid, oid)
    require(o["stage"])
    mat = json.loads(o["creative"])
    return dict(
        id=oid,
        channel_id=o["channel_id"],
        username=o["username"],
        price=o["price"],
        stage=o["stage"],
        reason=o["reason"],
        buyer=o["buyer_id"],
        seller=o["seller_id"],
        ts=o["scheduled"],
        published=o["published"],
        mid=o["mid"],
        deadline=o["deadline"],
        material={k: mat.get(k) for k in ("text", "buttons", "kind", "production")},
        history=rows("SELECT stage,ts FROM order_events WHERE oid=? ORDER BY id", oid),
        payment=rows("SELECT state FROM payments WHERE oid=?", oid),
        settlement=rows(
            """SELECT e.unlock,e.stars,e.batch,w.state FROM earnings e LEFT JOIN withdrawals w ON e.withdrawal=w.id WHERE e.oid=?""",
            oid,
        ),
        reviewed=bool(read("SELECT 1 FROM reviews WHERE oid=?", oid)),
    )


@app.post("/api/upload")
async def upload(file: UploadFile, uid: int = Depends(auth)):
    data = await file.read(10000001)
    require(0 < len(data) <= 10000000, "Лимит файла 10 МБ.")
    bot = app.state.bot
    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
        ext = "png" if data[0] == 137 else "jpg"
        msg = await bot.send_photo(
            uid,
            BufferedInputFile(data, "ad." + ext),
            caption="Черновик AdMarket",
            request_timeout=120,
            disable_notification=True,
        )
        key, kind = msg.photo[-1].file_id, "photo"
    elif data[4:8] == b"ftyp" and data[8:12] in (b"isom", b"mp42", b"mp41", b"avc1", b"iso2"):
        msg = await bot.send_video(
            uid,
            BufferedInputFile(data, "ad.mp4"),
            caption="Черновик AdMarket",
            request_timeout=120,
            disable_notification=True,
        )
        key, kind = msg.video.file_id, "video"
    else:
        raise Error("Выберите JPEG, PNG или MP4.")
    token = secrets.token_urlsafe(24)
    with connection(True) as conn:
        conn.execute("DELETE FROM uploads WHERE ts<?", (now() - 86400,))
        conn.execute("INSERT INTO uploads VALUES(?,?,?,?,?)", (token, uid, key, kind, now()))
    # Telegram stores the file_id after the temporary message is removed.
    try:
        await bot.delete_message(uid, msg.message_id)
    except (TelegramAPIError, TimeoutError):
        pass
    return dict(token=token, kind=kind)


async def media(file, mime):
    require(file)
    stream = await app.state.bot.download(file)
    return Response(stream.read(), media_type=mime)


def material(uid, d):
    kind, key = "text", None
    if d.upload:
        data = read(
            "SELECT kind,file FROM uploads WHERE token=? AND uid=? AND ts>?",
            d.upload,
            uid,
            now() - 86400,
        )
        require(data, "Загрузите файл заново.")
        kind, key = data[0]
    require(
        (kind != "text" or d.text.strip())
        and creative.units(d.text) <= (4070 if kind == "text" else 1000),
        "Проверьте длину текста.",
    )
    return dict(
        text=d.text,
        kind=kind,
        file=key,
        entities=[],
        production=stars.mode() == "live",
        buttons=[creative.parse_button(line) for line in d.buttons],
    )


async def seller(uid, d, add):
    require(
        d.price % 10 == 0
        and 10 <= d.price <= 1000000
        and read("SELECT 1 FROM categories WHERE active=1 AND name=?", d.category)
        and len(d.text) <= 500,
        "Цена от 10 до 1 000 000 ⭐ с шагом 10. Условия до 500 символов.",
    )
    ref = d.id
    if add:
        require(re.fullmatch(r"@?[A-Za-z0-9_]{4,32}", d.label), "Укажите @username.")
        ref = "@" + d.label.lstrip("@")
    chat = await channels.verify(app.state.bot, ref, uid)
    count = await app.state.bot.get_chat_member_count(chat.id)
    with connection(True) as conn:
        allowed(conn, uid)
        old = one(conn, "SELECT * FROM channels WHERE chat_id=?", chat.id)
        if old:
            require(
                old["owner_id"] == uid and bool(old["removed"]) == add,
                "Проверьте список своих площадок.",
            )
        else:
            require(add)
            # Original schema requires a positive kopeck price. This row is hidden in the old catalogue.
            conn.execute(
                """INSERT INTO channels(chat_id,owner_id,title,username,subscribers,category,price_kopecks)
                VALUES(?,?,?,?,?,?,1)""",
                (chat.id, uid, chat.title, chat.username, count, d.category),
            )
        pending = add or old["category"] != d.category or old["status"] == "rejected"
        conn.execute(
            """UPDATE channels SET stars=?,terms=?,category=?,description=?,avatar=?,title=?,username=?,subscribers=?,
             status=CASE WHEN ? THEN 'pending' ELSE status END,removed=0,healthy=1,checked=0 WHERE chat_id=?""",
            (
                d.price,
                d.text,
                d.category,
                chat.description or "",
                chat.photo.small_file_id if chat.photo else None,
                chat.title,
                chat.username,
                count,
                pending,
                chat.id,
            ),
        )
        if pending:
            db.notify_admins(conn, f"Модерация @{chat.username} · /admin")
    return {"id": chat.id}


@app.post("/api/{action}")
async def action(action: str, d: Data, uid: int = Depends(auth)):
    k = d.id
    bot = app.state.bot
    if action == "home":
        return dashboard(uid)
    if action == "catalog":
        return catalog(uid, d)
    if action == "channels":
        return catalog(uid, d, mine=True)
    if action in ("channel", "availability"):
        data = catalog(uid, d, detail=True)
        require(data, "Канал временно недоступен.")
        with connection() as conn:
            allowed(conn, uid)
            schedule = stars.availability(conn, k)
        if action == "availability":
            return schedule
        return dict(
            **{**data[0], **schedule},
            reviews=rows(
                "SELECT rating,body,ts FROM reviews WHERE cid=? AND state='approved' ORDER BY ts DESC LIMIT 50",
                k,
            ),
        )
    if action == "avatar":
        data = read(
            "SELECT avatar FROM channels WHERE chat_id=? AND (owner_id=? OR status='approved')",
            k,
            uid,
        )
        require(data)
        return await media(data[0][0], "image/jpeg")
    if action == "file":
        o = orders.get(uid, k)
        mat = json.loads(o["creative"])
        return await media(mat["file"], "image/jpeg" if mat["kind"] == "photo" else "video/mp4")
    if action in ("add", "edit"):
        return await seller(uid, d, action == "add")
    if action == "pause":
        await channels.change(bot, uid, k, "pause" if d.flag else "resume")
    elif action == "create":
        require(re.fullmatch(r"[a-zA-Z0-9-]{12,64}", d.nonce))
        return {"id": stars.create(uid, k, material(uid, d), d.ts, d.price, d.nonce)}
    elif action == "orders":
        where = "seller_id=?" if d.flag else "buyer_id=?"
        return rows(
            "SELECT id,stage,username,price,scheduled,buyer_id FROM orders WHERE stage IS NOT NULL AND "
            + where
            + " AND (?='' OR stage=?) ORDER BY id DESC LIMIT 20 OFFSET ?",
            uid,
            d.label,
            d.label,
            d.offset,
        )
    elif action == "calendar":
        return rows(
            """SELECT o.id,o.username,o.scheduled,o.stage,o.price FROM orders o JOIN bookings b ON o.id=b.oid
                       WHERE o.seller_id=? AND b.start>=? AND b.start<? ORDER BY b.start""",
            uid,
            d.ts,
            d.ts + 86400,
        )
    elif action == "order":
        return order_info(uid, k)
    elif action in ("accept", "reject", "cancel"):
        await stars.decide(bot, uid, k, action)
    elif action == "invoice":
        return await stars.invoice(bot, uid, k)
    elif action == "simulate":
        stars.simulate(uid, k)
    elif action == "dispute":
        orders.complain(uid, k, d.text)
    elif action == "support":
        control.ticket(uid, d.text)
    elif action == "challenge":
        return {"token": ton.challenge(uid)}
    elif action == "connect":
        await ton.connect(uid, d.text, d.label, d.proof)
    elif action == "withdraw":
        ton.request(uid, d.price, d.id, d.values.get("fee", -1))
    elif action == "history":
        return {
            "operations": rows(
                "SELECT kind,amount,unit,ts FROM entries WHERE uid=? ORDER BY id DESC LIMIT 30 OFFSET ?",
                uid,
                d.offset,
            ),
            "payments": rows(
                "SELECT id,nano,state,tx,address,ts,fee FROM withdrawals WHERE uid=? ORDER BY id DESC LIMIT 30 OFFSET ?",
                uid,
                d.offset,
            ),
        }
    else:
        with connection(True) as conn:
            allowed(conn, uid)
            if action == "notifications":
                result = conn.execute(
                    "SELECT body,ts FROM notifications WHERE uid=? ORDER BY id DESC LIMIT 50",
                    (uid,),
                ).fetchall()
                conn.execute("UPDATE notifications SET seen=1 WHERE uid=?", (uid,))
                return [dict(x) for x in result]
            if action == "favorite":
                stars.available(conn, k)
                conn.execute(
                    "INSERT OR IGNORE INTO favorites VALUES(?,?)"
                    if d.flag
                    else "DELETE FROM favorites WHERE uid=? AND cid=?",
                    (uid, k),
                )
            elif action == "remove":
                require(
                    not one(conn, "SELECT 1 FROM bookings WHERE cid=?", k),
                    "Сначала завершите заказы.",
                )
                require(
                    conn.execute(
                        "UPDATE channels SET removed=1,paused=1 WHERE chat_id=? AND owner_id=?",
                        (k, uid),
                    ).rowcount
                )
            elif action == "alerts":
                conn.execute("UPDATE users SET alerts=? WHERE telegram_id=?", (d.flag, uid))
            elif action == "review":
                o = one(
                    conn,
                    "SELECT * FROM orders WHERE id=? AND buyer_id=? AND stage='COMPLETED'",
                    k,
                    uid,
                )
                require(o and 1 <= d.price <= 5 and 1 <= len(d.text.strip()) <= 500)
                require(
                    conn.execute(
                        "INSERT OR IGNORE INTO reviews VALUES(?,?,?,?,?,'pending',?)",
                        (k, uid, o["channel_id"], d.price, d.text, now()),
                    ).rowcount,
                    "Отзыв уже отправлен.",
                )
            elif action == "delete":
                require(uid not in admins())
                require(
                    not one(
                        conn,
                        """SELECT 1 FROM orders WHERE (buyer_id=? OR seller_id=?) AND
                    (status IN ('pending','accepted','live','sending','closing','review','dispute','waiting','failed') OR cleanup IN ('unknown','pending'))""",
                        uid,
                        uid,
                    )
                    and not one(
                        conn,
                        """SELECT 1 FROM earnings e LEFT JOIN withdrawals w ON e.withdrawal=w.id
                         WHERE e.uid=? AND (w.state IS NULL OR w.state!='done')""",
                        uid,
                    ),
                    "Сначала завершите заказы и выплаты.",
                )
                require(
                    not one(
                        conn,
                        """SELECT 1 FROM sessions s JOIN campaigns a ON s.campaign=a.id
                    JOIN partners p ON s.site=p.id WHERE ? IN (a.owner,p.owner) AND s.state IN ('review','verified')""",
                        uid,
                    ),
                    "Сначала завершите расчёты сети.",
                )
                conn.execute(
                    "UPDATE partners SET key_hash=NULL,state='rejected',hook='' WHERE owner=?",
                    (uid,),
                )
                conn.execute("UPDATE campaigns SET state='finished' WHERE owner=?", (uid,))
                conn.execute("DELETE FROM invites WHERE uid=?", (uid,))
                conn.execute("DELETE FROM referrals WHERE uid=? OR inviter=?", (uid, uid))
                conn.execute("UPDATE channels SET removed=1,paused=1 WHERE owner_id=?", (uid,))
                for table in (
                    "wallets",
                    "favorites",
                    "challenges",
                    "notifications",
                    "uploads",
                    "outbox",
                    "tickets",
                    "reviews",
                ):
                    conn.execute(f"DELETE FROM {table} WHERE uid=?", (uid,))
                conn.execute(
                    "UPDATE users SET first_name='Удалён',username=NULL,alerts=0 WHERE telegram_id=?",
                    (uid,),
                )
                conn.execute("INSERT INTO retired VALUES(?)", (uid,))
            else:
                raise Error("Действие недоступно.")
    return {"ok": True}


@app.post("/api/admin/{action}")
async def admin(action: str, d: Data, uid: int = Depends(auth)):
    require(
        uid in admins()
        or (uid in moderators() and action in ("reviews", "review", "channels", "moderate")),
        "Нет доступа.",
    )
    if action == "stats":
        with connection() as conn:
            result = dict(
                settings=stars.options(conn),
                totals=ton.totals(conn),
                counts={
                    t: one(conn, f"SELECT count(*) FROM {t}")[0]
                    for t in ("users", "channels", "orders", "disputes")
                },
            )
        result["balance"] = None
        result["source"] = os.getenv("TON_SOURCE", "")
        result["ton"] = result["settings"]["sim_balance"] if stars.mode() == "sandbox" else None
        if stars.mode() == "telegram-test":
            try:
                result["balance"] = (await app.state.bot.get_my_star_balance()).amount
            except TelegramAPIError:
                record_error("Не получен баланс XTR")
            if re.fullmatch(ton.ADDRESS, result["source"]):
                try:
                    result["ton"] = (await ton.api("accounts/" + result["source"]))["balance"]
                except Exception:
                    record_error("Не получен баланс TON")
        result["totals"]["delta"] = (
            None
            if result["balance"] is None
            else result["balance"] - result["totals"]["expected_balance"]
        )
        return result
    views = {
        "users": "SELECT telegram_id id,first_name,username,uid IS NOT NULL blocked FROM users LEFT JOIN blocked_users ON telegram_id=uid ORDER BY telegram_id",
        "channels": "SELECT chat_id id,title,username,owner_id,status,stars,paused FROM channels WHERE removed=0 ORDER BY status='pending' DESC,created_at DESC",
        "orders": "SELECT id,stage,price,username FROM orders WHERE stage IS NOT NULL ORDER BY id DESC",
        "disputes": "SELECT oid id,reason,ts FROM disputes WHERE decision IS NULL ORDER BY ts",
        "reviews": "SELECT oid id,body,rating,state FROM reviews ORDER BY state='pending' DESC,ts DESC",
        "support": "SELECT id,uid,question FROM tickets WHERE answer IS NULL ORDER BY id",
        "entries": "SELECT id,uid,kind,unit,amount,ts FROM entries ORDER BY id DESC",
        "withdrawals": "SELECT id,uid,address,nano,state,tx,fee,network_fee FROM withdrawals ORDER BY id DESC",
        "errors": "SELECT * FROM errors ORDER BY id DESC",
        "refunds": "SELECT oid id,uid,state,tries FROM refunds ORDER BY rowid DESC",
        "conversions": "SELECT id,actor,reference,stars,rate,rate_per,rounding,expense_nano,ts FROM conversions ORDER BY id DESC",
        "unmatched": "SELECT rowid id,uid,amount,currency,ts FROM unmatched_refunds ORDER BY ts DESC",
        "audit": "SELECT * FROM admin_actions ORDER BY id DESC",
    }
    if action in views:
        return rows(views[action] + " LIMIT 20 OFFSET ?", d.offset)
    if action == "settings":
        stars.configure(uid, d.values)
    elif action == "convert":
        ton.convert(
            uid,
            d.text.strip(),
            d.price,
            d.ts,
            d.values.get("rate_per", 1),
            d.values.get("rounding", 0),
            d.values.get("expense_nano", 0),
        )
    elif action == "block":
        control.block(uid, d.id, d.flag)
    elif action == "moderate":
        await channels.moderate(app.state.bot, uid, d.id, d.flag)
    elif action == "refund":
        stars.admin_refund(uid, d.id)
    elif action == "resolve":
        require(orders.get(uid, d.id)["stage"] == "DISPUTED")
        finance.resolve(uid, d.id, d.flag)
    elif action == "answer":
        control.ticket(uid, d.text, d.id)
    elif action == "review":
        with connection(True) as conn:
            require(
                conn.execute(
                    "UPDATE reviews SET state=? WHERE oid=?",
                    ("approved" if d.flag else "hidden", d.id),
                ).rowcount
            )
            audit(conn, uid, d.id, "review:" + str(int(d.flag)))
    else:
        raise Error("Нет доступа.")
    return {"ok": True}


@app.get("/tonconnect-manifest.json")
async def manifest():
    url = os.environ["MINI_APP_URL"].rstrip("/")
    return dict(name="AdMarket", url=url, iconUrl=url + "/icon.png")


@app.post("/api/network/{action}")
async def network_action(action: str, d: network.Input, uid: int = Depends(auth)):
    if action == "invite":
        return network.invite(uid)
    if action in ("rotate", "partner", "campaign"):
        limit(("network", uid), 12)
    return network.manage(uid, action, d)


@app.post("/api/moderation/{action}")
async def network_moderate(action: str, d: network.Input, uid: int = Depends(auth)):
    return network.moderate(uid, action, d)


def publisher(req, c):
    network.sandbox()
    auth_header = req.headers.get("authorization", "")
    require(auth_header.startswith("Bearer "), "Нужен API-ключ.")
    p = network.site_for(c, auth_header[7:])
    limit(("publisher", p["id"]), 120)
    return p


@app.post("/v1/ads")
async def ads(req: Request, d: network.RequestAd):
    with connection(True) as c:
        return network.request_ad(c, publisher(req, c), d, app.state.bot_name)


@app.post("/v1/test")
async def test_hook(req: Request):
    with connection(True) as c:
        p = publisher(req, c)
        limit(("test", p["id"]), 6)
        return network.event(c, p["id"], "integration.test")


@app.get("/v1/events")
async def pull(req: Request):
    with connection() as c:
        p = publisher(req, c)
        e = one(
            c,
            "SELECT body FROM webhooks WHERE site=? AND delivered IS NULL ORDER BY rowid LIMIT 1",
            p["id"],
        )
        if not e:
            return Response(status_code=204)
        return Response(
            e["body"], media_type="application/json", headers=network.sign(p, e["body"])
        )


@app.post("/v1/events/{eid}/ack")
async def acknowledge(eid: str, req: Request):
    require(re.fullmatch(r"[a-f0-9]{32}", eid))
    with connection(True) as c:
        return network.ack(c, publisher(req, c), eid)


@app.get("/v1/stats")
async def partner_stats(req: Request):
    with connection() as c:
        p = publisher(req, c)
        return dict(
            site=p["id"],
            mode="sandbox",
            risk=p["risk"],
            no_fill=p["no_fill"],
            **dict(one(c, "SELECT " + network.METRICS + " FROM sessions s WHERE site=?", p["id"])),
        )


app.mount("/", StaticFiles(directory=ROOT / "web/dist", html=True, check_dir=False), name="web")
