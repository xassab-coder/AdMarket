from . import channels, finance, orders
from .config import admins, display, format_name, require
from .database import connection, one, read
from .finance import money
from .keyboards import BACK, decisions, nav, show


async def profile(m, uid):
    with connection() as db:
        available, held, earned = finance.balance(db, uid)
    rows = [[("История операций", "history:0"), ("Поддержка", "support")]]
    if uid in admins():
        rows.append([("Управление", "adm")])
    await show(
        m,
        f"👤 Личный кабинет · ID {uid}\n\nТестовые средства\nДоступно {money(available)}\n"
        f"В резерве {money(held)}\nЗаработок за всё время {money(earned)}\n\nПлатежи и вывод отключены.",
        rows,
    )


async def history(m, uid, off):
    rows = read("SELECT * FROM ledger WHERE uid=? ORDER BY id DESC LIMIT 6 OFFSET ?", uid, off)
    lines = ["Тестовые операции · доступно / резерв"]
    for r in rows[:5]:
        lines.append(
            f"{display(r['ts'])} · {finance.LABELS[r['kind']]}"
            + (f" №{r['oid']}" if r["oid"] else "")
            + f"\n{money(r['available'])} / {money(r['held'])}"
        )
    await show(m, "\n\n".join(lines), nav("history", off, rows) + [BACK])


async def catalog(m, uid, off, filters):
    data = channels.catalog(uid, off, **filters)
    labels = [
        str(filters.get("category", "Все темы")),
        channels.SORT[filters.get("sort", "cheap")][0],
    ]
    if "budget" in filters:
        labels.append("до " + money(filters["budget"]))
    if "query" in filters:
        labels.append("«" + filters["query"] + "»")
    texts = ["🛒 Купить рекламу · тест\n" + " · ".join(labels)]
    rows = []
    for i, c in enumerate(data[:3], 1):
        texts.append(f"{i}. " + channels.card(c))
        rows.append([(f"Заказать №{i} · @{c['username']}", f"buy:{c['chat_id']}")])
    if not data:
        texts.append("Нет подходящих площадок. Можно создать заявку на бирже.")
    rows += nav("catalog", off, data, 3) + [
        [("Поиск", "query"), ("Тема", "categories"), ("Бюджет", "budget")],
        [("Сортировка", "sort"), ("Сбросить", "reset")],
        [("＋ Заявка", "newrequest"), ("Мои заявки", "mine:0")],
    ]
    await show(m, "\n\n".join(texts), rows)


async def sell(m, uid, off=0):
    data = read(
        "SELECT * FROM channels WHERE owner_id=? ORDER BY created_at DESC,chat_id LIMIT 6 OFFSET ?",
        uid,
        off,
    )
    with connection() as db:
        earned = finance.balance(db, uid)[2]
    rows = [[("＋ Добавить канал", "add"), ("Биржа заявок", "board:0")]]
    for c in data[:5]:
        rows.append([(f"@{c['username']} · {status(c)}", f"my:{c['chat_id']}")])
    rows += nav("sell", off, data)
    await show(
        m,
        "💰 Продать рекламу\nВаш тестовый заработок "
        + money(earned)
        + "\n\n"
        + ("Ваши площадки" if data else "Добавьте публичный канал или посмотрите открытые заявки."),
        rows,
    )


def status(c):
    if c["status"] != "approved":
        return channels.LABELS[c["status"]]
    if c["paused"]:
        return "На паузе"
    return "Активна" if c["healthy"] else "Проверьте права бота"


async def my_channel(m, uid, cid):
    c = channels.channel(cid, uid)
    pause = ("Включить", f"resume:{cid}") if c["paused"] else ("На паузу", f"pause:{cid}")
    rows = [[("Изменить цену", f"price:{cid}"), pause]]
    if c["status"] == "rejected":
        rows.append([("Повторная модерация", f"resubmit:{cid}")])
    await show(
        m,
        channels.card(c)
        + f"\nID {cid} · {status(c)}\nПауза закрывает новые продажи. Принятые заказы сохраняются.",
        rows + [[("‹ Площадки", "sell:0")]],
    )


async def order_list(m, uid, off, mode="orders"):
    where, args = "WHERE stage IS NULL AND (buyer_id=? OR seller_id=?)", [uid, uid]
    title = "📦 Мои заказы"
    if mode != "orders":
        require(uid in admins())
        where, args, title = "WHERE stage IS NULL", [], "Все заказы"
        if mode == "disputes":
            where, title = (
                "WHERE stage IS NULL AND status IN ('review','dispute')",
                "Споры и ручная проверка",
            )
    data = read(f"SELECT * FROM orders {where} ORDER BY id DESC LIMIT 6 OFFSET ?", *args, off)
    rows = []
    for o in data[:5]:
        role = "Покупка" if o["buyer_id"] == uid else "Продажа"
        label = f"№{o['id']} · {orders.LABELS[o['status']]} · {money(o['price'])}"
        rows.append([((role + " · " if mode == "orders" else "") + label, f"order:{o['id']}")])
    rows += nav(mode, off, data)
    if mode != "orders":
        rows.append([("‹ Управление", "adm")])
    await show(m, title + " · тест" + ("" if data else "\nЗаписей пока нет."), rows)


async def order(m, uid, oid):
    o = orders.get(uid, oid)
    if o["stage"]:
        from .bot import mini_button

        return await m.answer(
            f"Заказ №{oid} · {o['price']} ⭐",
            reply_markup=mini_button("К заказу", f"/?order={oid}"),
        )
    admin = uid in admins()
    payout, fee = finance.parts(o["price"])
    text = (
        f"Заказ №{oid} · {orders.LABELS[o['status']]}\n@{o['username'] or '—'} · {format_name(o['top'])}\n"
        f"План · {display(o['scheduled'])}\nТестовая цена {money(o['price'])}\n"
        f"При выполнении продавцу {money(payout)}, комиссия {money(fee)}"
    )
    if o["published"]:
        text += f"\nОпубликовано {display(o['published'])}\nДо {display(o['published'] + o['duration'])}"
        if o["mid"]:
            text += f"\nhttps://t.me/{o['username']}/{o['mid']}"
    if o["cleanup"] == "done":
        text += "\nПост удалён ботом."
    elif o["cleanup"] in ("unknown", "manual"):
        text += "\nУдаление не подтверждено."
    if o["reason"]:
        text += "\n" + o["reason"]
    rows = [[("Посмотреть материал", f"material:{oid}")]]
    if o["status"] == "pending":
        if uid == o["seller_id"]:
            rows = decisions(oid) + rows
        elif uid == o["buyer_id"]:
            rows.append([("Отменить заказ", f"cancel:{oid}")])
    if o["status"] in ("live", "closing") and uid in (o["buyer_id"], o["seller_id"]):
        rows.append([("Открыть спор", f"dispute:{oid}")])
    if admin:
        text += f"\nПокупатель {o['buyer_id']} · продавец {o['seller_id']}\nКанал {o['channel_id']}"
        if o["last_ok"]:
            text += f"\nПоследнее наблюдение {display(o['last_ok'])}"
        if o["status"] in finance.FROZEN:
            rows.append(
                [
                    ("Вернуть покупателю", f"adm:ask:refund:{oid}"),
                    ("Начислить продавцу", f"adm:ask:paid:{oid}"),
                ]
            )
        rows.append([("‹ Управление", "adm")])
    await show(m, text, rows + [[("‹ Мои заказы", "orders:0")]])


async def requests(m, uid, mode, off):
    where, args = (
        ("buyer_id=?", [uid])
        if mode == "mine"
        else (
            "status='open' AND buyer_id!=? AND buyer_id NOT IN (SELECT uid FROM blocked_users)",
            [uid],
        )
    )
    data = read(
        f"SELECT * FROM ad_requests WHERE {where} ORDER BY id DESC LIMIT 6 OFFSET ?",
        *args,
        off,
    )
    rows = []
    for r in data[:5]:
        label = f"№{r['id']} · {r['category']} · {money(r['budget'])}"
        if r["status"] != "open":
            label += " · закрыта"
        rows.append([(label, f"request:{r['id']}")])
    rows += nav(mode, off, data)
    rows.append(
        [("＋ Заявка", "newrequest"), ("‹ Каталог", "catalog:0")]
        if mode == "mine"
        else [("‹ Площадки", "sell:0")]
    )
    await show(
        m,
        ("Мои заявки" if mode == "mine" else "Биржа заявок")
        + " · тест"
        + ("" if data else "\nПока пусто."),
        rows,
    )


def request(uid, rid):
    with connection() as db:
        r = one(db, "SELECT * FROM ad_requests WHERE id=?", rid)
        require(r and (uid == r["buyer_id"] or r["status"] == "open"))
        from .database import allowed

        allowed(db, r["buyer_id"])
        return r


async def request_card(m, uid, rid):
    r = request(uid, rid)
    mine = uid == r["buyer_id"]
    rows = [[("Материал", f"sample:{rid}")]]
    if mine:
        rows[0].append(("Отклики", f"offers:{rid}:0"))
        if r["status"] == "open":
            rows.append([("Закрыть заявку", f"close:{rid}")])
    else:
        rows.append([("Предложить площадку", f"pick:{rid}:0")])
    rows.append([("‹ Заявки", "mine:0" if mine else "board:0")])
    await show(
        m,
        f"Заявка №{rid} · {r['category']} · до {money(r['budget'])} (тест)\n"
        + ("Открыта" if r["status"] == "open" else "Закрыта")
        + "\n"
        + (r["description"][:500] or "Медиа без подписи"),
        rows,
    )


async def offers(m, uid, rid, off, pick):
    r = request(uid, rid)
    if pick:
        require(uid != r["buyer_id"])
        data = read(
            channels.INFO
            + " WHERE c.owner_id=? AND price_kopecks<=? AND "
            + channels.AVAILABLE
            + " ORDER BY c.chat_id LIMIT 4 OFFSET ?",
            uid,
            r["budget"],
            off,
        )
        text = "Выберите канал. Нажатие отправит предложение по указанной тестовой цене."
    else:
        require(uid == r["buyer_id"])
        data = read(
            "SELECT a.id AS aid,a.price,"
            + channels.WITH_STATS
            + " JOIN ad_offers a ON a.channel_id=c.chat_id WHERE a.request_id=? AND c.owner_id=a.seller_id AND "
            + channels.AVAILABLE
            + " ORDER BY a.id LIMIT 4 OFFSET ?",
            rid,
            off,
        )
        text = f"Отклики на заявку №{rid}"
    rows = []
    for c in data[:3]:
        price = c["price_kopecks" if pick else "price"]
        text += "\n\n" + channels.card(c, price)
        if r["status"] == "open":
            action = f"offer:{rid}:{c['chat_id']}:{price}" if pick else f"choose:{c['aid']}"
            rows.append([(("Предложить" if pick else "Выбрать") + f" @{c['username']}", action)])
    if not data:
        text += "\nНет доступных площадок."
    rows += nav(("pick" if pick else "offers") + f":{rid}", off, data, 3)
    await show(m, text, rows + [[("‹ К заявке", f"request:{rid}")]])
