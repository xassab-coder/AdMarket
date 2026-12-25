from . import channels, finance
from .config import admins, display, require
from .database import allowed, audit, connection, notify, notify_admins, one, read
from .finance import money
from .keyboards import nav, number, page, show

MENU = [
    [("Пользователи", "adm:users:0"), ("Заказы", "all:0")],
    [("Модерация", "adm:pending:0"), ("Площадки", "adm:channels:0")],
    [("Споры и проверка", "disputes:0"), ("Финансы", "adm:money")],
    [("Журнал", "adm:audit:0"), ("Поддержка", "adm:tickets:0")],
    [("‹ Кабинет", "profile")],
]
BACK = [("‹ Управление", "adm")]
ACTIONS = {
    "block": "блокировка",
    "unblock": "разблокировка",
    "approved": "площадка одобрена",
    "rejected": "площадка отклонена",
    "ok": "начисление",
    "paid": "начисление",
    "refund": "возврат",
    "answer": "ответ поддержки",
}


def block(actor, uid, blocked):
    require(
        actor in admins() and uid not in admins(),
        "Нельзя заблокировать администратора.",
    )
    with connection(True) as db:
        allowed(db, actor)
        require(one(db, "SELECT 1 FROM users WHERE telegram_id=?", uid))
        sql = (
            "INSERT OR IGNORE INTO blocked_users VALUES(?)"
            if blocked
            else "DELETE FROM blocked_users WHERE uid=?"
        )
        require(db.execute(sql, (uid,)).rowcount)
        audit(db, actor, uid, "block" if blocked else "unblock")


def ticket(uid, text, tid=None):
    require(3 <= len(text) <= 1000, "Введите сообщение от 3 до 1000 символов.")
    with connection(True) as db:
        allowed(db, uid)
        if tid is None:
            tid = db.execute("INSERT INTO tickets(uid,question) VALUES(?,?)", (uid, text)).lastrowid
            notify_admins(db, f"Новое обращение №{tid} в поддержку. /admin")
        else:
            require(uid in admins())
            r = one(db, "SELECT uid FROM tickets WHERE id=? AND answer IS NULL", tid)
            require(r)
            db.execute("UPDATE tickets SET answer=? WHERE id=?", (text, tid))
            notify(db, r[0], f"Ответ поддержки по обращению №{tid}\n{text}")
            audit(db, uid, tid, "answer")
        return tid


def summary():
    with connection() as db:
        held = one(db, "SELECT COALESCE(sum(held),0) FROM ledger")[0]
        totals = {
            r[0]: r[1] for r in db.execute("SELECT kind,sum(available) FROM ledger GROUP BY kind")
        }
        frozen = one(
            db,
            "SELECT COALESCE(sum(price),0) FROM orders WHERE status IN ('review','dispute')",
        )[0]
        paid, fee = totals.get("payout", 0), totals.get("fee", 0)
        return (
            "Финансы · только тестовые средства\n"
            f"Оборот завершённых заказов {money(paid + fee)}\nПродавцам {money(paid)}\nКомиссия {money(fee)}\n"
            f"Возвраты {money(totals.get('refund', 0))}\nВ резерве {money(held)}\nИз них заморожено {money(frozen)}"
        )


async def panel(m, uid, args, bot, state):
    require(uid in admins(), "Нет доступа.")
    await state.clear()
    rows = []
    match args:
        case []:
            with connection() as db:
                n = one(db, "SELECT count(*) FROM users")[0]
                failed = one(db, "SELECT count(*) FROM outbox WHERE tries>=12")[0]
                pending = one(db, "SELECT count(*) FROM channels WHERE status='pending'")[0]
                reviews = one(
                    db,
                    "SELECT count(*) FROM orders WHERE status IN ('review','dispute')",
                )[0]
            return await show(
                m,
                f"🛡 Управление · тест\nПользователей {n} · на модерации {pending}\n"
                f"На проверке {reviews} · уведомлений без доставки {failed}",
                MENU,
            )
        case ["money"]:
            text = summary()
        case [section, offset] if section in (
            "users",
            "channels",
            "pending",
            "tickets",
            "audit",
        ):
            off = page(offset)
            if section == "users":
                text = "Пользователи · нажмите для управления"
                data = read(
                    """SELECT u.*,b.uid FROM users u LEFT JOIN blocked_users b ON u.telegram_id=b.uid
                               ORDER BY u.telegram_id LIMIT 6 OFFSET ?""",
                    off,
                )
                for u in data[:5]:
                    rows.append(
                        [
                            (
                                ("🚫 " if u["uid"] else "")
                                + f"{u['first_name'][:25]} · {u['telegram_id']}",
                                f"adm:user:{u['telegram_id']}",
                            )
                        ]
                    )
            elif section == "tickets":
                text = "Неотвеченные обращения"
                data = read(
                    "SELECT * FROM tickets WHERE answer IS NULL ORDER BY id LIMIT 6 OFFSET ?",
                    off,
                )
                for r in data[:5]:
                    rows.append(
                        [
                            (
                                f"№{r['id']} · {r['question'][:40]}",
                                f"adm:ticket:{r['id']}",
                            )
                        ]
                    )
            elif section == "audit":
                text = "Журнал действий"
                data = read(
                    """SELECT actor,target,action,ts FROM admin_actions ORDER BY ts DESC,id DESC LIMIT 6 OFFSET ?""",
                    off,
                )
                for r in data[:5]:
                    text += f"\n{display(r['ts'])} · администратор {r['actor']}\n{ACTIONS.get(r['action'], 'Архивное действие')} · №{r['target']}"
            else:
                text = "На модерации" if section == "pending" else "Площадки"
                data = read(
                    "SELECT * FROM channels "
                    + ("WHERE status='pending'" if section == "pending" else "")
                    + " ORDER BY created_at DESC,chat_id LIMIT 6 OFFSET ?",
                    off,
                )
                for c in data[:5]:
                    rows.append(
                        [
                            (
                                f"@{c['username']} · {channels.LABELS[c['status']]}",
                                f"adm:channel:{c['chat_id']}",
                            )
                        ]
                    )
            if not data:
                text += "\nНет записей."
            rows += nav(f"adm:{section}", off, data)
        case ["ticket", key]:
            tid = number(key)
            data = read("SELECT * FROM tickets WHERE id=? AND answer IS NULL", tid)
            require(data)
            text = f"Обращение №{tid} · {data[0]['uid']}\n{data[0]['question']}\n\nПришлите ответ. /cancel — отмена."
            await state.set_data({"step": "reply", "tid": tid})
        case ["user", key]:
            target = number(key)
            users = read(
                "SELECT u.*,b.uid FROM users u LEFT JOIN blocked_users b ON u.telegram_id=b.uid WHERE u.telegram_id=?",
                target,
            )
            require(users)
            u = users[0]
            text = f"{u['first_name']} · {target}\n" + (
                "@" + u["username"] if u["username"] else "Без имени пользователя"
            )
            if target not in admins():
                rows.append(
                    [
                        ("Разблокировать", f"adm:unblock:{target}")
                        if u["uid"]
                        else ("Заблокировать", f"adm:block:{target}")
                    ]
                )
        case [kind, key] if kind in ("block", "unblock"):
            block(uid, number(key), kind == "block")
            text = "Пользователь " + ("заблокирован" if kind == "block" else "разблокирован")
        case ["channel", key]:
            c = channels.channel(number(key))
            text = channels.card(c) + f"\nВладелец {c['owner_id']} · {channels.LABELS[c['status']]}"
            if c["status"] != "approved":
                rows.append([("Одобрить", f"adm:approve:{key}")])
            if c["status"] != "rejected":
                rows.append([("Отклонить", f"adm:reject:{key}")])
        case [kind, key] if kind in ("approve", "reject"):
            await channels.moderate(bot, uid, number(key), kind == "approve")
            text = "Решение сохранено."
            rows.append([("Далее к модерации", "adm:pending:0")])
        case [stage, kind, key] if stage in ("ask", "confirm") and kind in (
            "paid",
            "refund",
        ):
            oid = number(key)
            if stage == "ask":
                text = (
                    f"Заказ №{oid}. Проверьте фактическое размещение и удаление поста. Подтвердить "
                    + ("начисление продавцу?" if kind == "paid" else "возврат покупателю?")
                )
                rows.append(
                    [
                        ("Подтверждаю", f"adm:confirm:{kind}:{oid}"),
                        ("Отмена", f"order:{oid}"),
                    ]
                )
            else:
                finance.resolve(uid, oid, kind == "paid")
                text = "Решение сохранено, участники получат уведомления."
        case _:
            require(False)
    await show(m, text, rows + [BACK])
