import { useState } from "react";
import {
  Act,
  api,
  cfgLabels,
  Empty,
  flash,
  Pages,
  Props,
  Row,
  stamp,
  Status,
  statuses,
  ton,
  useData,
} from "./shared";
const sections: Row = {
  stats: "Обзор",
  users: "Пользователи",
  channels: "Модерация каналов",
  orders: "Заказы",
  disputes: "Споры",
  reviews: "Отзывы",
  entries: "Реестр",
  conversions: "Конвертации",
  unmatched: "Неопознанные возвраты",
  withdrawals: "Выплаты",
  refunds: "Возвраты",
  support: "Поддержка",
  settings: "Настройки",
  audit: "Действия",
  errors: "Ошибки",
  partners: "Боты и Mini Apps",
  campaigns: "Рекламные объявления",
  risk: "Проверка начислений",
  delivery: "Доставка событий",
  categories: "Категории",
  referrals: "Приглашения",
};
const fields: Row = {
  owner: "Владелец",
  handle: "Бот",
  hook: "Webhook",
  category: "Категория",
  reward: "Награда",
  risk: "Оценка риска",
  target: "Тип площадки или объект",
  budget: "Бюджет",
  price: "Цена",
  spent: "Расход",
  choices: "Варианты ответа",
  correct: "Верный вариант",
  url: "Ссылка",
  campaign: "Кампания",
  site: "Площадка",
  name: "Категория",
  invited: "Приглашения",
  answered: "Ответ",
  delivered: "Доставлено",
  attempts: "Попытки",
  sid: "Сессия",
  created: "Создано",
  active: "Включено",
  fee_pct: "Комиссия, %",
  cooldown: "Повтор через, ч",
  reference: "Номер операции",
  currency: "Валюта",
  rate: "Курс в нанотонах",
  rate_per: "Количество Stars",
  rounding: "Округление",
  first_name: "Имя",
  uid: "Пользователь",
  owner_id: "Владелец",
  title: "Канал",
  username: "Имя в Telegram",
  rating: "Оценка",
  stars: "Цена ⭐",

  reason: "Причина",
  body: "Текст",
  question: "Вопрос",
  kind: "Операция",
  unit: "Единица",
  amount: "Сумма",
  address: "Кошелёк",
  tx: "Хеш",
  expense_nano: "Расходы конвертации, нано",
  fee: "Удержано",
  network_fee: "Сеть",
  actor: "Администратор",

  action: "Действие",
  tries: "Попытки",
  paused: "Пауза",
  blocked: "Блокировка",
  status: "Модерация",
  state: "Состояние",
  stage: "Заказ",
  nano: "Сумма TON",
  ts: "Время",
};
function value(k: string, v: any) {
  if (k === "rounding") return ["Вниз", "К ближайшему", "Вверх"][v];
  if (k === "correct") return String(v + 1);
  if (k === "choices") return JSON.parse(v).join(" · ");
  if (["created", "answered", "delivered", "ts"].includes(k)) return stamp(v);
  if (k === "active") return v ? "Да" : "Нет";
  if (k === "kind" || k === "target")
    return (
      ({ bot: "Бот", mini: "Mini App", all: "Все" } as Row)[v] ||
      statuses[v] ||
      String(v)
    );
  if (["fee", "network_fee", "nano"].includes(k)) return ton(v);
  if (["blocked", "paused"].includes(k)) return v ? "Да" : "Нет";
  if (k === "action" && String(v).startsWith("setting:"))
    return cfgLabels[v.slice(8)];
  if (!["action", "state", "stage", "status", "kind"].includes(k))
    return String(v);
  return (
    statuses[v] ||
    (
      {
        block: "Блокировка",
        unblock: "Разблокировка",
        conversion: "Конвертация",
        paid: "Начисление",
        answer: "Ответ",
        "review:1": "Отзыв одобрен",
        "review:0": "Отзыв скрыт",
      } as Row
    )[v] ||
    String(v)
  );
}
export function Admin({ go, h }: Props) {
  const [section, choose] = useState(h.owner ? "stats" : "channels"),
    [offset, page] = useState(0),
    [version, reload] = useState(0),
    [edit, set] = useState<Row>({});
  const network = [
    "partners",
    "campaigns",
    "risk",
    "delivery",
    "categories",
    "referrals",
  ].includes(section);
  const { data: r, error } = useData(
    (network ? "moderation/" : "admin/") +
      (section === "settings" ? "stats" : section),
    { offset },
    version,
  );
  if (!h.admin) return <Empty title="Нет доступа" />;
  const run = async (path: string, data: Row) => {
    await api(
      (network || path === "notify" ? "moderation/" : "admin/") + path,
      data,
    );
    reload(version + 1);
    set({});
    flash("Сохранено");
  };
  return (
    <>
      <h1>Управление</h1>
      <select
        value={section}
        onChange={(e) => {
          choose(e.target.value);
          page(0);
          set({});
        }}
      >
        {Object.entries(sections)
          .filter(
            ([k]) =>
              h.owner ||
              ["reviews", "channels", "partners", "campaigns"].includes(k),
          )
          .map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
      </select>
      {!r ? (
        <Status error={error} />
      ) : section === "settings" ? (
        <section className="card">
          {Object.entries(cfgLabels)
            .filter(([k]) => k !== "sim_balance" || h.mode === "sandbox")
            .map(([k, v]) => (
              <label key={k}>
                {v}
                {["paused", "payout_stop", "referrals"].includes(k) ? (
                  <input
                    type="checkbox"
                    checked={!!(edit[k] ?? r.settings[k])}
                    onChange={(e) => set({ ...edit, [k]: +e.target.checked })}
                  />
                ) : (
                  <input
                    type="number"
                    value={edit[k] ?? r.settings[k]}
                    onChange={(e) =>
                      set({ ...edit, [k]: Number(e.target.value) })
                    }
                  />
                )}
              </label>
            ))}
          <Act fn={() => run("settings", { values: edit })}>Сохранить</Act>
        </section>
      ) : section === "stats" ? (
        <>
          <section className="card">
            <h2>Биржа</h2>
            {Object.keys(r.counts).map((k) => (
              <div key={k} className="between">
                {sections[k]}
                <b>{r.counts[k]}</b>
              </div>
            ))}
          </section>
          <section className="card">
            <h2>Telegram Stars</h2>
            {Object.entries({
              balance: "Баланс Telegram",
              expected_balance: "Остаток после конвертаций",
              delta: "Разница с Telegram",
              received: "Получено",
              held: "Заказы в работе",
              commission: "Комиссия",
              waiting: "Долг до конвертации",
              ready: "Срок ожидания истёк",
              available_xtr: "Доступно по данным владельца",
              recommended: "Рекомендовано вывести",
              gap: "Расхождение",
            }).map(([k, v]) => (
              <div key={k} className="between">
                <small>{v}</small>
                <b>{r.totals[k] ?? r.settings[k] ?? r[k] ?? "—"} ⭐</b>
              </div>
            ))}
            <Act
              cls="soft"
              disabled={
                !r.totals.ready ||
                !r.settings.rate ||
                !!r.totals.gap ||
                !!r.totals.nano_gap ||
                (h.mode === "telegram-test" && !r.totals.recommended)
              }
              fn={async () => {
                const price = r.totals.recommended || r.totals.ready;
                const text = prompt(
                  "Учитывайте только уже завершённую конвертацию. Сумма " +
                    price +
                    " ⭐ по " +
                    ton(r.settings.rate) +
                    " за " +
                    r.settings.rate_per +
                    " ⭐. Введите идентификатор тестовой партии",
                );
                if (!text) return;
                const cost = prompt(
                  "Расходы платформы при конвертации в нанотонах (отдельно от курса)",
                  "0",
                );
                if (cost === null) return;
                await run("convert", {
                  text,
                  price,
                  values: {
                    expense_nano: Number(cost),
                    rate_per: r.settings.rate_per,
                    rounding: r.settings.rounding,
                  },
                  ts: r.settings.rate,
                });
              }}
            >
              Учесть конвертацию
            </Act>
          </section>
          <section className="card">
            <h2>Тестовая сеть заданий</h2>
            <p>
              Оборот · {r.totals.test_network} тест.
              <br />
              Комиссия · {r.totals.test_commission} тест.
            </p>
          </section>
          <section className="card">
            <h2>Расчётный кошелёк</h2>
            <small>Расходы конвертации · {ton(r.totals.conversion_cost)}</small>
            <b>Результат в TON · {ton(r.totals.result_nano)}</b>
            <small>
              Комиссия в Stars учитывается отдельно. Валюты не складываются.
            </small>
            <small>
              Чистые расходы на отправку · {ton(r.totals.net_cost_nano)}
            </small>
            <small>{r.source || "Адрес не задан"}</small>
            <p>
              Баланс · {ton(r.ton)}
              <br />К выплате · {ton(r.totals.due)}
              <br />
              Дефицит ·{" "}
              {r.ton == null
                ? "—"
                : ton(
                    Math.max(0, r.totals.due + r.settings.reserve_nano - r.ton),
                  )}
              <br />
              Расхождение · {ton(r.totals.nano_gap)}
            </p>
            <Act
              cls="danger"
              fn={() => run("settings", { values: { payout_stop: 1 } })}
            >
              Остановить выплаты
            </Act>
          </section>
        </>
      ) : (
        <>
          {section === "categories" && (
            <Act
              fn={async () => {
                const category = prompt("Новая категория");
                if (category) await run("category", { category, flag: true });
              }}
            >
              Добавить категорию
            </Act>
          )}
          {!r.length && <Empty title="Нет записей" />}
          {r.map((v: Row, i: number) => (
            <section className="card" key={i}>
              <h3>
                {sections[section]} · №{v.id || "—"}
              </h3>
              {Object.entries(v)
                .filter(([k, x]) => !["id", "nonce"].includes(k) && x != null)
                .map(([k, x]) => (
                  <div key={k}>
                    <small>{fields[k]}</small>
                    <span>{value(k, x)}</span>
                  </div>
                ))}
              {section === "categories" && (
                <Act
                  cls="soft"
                  fn={() =>
                    run("category", { category: v.name, flag: !v.active })
                  }
                >
                  {v.active ? "Выключить" : "Включить"}
                </Act>
              )}
              {section === "users" && (
                <Act
                  cls="soft"
                  fn={async () => {
                    const body = prompt("Уведомление пользователю");
                    if (body && confirm("Отправить уведомление?"))
                      await run("notify", { id: v.id, body });
                  }}
                >
                  Уведомить
                </Act>
              )}
              {section === "partners" && (
                <>
                  <a
                    href={"https://t.me/" + v.handle}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Проверить описание бота ↗
                  </a>
                  {h.owner && !!v.risk && (
                    <Act cls="soft" fn={() => run("clear-risk", { id: v.id })}>
                      Снять риск после проверки
                    </Act>
                  )}
                </>
              )}
              {["partners", "campaigns", "risk"].includes(section) &&
                v.state !== "finished" && (
                  <div className="flex">
                    {[true, false].map((flag) => (
                      <Act
                        key={String(flag)}
                        cls={flag ? "primary" : "soft"}
                        fn={async () => {
                          const title =
                            section === "partners" && flag
                              ? prompt(
                                  "Введите код AM-… из описания. Для Mini App также проверьте запуск приложения из бота.",
                                )
                              : "";
                          if (title === null) return;
                          await run(
                            section === "risk"
                              ? "adjudicate"
                              : section === "partners"
                                ? "partner"
                                : "campaign",
                            { id: v.id, flag, title },
                          );
                        }}
                      >
                        {flag
                          ? section === "risk"
                            ? "Начислить"
                            : "Одобрить"
                          : "Отклонить"}
                      </Act>
                    ))}
                  </div>
                )}
              {["orders", "disputes"].includes(section) && (
                <button className="soft" onClick={() => go("order", v.id)}>
                  Просмотреть заказ
                </button>
              )}
              {section === "users" && (
                <Act
                  cls="soft"
                  fn={() => run("block", { id: v.id, flag: !v.blocked })}
                >
                  {v.blocked ? "Разблокировать" : "Заблокировать"}
                </Act>
              )}
              {["channels", "reviews"].includes(section) && (
                <div className="flex">
                  {[true, false].map((flag) => (
                    <Act
                      key={String(flag)}
                      cls="soft"
                      fn={() =>
                        run(section === "channels" ? "moderate" : "review", {
                          id: v.id,
                          flag,
                        })
                      }
                    >
                      {flag ? "Одобрить" : "Отклонить"}
                    </Act>
                  ))}
                </div>
              )}
              {section === "support" && (
                <Act
                  fn={async () => {
                    const text = prompt("Ответ");
                    if (text) await run("answer", { id: v.id, text });
                  }}
                >
                  Ответить
                </Act>
              )}
            </section>
          ))}
          <Pages length={r.length} offset={offset} set={page} size={20} />
        </>
      )}
    </>
  );
}
