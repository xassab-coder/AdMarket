import { lazy, Suspense, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  House,
  ChartNoAxesCombined,
  UsersRound,
  PlugZap,
  LayoutGrid,
  Package,
  UserRound,
  Bell,
  ArrowUpRight,
  ShoppingBag,
  Megaphone,
  ArrowLeft,
  ChevronRight,
  Heart,
  Wallet,
  Headphones,
  ShieldCheck,
  ScrollText,
  Radio,
  Settings2,
  Expand,
  Clock3,
} from "lucide-react";
import {
  Act,
  api,
  Empty,
  flash,
  fmt,
  OrderRow,
  Pages,
  Props,
  Row,
  stamp,
  Status,
  statuses,
  tg,
  ton,
  useData,
} from "./shared";
import {
  Repeat,
  Catalog,
  Card,
  Channel,
  Order,
  Orders,
  Seller,
} from "./market";
import { Network, Referral } from "./network";
import { Admin } from "./admin";
import "./style.css";
const WalletPage = lazy(() => import("./wallet"));
const tabs = [
  ["home", "Главная", House],
  ["catalog", "Каталог", LayoutGrid],
  ["campaigns", "Кампании", ChartNoAxesCombined],
  ["orders", "Заказы", Package],
  ["profile", "Профиль", UserRound],
] as const;
function Home({ h, go }: Props) {
  return (
    <>
      <div className="hero">
        <div className="orb">
          <i />
          <i />
          <i />
          <div className="coin">
            <svg viewBox="0 0 64 64">
              <path d="M32 4Q34 4 36 9L43 22 58 24Q63 25 59 30L48 41 50 56Q50 61 45 58L32 51 18 58Q13 61 14 55L16 41 5 30Q1 25 7 24L21 22 28 8Q30 4 32 4Z" />
            </svg>
          </div>
        </div>
        <div className="balanceLabel">
          <Wallet size={18} />
          Тестовый баланс
        </div>
        <div className="amount">
          {ton(h.funds.available).split(" ")[0]} <span>TON</span>
        </div>
        <small>Только для тестирования</small>
        <div className="hold">
          <Clock3 size={15} />
          До конвертации <b>{fmt(h.funds.waiting)} ⭐</b>
        </div>
        <button onClick={() => go("wallet")}>
          Баланс и заработок <ArrowUpRight size={19} />
        </button>
      </div>
      <div className="actions">
        {[
          [ShoppingBag, "Купить рекламу", "catalog"],
          [Megaphone, "Продать рекламу", "seller"],
          [ChartNoAxesCombined, "Создать кампанию", "campaigns", 2],
          [PlugZap, "Подключить площадку", "campaigns", 3],
        ].map(([Icon, t, k, n]: any) => (
          <button key={t} onClick={() => go(k, n)}>
            <span className="sq">
              <Icon />
            </span>
            <ArrowUpRight size={18} />
            <b>{t}</b>
          </button>
        ))}
      </div>
      <div className="heading">
        <h2>Активные заказы</h2>
        <button className="link" onClick={() => go("orders")}>
          Все <ChevronRight size={16} />
        </button>
      </div>
      {h.active.length ? (
        h.active.map((o: Row) => <OrderRow key={o.id} o={o} go={go} />)
      ) : (
        <button className="row emptyrow" onClick={() => go("catalog")}>
          <span className="sq">
            <Package />
          </span>
          <div className="grow">
            <b>Пока нет заказов</b>
            <small>Выберите канал для рекламы</small>
          </div>
          <ChevronRight size={18} />
        </button>
      )}
      <div className="heading">
        <h2>Популярные площадки</h2>
        <button className="link" onClick={() => go("catalog")}>
          Все <ChevronRight size={16} />
        </button>
      </div>
      {h.popular.length ? (
        <div className="rail">
          {h.popular.map((c: Row) => (
            <Card c={c} go={go} key={c.chat_id} short />
          ))}
        </div>
      ) : (
        <button className="row emptyrow" onClick={() => go("seller")}>
          <span className="sq">
            <Radio />
          </span>
          <div className="grow">
            <b>Каталог пока пуст</b>
            <small>Добавить свою площадку</small>
          </div>
          <ChevronRight size={18} />
        </button>
      )}
    </>
  );
}
function Profile({ h, go, refresh }: Props) {
  const u = h.user;
  return (
    <>
      <h1>Профиль</h1>
      <section className="card">
        <div className="flex">
          <span className="avatar">{u.first_name[0]}</span>
          <div>
            <h3>{u.first_name}</h3>
            <small>ID {u.telegram_id}</small>
          </div>
        </div>
      </section>
      {[
        [Radio, "Мои каналы", "seller"],
        [UsersRound, "Приглашения", "invite"],
        [Heart, "Избранное", "catalog"],
        [Wallet, "Финансы и TON", "wallet"],
        [ScrollText, "История операций", "history"],
        [Headphones, "Поддержка", "support"],
        [ShieldCheck, "Правила и конфиденциальность", "rules"],
        ...(h.admin ? [[Settings2, "Управление", "admin"]] : []),
      ].map(([Icon, t, k]: any) => (
        <button
          className="row"
          key={k}
          onClick={() => go(k, k === "catalog" ? 1 : 0)}
        >
          <Icon />
          <b className="grow">{t}</b>
          <ChevronRight size={17} />
        </button>
      ))}
      <Act
        cls="row"
        fn={async () => {
          await api("alerts", { flag: !u.alerts });
          refresh();
        }}
      >
        <Bell />
        Напоминания · {u.alerts ? "включены" : "выключены"}
      </Act>
      <Act
        cls="danger"
        fn={async () => {
          if (
            confirm("Удалить профиль и площадки? Записи о сделках сохранятся.")
          ) {
            await api("delete");
            tg.close();
          }
        }}
      >
        Удалить аккаунт
      </Act>
    </>
  );
}
function More({
  page,
  id,
  refresh,
}: {
  page: string;
  id: number;
  refresh: () => void;
}) {
  const [offset, set] = useState(0);
  const r = useData(page, { offset });
  useEffect(() => {
    if (page === "notifications" && r.data) refresh();
  }, [r.data]);
  if (!r.data) return <Status error={r.error} />;
  const data =
    page === "notifications"
      ? r.data
      : [...r.data.operations, ...r.data.payments].sort((a, b) => b.ts - a.ts);
  return (
    <>
      <h1>{page === "notifications" ? "Уведомления" : "История операций"}</h1>
      {!data.length && <Empty title="Записей пока нет" />}
      {data.map((v: Row, i: number) => (
        <section key={i} className="card">
          <small>{stamp(v.ts)}</small>
          {v.body || (
            <>
              <b>
                {statuses[v.kind] || statuses[v.state]} ·{" "}
                {v.unit === "TEST"
                  ? v.amount + " тест."
                  : v.unit === "XTR"
                    ? v.amount + " ⭐"
                    : ton(v.nano ?? v.amount)}
              </b>
              <small>
                {v.address} {v.tx}
              </small>
            </>
          )}
        </section>
      ))}
      {page === "history" && (
        <Pages
          offset={offset}
          set={set}
          size={30}
          length={Math.max(r.data.operations.length, r.data.payments.length)}
        />
      )}
    </>
  );
}
function Support({ id }: Props) {
  const [text, set] = useState(id ? "Заказ №" + id + " · " : "");
  return (
    <>
      <h1>Поддержка</h1>
      <p>Опишите вопрос. Ответ придёт в Telegram.</p>
      <textarea value={text} rows={6} onChange={(e) => set(e.target.value)} />
      <Act
        fn={async () => {
          await api("support", { text });
          set("");
          flash("Обращение принято");
        }}
      >
        Отправить
      </Act>
    </>
  );
}
function Rules() {
  return (
    <>
      <h1>Правила сервиса</h1>
      <section className="card">
        <h3>Размещение</h3>
        <p>
          Покупатель отвечает за права на материал, содержание и маркировку.
          После согласования он оплачивает рекламу в Stars. Владелец канала
          сохраняет пост в топе час и в ленте сутки. В тестовом канале возможно
          ускорение до 1 и 5 минут.
        </p>
        <h3>Расчёты и споры</h3>
        <p>
          Доля продавца 90%, комиссия 10%. Сроки и курс указаны в финансах. До
          принятия или оплаты заказ можно отменить. При срыве публикации
          оформляем возврат. Во время размещения спор открывается в заказе. Bot
          API не подтверждает непрерывное присутствие поста и все удаления. При
          недостатке данных решение принимает администратор. По вопросам оплаты
          напишите /paysupport.
        </p>
        <h3>Конфиденциальность</h3>
        <p>
          Для выполнения заказа храним ID и имя Telegram, каналы, материалы,
          обращения, код приглашения, адрес кошелька и историю операций.
          Материал видят участники и модераторы, после публикации он публичен.
          Для обработки используем Telegram и TON API. Адрес и операции в
          блокчейне публичны. После расчётов можно удалить аккаунт в профиле.
          Данные сделок, журнал и резервные копии могут сохраняться. Вопросы о
          данных принимаем через поддержку. В тестовой сети заданий храним
          псевдоним пользователя и этапы задания. Площадка получает статус по
          номеру запроса.
        </p>
      </section>
    </>
  );
}
const pages: Row = {
  home: Home,
  campaigns: Network,
  invite: Referral,
  catalog: Catalog,
  orders: Orders,
  order: Order,
  channel: Channel,
  repeat: Repeat,
  seller: Seller,
  profile: Profile,
  wallet: WalletPage,
  admin: Admin,
  support: Support,
  rules: Rules,
};
const query = new URLSearchParams(location.search);
function App() {
  const [stack, setStack] = useState([
    { page: "home", id: 0 },
    ...(query.has("order")
      ? [{ page: "order", id: Number(query.get("order")) }]
      : query.get("page") === "admin"
        ? [{ page: "admin", id: 0 }]
        : []),
  ]);
  const { page, id } = stack.at(-1)!;
  const [h, home] = useState<Row>(),
    [notice, say] = useState(""),
    [err, error] = useState("");
  function refresh() {
    api("home")
      .then(home)
      .catch((e) => error(e.message));
  }
  const back = () => setStack((s) => (s.length > 1 ? s.slice(0, -1) : s));
  const go = (page: string, id = 0) => setStack((s) => [...s, { page, id }]);
  useEffect(() => {
    tg?.ready();
    tg?.expand();
    tg?.setHeaderColor?.("#0B1120");
    tg?.setBackgroundColor?.("#0B1120");
    refresh();
    function on(e: any) {
      say(e.detail);
    }
    function tap(e: MouseEvent) {
      if (
        (e.target as HTMLElement)?.closest("button") &&
        tg?.isVersionAtLeast?.("6.1")
      )
        tg.HapticFeedback.selectionChanged();
    }
    window.addEventListener("notice", on);
    window.addEventListener("click", tap);
    return () => {
      window.removeEventListener("notice", on);
      window.removeEventListener("click", tap);
    };
  }, []);
  useEffect(() => {
    const t = setTimeout(() => say(""), 3500);
    return () => clearTimeout(t);
  }, [notice]);
  useEffect(() => {
    window.scrollTo(0, 0);
    if (stack.length > 1) tg?.BackButton?.show();
    else tg?.BackButton?.hide();
    tg?.BackButton?.onClick(back);
    if (page === "home" && h) refresh();
    return () => tg?.BackButton?.offClick(back);
  }, [stack]);
  if (!h)
    return (
      <main>
        <img className="start" src="/ad.svg" />
        <Status error={err} />
        {err && (
          <p>
            Откройте меню вашего бота AdMarket в Telegram и нажмите «Открыть
            AdMarket».
          </p>
        )}
      </main>
    );
  const Page = pages[page],
    section =
      page === "order"
        ? "orders"
        : page === "channel"
          ? "catalog"
          : pages[page] &&
              ["home", "catalog", "campaigns", "orders"].includes(page)
            ? page
            : "profile";
  return (
    <>
      <main>
        <header>
          {stack.length > 1 && (
            <button aria-label="Назад" className="icon" onClick={back}>
              <ArrowLeft />
            </button>
          )}
          <button
            className="logo"
            onClick={() => setStack([{ page: "home", id: 0 }])}
          >
            <img src="/ad.svg" />
            Ad<span>Market</span>
          </button>
          {h.mode !== "live" && <span className="test">Тест</span>}
          <div className="grow" />
          {tg?.isVersionAtLeast?.("8.0") && (
            <button
              aria-label="Во весь экран"
              className="icon"
              onClick={() =>
                tg.isFullscreen ? tg.exitFullscreen() : tg.requestFullscreen()
              }
            >
              <Expand size={18} />
            </button>
          )}
          <button
            aria-label="Уведомления"
            className="icon bell"
            onClick={() => go("notifications")}
          >
            <Bell size={21} />
            {h.unread > 0 && <i />}
          </button>
        </header>
        <article key={page + id + ":" + h.user.telegram_id}>
          <Suspense fallback={<Status />}>
            {Page ? (
              <Page {...{ id, h, go, refresh, back }} />
            ) : (
              <More {...{ page, id, refresh }} />
            )}
          </Suspense>
        </article>
      </main>
      <nav>
        {tabs.map(([k, t, Icon]) => (
          <button
            key={k}
            className={section === k ? "active" : ""}
            onClick={() => {
              setStack([{ page: k, id: 0 }]);
              refresh();
            }}
          >
            <Icon />
            {t}
          </button>
        ))}
      </nav>
      {notice && (
        <div className="toast" role="status">
          {notice}
        </div>
      )}
    </>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
