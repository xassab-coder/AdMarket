from app import database as db
from app import notifications, orders
from app.keyboards import BUY, ORDERS, PROFILE, SELL

from .support import ADMIN, BUYER, CID, OTHER, PRICE, SELLER, Case


def keys(method):
    return [b.callback_data for row in method.reply_markup.inline_keyboard for b in row]


class Interface(Case):
    async def test_full_path(self):
        menu = await self.ui(BUYER, "/start")
        self.assertEqual(
            [b.text for row in menu.reply_markup.keyboard for b in row],
            [BUY, SELL, ORDERS, PROFILE],
        )
        await self.ui(SELLER, SELL)
        await self.ui(SELLER, key="add")
        await self.ui(SELLER, "@testchannel")
        await self.ui(SELLER, key="theme:0")
        r = await self.ui(SELLER, "123,45")
        self.assertIn("На модерации", r.text)
        await self.ui(ADMIN, "/admin")
        await self.ui(ADMIN, key="adm:pending:0")
        await self.ui(ADMIN, key=f"adm:channel:{CID}")
        await self.ui(ADMIN, key=f"adm:approve:{CID}")
        r = await self.ui(BUYER, BUY)
        self.assertIn(f"buy:{CID}", keys(r))
        await self.ui(BUYER, key=f"buy:{CID}")
        await self.ui(BUYER, "Материал объявления")
        await self.ui(BUYER, key="buttons")
        await self.ui(BUYER, "Перейти | https://example.com")
        r = await self.ui(BUYER, key="later:2")
        key = keys(r)[0]
        self.assertTrue(key.startswith("submit:"))
        await self.ui(BUYER, key=key)
        await self.ui(BUYER, key=key)
        self.assertEqual(self.wallet()[1], PRICE)
        for _ in range(4):
            await notifications.tick(self.tg)
        calls = self.tg.sent("sendMessage", SELLER)
        self.assertIn("Материал объявления", calls[-2].text)
        self.assertEqual(keys(calls[-1]), ["accept:1", "reject:1"])
        self.assertIn("111,10", calls[-1].text)
        r = await self.ui(SELLER, key="accept:1")
        self.assertEqual(r.__api_method__, "editMessageText")
        self.assertIn("Запланирован", r.text)
        await self.ui(SELLER, key="reject:1")
        self.assertEqual(orders.get(BUYER, 1)["status"], "accepted")
        self.assertIn("order:1", keys(await self.ui(BUYER, ORDERS)))

    async def test_board_path(self):
        await self.add()
        await self.ui(BUYER, key="newrequest")
        await self.ui(BUYER, "Объявление")
        await self.ui(BUYER, key="topic:0")
        r = await self.ui(BUYER, "550")
        key = keys(r)[0]
        await self.ui(BUYER, key=key)
        await self.ui(BUYER, key=key)
        self.assertEqual(len(db.read("SELECT * FROM ad_requests")), 1)
        await self.ui(SELLER, key="board:0")
        await self.ui(SELLER, key="request:1")
        r = await self.ui(SELLER, key="pick:1:0")
        await self.ui(SELLER, key=keys(r)[0])
        r = await self.ui(BUYER, key="offers:1:0")
        self.assertIn("choose:1", keys(r))
        await self.ui(BUYER, key="choose:1")
        r = await self.ui(BUYER, key="later:10")
        await self.ui(BUYER, key=keys(r)[0])
        self.assertEqual(orders.get(BUYER, 1)["material"], "Объявление")

    async def test_controls(self):
        await self.add()
        self.order()
        for key in [
            "adm",
            "adm:users:0",
            "adm:block:101",
            "adm:approve:2",
            "adm:audit:0",
            "all:0",
            "disputes:0",
            "order:1",
            "material:1",
            "price:-10",
            "pause:-10",
            "accept:1",
            "cancel:1",
            "buy:---",
            "adm:confirm:refund:1",
            "history:-1",
            "sort:bad",
            "pick:99:2",
            "submit:bad",
        ]:
            await self.ui(OTHER, key=key)
        self.assertEqual(orders.get(BUYER, 1)["status"], "pending")
        self.assertFalse(db.read("SELECT * FROM blocked_users"))
        self.assertNotIn("adm", keys(await self.ui(OTHER, PROFILE)))
        for key in [
            "adm",
            "adm:users:0",
            "adm:user:404",
            "adm:channels:0",
            "adm:money",
            "adm:audit:0",
            "all:0",
            "disputes:0",
            "adm:pending:0",
            "adm:tickets:0",
        ]:
            await self.ui(ADMIN, key=key)
        await self.ui(ADMIN, key="adm:block:404")
        self.assertIn("заблокирован", (await self.ui(OTHER, key="sell:0")).text)
        await self.ui(ADMIN, key="adm:unblock:404")
        self.assertIn("канал", (await self.ui(OTHER, SELL)).text)

    async def test_admin_resolution(self):
        await self.live()
        await self.ui(BUYER, key="dispute:1")
        await self.ui(BUYER, "Спор о материале")
        self.assertEqual(self.row()["status"], "dispute")
        await self.ui(ADMIN, key="disputes:0")
        await self.ui(ADMIN, key="order:1")
        r = await self.ui(ADMIN, key="adm:ask:refund:1")
        await self.ui(ADMIN, key=keys(r)[0])
        self.assertEqual(self.row()["status"], "refund")
        await self.ui(ADMIN, key="adm:confirm:paid:1")
        self.assertEqual(self.wallet()[1], 0)

    async def test_support(self):
        await self.ui(BUYER, key="support")
        await self.ui(BUYER, "Нужна помощь")
        r = await self.ui(ADMIN, key="adm:ticket:1")
        self.assertIn("Нужна помощь", r.text)
        await self.ui(ADMIN, "Проверили")
        self.assertIn("Проверили", db.read("SELECT body FROM outbox WHERE uid=?", BUYER)[0][0])

    async def test_search_filters(self):
        await self.add()
        for key in ("reset", "sort", "sort:views", "categories", "filter:0", "query"):
            await self.ui(BUYER, key=key)
        await self.ui(BUYER, "Новости")
        await self.ui(BUYER, key="budget")
        r = await self.ui(BUYER, "100")
        self.assertNotIn(f"buy:{CID}", keys(r))
        self.assertIn(f"buy:{CID}", keys(await self.ui(BUYER, key="reset")))
