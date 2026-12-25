import { useState } from "react";
import {
  Boxes,
  ChartNoAxesCombined,
  CirclePlus,
  Copy,
  KeyRound,
  RadioTower,
  Send,
  ShieldCheck,
} from "lucide-react";
import {
  Act,
  api,
  Empty,
  flash,
  fmt,
  Props,
  Row,
  Status,
  statuses,
  useData,
} from "./shared";

const kind: Row = { bot: "Бот", mini: "Mini App", all: "Боты и Mini Apps" };
function CopyField({ name, text }: { name: string; text: string }) {
  return (
    <label>
      {name}
      <div className="flex">
        <input readOnly value={text} onFocus={(e) => e.target.select()} />
        <button
          className="icon"
          aria-label={"Скопировать " + name}
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(text);
              flash("Скопировано");
            } catch {
              flash("Выделите текст и скопируйте вручную");
            }
          }}
        >
          <Copy size={18} />
        </button>
      </div>
    </label>
  );
}
export function Referral({ h }: Props) {
  const { data, error } = useData("network/invite");
  if (!data) return <Status error={error} />;
  return (
    <>
      <h1>Приглашения</h1>
      <section className="card">
        <h2>Приглашено · {data.count || 0}</h2>
        {data.enabled && h.bot_name ? (
          <>
            <p>
              Засчитывается только первый запуск бота новым участником. Денежных
              бонусов нет.
            </p>
            <CopyField
              name="Ваша ссылка"
              text={"https://t.me/" + h.bot_name + "?start=ref_" + data.code}
            />
          </>
        ) : (
          <small>Приглашения недоступны</small>
        )}
      </section>
    </>
  );
}
function Editor({ site, h, go }: Props & { site: boolean }) {
  const [form, set] = useState<Row>(() => ({
    category: h.categories[0],
    target: site ? "bot" : "all",
    ...(site
      ? {}
      : { price: 10, budget: 100, cooldown: 24, nonce: crypto.randomUUID() }),
  }));
  const [answers, write] = useState(["", ""]);
  function bind(k: string, num = false) {
    return {
      value: form[k] ?? "",
      onChange: (e: any) =>
        set({ ...form, [k]: num ? Number(e.target.value) : e.target.value }),
    };
  }
  const valid = site
    ? !!form.reward
    : !!(
        form.body &&
        form.question &&
        answers.every((a) => a.trim()) &&
        form.price >= 10 &&
        form.price % 10 === 0 &&
        form.budget >= form.price &&
        form.budget % form.price === 0
      );
  return (
    <>
      <h1>{site ? "Подключить площадку" : "Новая кампания"}</h1>
      <section className="card">
        {site ? (
          <p>
            Для Mini App укажите её бота. Подтверждение проходит через код в
            описании. Токен BotFather остаётся у вас.
          </p>
        ) : (
          <>
            <em>CPA · ответ на вопрос</em>
            <p>
              Пользователь выбирает задание, получает объявление в AdMarket и
              отвечает один раз. В тесте расход учитывается после верного ответа
              и выдачи награды.
            </p>
          </>
        )}
        <label>
          {site ? "Имя бота" : "Название объявления"}
          <input
            {...bind("title")}
            maxLength={site ? 33 : 64}
            placeholder={site ? "@example_bot" : "Например, летний курс"}
          />
        </label>
        <label>
          Категория площадки
          <select {...bind("category")}>
            {h.categories.map((x: string) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <label>
          Где показывать
          <select {...bind("target")}>
            {(site ? ["bot", "mini"] : ["all", "bot", "mini"]).map((k) => (
              <option key={k} value={k}>
                {kind[k]}
              </option>
            ))}
          </select>
        </label>
        {site ? (
          <>
            <label>
              Награда за верный ответ
              <input
                {...bind("reward")}
                maxLength={80}
                placeholder="Одна попытка в игре"
              />
            </label>
            <label>
              Webhook · необязательно
              <input
                type="url"
                {...bind("url")}
                placeholder="https://example.org/hook"
              />
            </label>
            <small>
              Без URL получайте подписанные события через SDK. Для доставки на
              ваш сервер владелец AdMarket должен разрешить домен.
            </small>
          </>
        ) : (
          <>
            <label>
              Текст объявления
              <textarea rows={4} maxLength={850} {...bind("body")} />
            </label>
            <label>
              Ссылка · необязательно
              <input
                type="url"
                placeholder="https://example.org"
                {...bind("url")}
              />
            </label>
            <label>
              Вопрос по тексту
              <input {...bind("question")} maxLength={140} />
            </label>
            {answers.map((a, i) => (
              <label key={i}>
                {i ? "Другой ответ" : "Верный ответ"}
                <input
                  maxLength={48}
                  value={a}
                  onChange={(e) =>
                    write(answers.map((v, n) => (n === i ? e.target.value : v)))
                  }
                />
              </label>
            ))}
            <small>Перед показом варианты перемешиваются.</small>
          </>
        )}
      </section>
      {!site && (
        <section className="card">
          <h2>Тестовый бюджет</h2>
          <div className="flex">
            <label>
              Цена ответа
              <input
                type="number"
                step={10}
                min={10}
                {...bind("price", true)}
              />
            </label>
            <label>
              Бюджет
              <input
                type="number"
                step={form.price || 10}
                min={10}
                {...bind("budget", true)}
              />
            </label>
          </div>
          <label>
            Повтор для одного пользователя
            <select {...bind("cooldown", true)}>
              {[1, 6, 24, 72, 168].map((v) => (
                <option key={v} value={v}>
                  Через {v} ч
                </option>
              ))}
            </select>
          </label>
          <b>
            До {form.price ? Math.floor(form.budget / form.price) : 0}{" "}
            результатов
          </b>
          <small>
            Цена кратна 10, бюджет кратен цене. Комиссия {h.cfg.network_fee_pct}
            % входит в цену. Условные единицы без списания Stars.
          </small>
        </section>
      )}
      {!site && form.title && (
        <section className="card preview">
          <em>Предпросмотр · реклама</em>
          <h3>{form.title}</h3>
          <p>{form.body}</p>
          <b>{form.question}</b>
          {answers.map((a, i) => (
            <span className="soft" key={i}>
              {a}
            </span>
          ))}
        </section>
      )}
      <Act
        disabled={!valid || !form.title || !form.category}
        fn={async () => {
          await api(
            site ? "network/partner" : "network/campaign",
            site ? form : { ...form, choices: answers },
          );
          flash(
            site ? "Скопируйте код в описание бота" : "Отправлено на модерацию",
          );
          go("campaigns", site ? 1 : 0);
        }}
      >
        {site ? "Получить код" : "Отправить на модерацию"}
      </Act>
    </>
  );
}

function Metrics({ data, publisher }: { data: Row; publisher: boolean }) {
  return (
    <details className="metrics">
      <summary>
        {publisher ? "Кампания №" + data.campaign : "@" + data.handle} ·{" "}
        {data.billed} расч.
      </summary>
      {Object.entries({
        requested: "Запросы с объявлением",
        delivered: "Доставлено ботом",
        verified: "Верные ответы",
        rewarded: "Награда выдана",
        frozen: "На проверке",
        billed: "Учтено",
        ...(publisher ? { earned: "Заработок" } : { spend: "Расход" }),
      }).map(([k, v]) => (
        <div key={k} className="between">
          <small>{v}</small>
          <b>{fmt(data[k])}</b>
        </div>
      ))}
    </details>
  );
}
export function Network(props: Props) {
  const { h, go, id } = props;
  const [sites, tab] = useState(id === 1),
    [version, reload] = useState(0),
    [keys, save] = useState<Row>();
  const { data, error } = useData(
    h.mode === "sandbox" ? "network/overview" : "home",
    {},
    version,
  );
  const run = async (action: string, id: number) => {
    const result = await api("network/" + action, { id });
    save(result.key ? { id, ...result } : undefined);
    reload((x) => x + 1);
  };
  if (h.mode !== "sandbox")
    return (
      <Empty
        title="Сеть работает только в песочнице"
        hint="Для тестовых кампаний нужна отдельная база в режиме sandbox."
      />
    );
  if (!data) return <Status error={error} />;
  if (id === 2 || id === 3) return <Editor {...props} site={id === 3} />;
  const list: Row[] = sites ? data.sites : data.campaigns;
  return (
    <>
      <div className="between">
        <h1>Кампании</h1>
        <button className="link" onClick={() => reload((v) => v + 1)}>
          Обновить
        </button>
      </div>
      <div className="seg">
        {["Реклама", "Мои площадки"].map((label, i) => (
          <button
            key={i}
            className={+sites === i ? "on" : ""}
            onClick={() => {
              tab(!!i);
              save(undefined);
            }}
          >
            {label}
          </button>
        ))}
      </div>
      <button
        className="primary"
        onClick={() => go("campaigns", sites ? 3 : 2)}
      >
        <CirclePlus size={19} />
        {sites ? "Подключить площадку" : "Создать кампанию"}
      </button>
      <small>
        {sites
          ? "Доход в тестовых единицах. Оценка риска служит поводом для проверки."
          : "CPA за верный ответ. Бюджет тестовый. Показы, клики и подписки не тарифицируются."}
      </small>
      {!list.length && (
        <section className="empty">
          <span className="sq">
            {sites ? <RadioTower /> : <ChartNoAxesCombined />}
          </span>
          <h3>{sites ? "Нет подключённых площадок" : "Кампаний пока нет"}</h3>
          <p>
            {sites
              ? "Подключите бота или Mini App, чтобы выдавать добровольные задания."
              : "Выберите категорию и цену результата. Объявление увидят пользователи подходящих площадок."}
          </p>
        </section>
      )}
      {list.map((r) => (
        <section className="card" key={r.id}>
          <div className="flex">
            <span className="sq">{sites ? <Boxes /> : <Send />}</span>
            <div className="grow">
              <h3>{sites ? "@" + r.handle : r.title}</h3>
              <small>
                {r.category} · {kind[r.kind || r.target]}
              </small>
            </div>
            <em>{statuses[r.state] || r.state}</em>
          </div>
          {sites ? (
            <>
              <p>Награда · {r.reward}</p>
              {r.state !== "approved" ? (
                <>
                  <CopyField name="Код подтверждения" text={r.challenge} />
                  <small>
                    Добавьте код в публичное описание бота через BotFather.
                    Модератор сверит его. После подтверждения код можно убрать.
                  </small>
                </>
              ) : (
                <>
                  <small>
                    Без подходящей рекламы · {r.no_fill}. Риск · {r.risk} / 100
                    · {r.keyed ? "Ключ активен" : "Ключ не создан"}
                  </small>
                  <Act
                    cls="soft"
                    fn={async () => {
                      if (
                        !r.keyed ||
                        confirm(
                          "Отозвать старый ключ и заменить секрет подписи?",
                        )
                      )
                        await run("rotate", r.id);
                    }}
                  >
                    <KeyRound size={18} />
                    {r.keyed ? "Заменить ключ" : "Создать API-ключ"}
                  </Act>
                  {keys?.id === r.id && (
                    <>
                      <em>
                        Сохраните оба секрета на сервере. Они видны только
                        сейчас.
                      </em>
                      <CopyField name="API-ключ" text={keys!.key} />
                      <CopyField
                        name="Секрет подписи"
                        text={keys!.webhook_secret}
                      />
                      <button className="link" onClick={() => save(undefined)}>
                        Скрыть секреты
                      </button>
                    </>
                  )}
                  {!!r.keyed && (
                    <Act
                      cls="danger"
                      fn={async () => {
                        if (confirm("Остановить интеграцию?"))
                          await run("revoke", r.id);
                      }}
                    >
                      Отозвать ключ
                    </Act>
                  )}
                  <button className="link" onClick={() => go("wallet")}>
                    Финансы и выплаты →
                  </button>
                </>
              )}
            </>
          ) : (
            <>
              <p>{r.body}</p>
              <div className="between">
                <b>
                  {fmt(r.spent)} из {fmt(r.budget)}
                </b>
                <small>CPA · {fmt(r.price)}</small>
              </div>
              <progress max={r.budget} value={r.spent} />
              <small>
                Комиссия {r.fee_pct}% · повтор через {r.cooldown} ч
              </small>
              {["paused", "active"].includes(r.state) && (
                <div className="flex">
                  <Act
                    fn={() =>
                      run(r.state === "active" ? "pause" : "start", r.id)
                    }
                  >
                    {r.state === "active" ? "На паузу" : "Запустить"}
                  </Act>
                  <Act
                    cls="soft"
                    fn={async () => {
                      if (
                        confirm("Завершить без возможности повторного запуска?")
                      )
                        await run("finish", r.id);
                    }}
                  >
                    Завершить
                  </Act>
                </div>
              )}
            </>
          )}
          {data.stats
            .filter((s: Row) => s[sites ? "site" : "campaign"] === r.id)
            .map((s: Row) => (
              <Metrics
                key={s.site + "-" + s.campaign}
                data={s}
                publisher={sites}
              />
            ))}
        </section>
      ))}
      <div className="flex">
        <ShieldCheck size={18} />
        <small>
          Доставка сообщения не подтверждает просмотр человеком. Подписки и
          переходы за награду отключены.
        </small>
      </div>
    </>
  );
}
