import re

from .config import display, durations, format_name, moderators, require
from .database import allowed, audit, connection, notify, notify_admins, one
from .finance import money

CATEGORIES = [
    "Новости",
    "Бизнес",
    "Технологии и ИИ",
    "Образование",
    "Юмор",
    "Игры",
    "Спорт",
    "Городские каналы",
    "Другое",
]
LABELS = {"pending": "На модерации", "approved": "Одобрена", "rejected": "Отклонена"}
SORT = {
    "cheap": ("Цена ↑", "price_kopecks"),
    "high": ("Цена ↓", "price_kopecks DESC"),
    "aud": ("Подписчики", "subscribers DESC"),
    "views": ("Охват", "avg_views DESC"),
    "cpm": ("CPM", "COALESCE(1.0*price_kopecks/NULLIF(avg_views,0),1e20)"),
}
WITH_STATS = """c.*,s.avg_views,s.samples,s.updated_at FROM channels c
 LEFT JOIN channel_stats s ON s.chat_id=c.chat_id"""
INFO = "SELECT " + WITH_STATS
AVAILABLE = """c.removed=0 AND c.status='approved' AND c.paused=0 AND c.healthy=1
 AND c.owner_id NOT IN (SELECT uid FROM blocked_users)"""


def parse_price(text):
    require(
        re.fullmatch(r"[0-9]{1,7}(?:[.,][0-9]{1,2})?", text),
        "Введите рубли, например 500 или 500,50.",
    )
    rub, _, kop = text.replace(",", ".").partition(".")
    price = int(rub) * 100 + int(kop.ljust(2, "0"))
    require(10000 <= price <= 100000000, "Допустимая сумма от 100 до 1 000 000 ₽.")
    return price


async def verify(bot, ref, owner):
    chat = await bot.get_chat(ref)
    require(
        chat.type == "channel"
        and chat.username
        and re.fullmatch(r"[a-zA-Z0-9_]{1,32}", chat.username),
        "Нужен публичный Telegram-канал.",
    )
    require(not isinstance(ref, int) or chat.id == ref, "Канал изменился.")
    member = await bot.get_chat_member(chat.id, bot.id)
    require(
        member.status == "administrator"
        and member.can_post_messages
        and member.can_delete_messages,
        "Дайте боту права администратора на публикацию и удаление сообщений.",
    )
    creator = await bot.get_chat_member(chat.id, owner)
    require(creator.status == "creator", "Только владелец канала может управлять площадкой.")
    return chat


async def add(bot, uid, cid, category, price):
    require(category in CATEGORIES and 10000 <= price <= 100000000)
    chat = await verify(bot, cid, uid)
    count = await bot.get_chat_member_count(cid)
    with connection(True) as db:
        allowed(db, uid)
        cur = db.execute(
            """INSERT INTO channels(chat_id,owner_id,title,username,subscribers,category,price_kopecks)
            VALUES(?,?,?,?,?,?,?) ON CONFLICT(chat_id) DO NOTHING""",
            (
                cid,
                uid,
                chat.title or chat.username,
                chat.username,
                count,
                category,
                price,
            ),
        )
        require(cur.rowcount, "Площадка уже зарегистрирована.")
        notify_admins(db, f"Новая площадка @{chat.username} ожидает модерации. /admin")


def channel(cid, owner=None):
    with connection() as db:
        row = one(db, INFO + " WHERE c.chat_id=?", cid)
        require(row and (owner is None or row["owner_id"] == owner))
        return row


async def change(bot, uid, cid, action, price=None):
    row = channel(cid, uid)
    if action != "pause":
        await verify(bot, cid, uid)
    with connection(True) as db:
        allowed(db, uid)
        if action == "price":
            require(10000 <= price <= 100000000)
            db.execute(
                "UPDATE channels SET price_kopecks=? WHERE chat_id=? AND owner_id=?",
                (price, cid, uid),
            )
        elif action in ("pause", "resume"):
            db.execute(
                "UPDATE channels SET paused=?,checked=0 WHERE chat_id=? AND owner_id=?",
                (int(action == "pause"), cid, uid),
            )
        elif action == "resubmit":
            require(row["status"] == "rejected")
            require(
                db.execute(
                    "UPDATE channels SET status='pending' WHERE chat_id=? AND owner_id=? AND status='rejected'",
                    (cid, uid),
                ).rowcount
            )
            notify_admins(db, f"Повторная модерация @{row['username']}. /admin")
        else:
            require(False)


async def moderate(bot, uid, cid, approve):
    require(uid in moderators(), "Нет доступа.")
    row = channel(cid)
    require(row["status"] != ("approved" if approve else "rejected"))
    if approve:
        chat = await verify(bot, cid, row["owner_id"])
        count = await bot.get_chat_member_count(cid)
    with connection(True) as db:
        allowed(db, uid)
        if approve:
            allowed(db, row["owner_id"])
            db.execute(
                "UPDATE channels SET subscribers=?,title=?,username=?,checked=0,healthy=1 WHERE chat_id=?",
                (count, chat.title or chat.username, chat.username, cid),
            )
        status = "approved" if approve else "rejected"
        require(
            db.execute(
                "UPDATE channels SET status=? WHERE chat_id=? AND status=? AND owner_id=?",
                (status, cid, row["status"], row["owner_id"]),
            ).rowcount
        )
        audit(db, uid, cid, status)
        notify(db, row["owner_id"], f"Площадка @{row['username']} · {LABELS[status]}")


def catalog(uid, offset=0, query="", category=None, budget=None, sort="cheap"):
    require(sort in SORT and 0 <= offset <= 10000000 and len(query) <= 80)
    sql = INFO + " WHERE " + AVAILABLE + " AND c.stars IS NULL AND c.owner_id!=?"
    args = [uid]
    if category:
        require(category in CATEGORIES)
        sql += " AND category=?"
        args.append(category)
    if query:
        sql += " AND (instr(fold(title),?)>0 OR instr(fold(username),?)>0)"
        args.extend([query.casefold().lstrip("@")] * 2)
    if budget is not None:
        sql += " AND price_kopecks<=?"
        args.append(budget)
    with connection() as db:
        return db.execute(
            sql + " ORDER BY " + SORT[sort][1] + ",c.chat_id LIMIT 4 OFFSET ?",
            (*args, offset),
        ).fetchall()


def card(c, price=None):
    price = price if price is not None else c["price_kopecks"]
    avg, n = c["avg_views"], c["subscribers"]
    views = err = cpm = "нет данных"
    if avg is not None:
        views = f"≈{avg:.1f} (постов {c['samples']})"
        if n:
            err = f"≈{avg / n * 100:.1f}%"
        if avg > 0:
            cpm = "≈" + money(round(price * 1000 / avg))
    return (
        f"📢 {c['title']} · https://t.me/{c['username']}\n"
        f"{c['category']} · подписчиков {n}\nСредние просмотры {views}\nERR {err} · CPM {cpm}\n"
        f"{format_name(durations(c['chat_id'])[0])} · {money(price)} (тест)"
        + (f"\nСтатистика за {display(c['updated_at'])}" if c["updated_at"] else "")
    )
