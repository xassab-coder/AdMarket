import { useState, useEffect } from "react";
import {
  Heart,
  SlidersHorizontal,
  Search,
  ExternalLink,
  ImagePlus,
  Plus,
  ChevronRight,
  Pause,
  Play,
  Trash2,
  ArrowUpRight,
  Star,
} from "lucide-react";
import {
  Act,
  api,
  Empty,
  flash,
  fmt,
  Image,
  OrderRow,
  Pages,
  Price,
  Props,
  Row,
  Sheet,
  stamp,
  Status,
  statuses,
  tg,
  useData,
  Go,
} from "./shared";
const metrics: Record<string, string> = {
  stars: "Цена в Stars",
  subscribers: "Подписчики",
  avg_views: "Охват",
  err: "ERR, %",
  cpm: "CPM, ⭐",
  rating: "Рейтинг",
};
function Facts({ c }: { c: Row }) {
  return (
    <div className="facts">
      {Object.entries(metrics)
        .slice(1)
        .map(([k, v]) => (
          <div key={k}>
            <small>{v}</small>
            <b>{c[k] == null ? "—" : fmt(c[k])}</b>
          </div>
        ))}
      <div>
        <small>Заказы</small>
        <b>{c.completed}</b>
      </div>
    </div>
  );
}
function Name({ c }: { c: Row }) {
  return (
    <div className="flex">
      <Image id={c.has_avatar ? c.chat_id : 0} label={c.title} />
      <div className="grow">
        <h3>{c.title}</h3>
        <small>
          {c.category} · @{c.username}
        </small>
      </div>
    </div>
  );
}
export function Card({
  c,
  go,
  short = false,
}: {
  c: Row;
  go: Go;
  short?: boolean;
}) {
  const [fav, set] = useState(!!c.favorite);
  return (
    <section className={short ? "card compact" : "card"}>
      <div className="flex">
        <div className="grow">
          <Name c={c} />
        </div>
        <Act
          cls={"icon " + (fav ? "heart" : "")}
          fn={async () => {
            await api("favorite", { id: c.chat_id, flag: !fav });
            set(!fav);
          }}
        >
          <Heart fill={fav ? "currentColor" : "none"} />
        </Act>
      </div>
      {short ? (
        <small>
          {fmt(c.subscribers)} подписчиков ·{" "}
          {c.rating ? fmt(c.rating) + " из 5" : "Нет оценок"}
        </small>
      ) : (
        <Facts c={c} />
      )}
      <div className="between">
        <Price value={c.stars} />
        <button className="link" onClick={() => go("channel", c.chat_id)}>
          Подробнее <ChevronRight size={17} />
        </button>
      </div>
    </section>
  );
}
export function Catalog({ h, go, id }: Props) {
  const [text, search] = useState(""),
    [category, choose] = useState(""),
    [sort, order] = useState(""),
    [values, set] = useState<Row>({}),
    [open, toggle] = useState(false),
    [offset, page] = useState(0);
  const r = useData("catalog", {
    text,
    category,
    sort,
    offset,
    values,
    flag: !!id,
  });
  return (
    <>
      <h1>{id ? "Избранное" : "Каталог"}</h1>
      <div className="flex">
        <label className="search">
          <Search />
          <input
            placeholder="Канал или @username"
            value={text}
            onChange={(e) => {
              search(e.target.value);
              page(0);
            }}
          />
        </label>
        <button
          aria-label="Фильтры"
          className="sq"
          onClick={() => toggle(true)}
        >
          <SlidersHorizontal />
        </button>
      </div>
      <div className="chips">
        {["", ...h.categories].map((c) => (
          <button
            key={c}
            className={category === c ? "on" : ""}
            onClick={() => {
              choose(c);
              page(0);
            }}
          >
            {c || "Все темы"}
          </button>
        ))}
      </div>
      <select
        value={sort}
        onChange={(e) => {
          order(e.target.value);
          page(0);
        }}
      >
        {Object.entries({
          "": "Сначала дешевле",
          expensive: "Сначала дороже",
          popular: "Популярные",
          subs: "Больше подписчиков",
          reach: "Выше охват",
          err: "Выше ERR",
          cpm: "Ниже CPM",
          rating: "Выше рейтинг",
        }).map(([k, v]) => (
          <option key={k} value={k}>
            {v}
          </option>
        ))}
      </select>
      {open && (
        <Sheet close={() => toggle(false)}>
          <h2>Фильтры</h2>
          {Object.entries(metrics).map(([k, v]) => (
            <label key={k}>
              {v}
              <div className="flex">
                {["Min", "Max"].map((suffix, i) => (
                  <input
                    key={i}
                    type="number"
                    min="0"
                    placeholder={i ? "До" : "От"}
                    value={values[k + suffix] ?? ""}
                    onChange={(e) => {
                      let next = { ...values };
                      if (e.target.value)
                        next[k + suffix] = Number(e.target.value);
                      else delete next[k + suffix];
                      set(next);
                      page(0);
                    }}
                  />
                ))}
              </div>
            </label>
          ))}
          <div className="flex">
            <button
              className="soft"
              onClick={() => {
                set({});
                page(0);
              }}
            >
              Сбросить
            </button>
            <button className="primary" onClick={() => toggle(false)}>
              Показать
            </button>
          </div>
        </Sheet>
      )}
      {!r.data ? (
        <Status error={r.error} />
      ) : (
        <>
          {r.data.map((c: Row) => (
            <Card key={c.chat_id} c={c} go={go} />
          ))}
          {!r.data.length && (
            <Empty
              title={
                id ? "Нет избранных площадок" : "Подходящих площадок пока нет"
              }
            />
          )}
          <Pages length={r.data.length} offset={offset} set={page} />
          <small>Прочерк означает, что показатель недоступен.</small>
        </>
      )}
    </>
  );
}
const dayNow = () => new Date(Date.now() + 10800000).toISOString().slice(0, 10);
export function Material({
  m,
  id,
  src,
}: {
  m: Row;
  id?: number;
  src?: string;
}) {
  return (
    <section className="card preview">
      {src ? (
        m.kind === "video" ? (
          <video playsInline controls src={src} />
        ) : (
          <img src={src} />
        )
      ) : (
        id && m.kind !== "text" && <Image kind={m.kind} id={id} />
      )}
      <p>
        {!m.production && "[ТЕСТОВАЯ РЕКЛАМА]\n"}
        {m.text}
      </p>
      {m.buttons?.map(([label, url]: string[], i: number) => (
        <a key={i} className="soft" href={url} rel="noreferrer" target="_blank">
          {label}
          <ArrowUpRight size={16} />
        </a>
      ))}
    </section>
  );
}
export function Repeat(props: Props) {
  const { data, error } = useData("order", { id: props.id });
  if (!data) return <Status error={error} />;
  return <Channel {...props} id={data.channel_id} previous={data.material} />;
}
export function Channel({ id, h, go, previous }: Props & { previous?: Row }) {
  const { data: c, error } = useData("channel", { id });
  const [buy, set] = useState(!!previous),
    [day, date] = useState(dayNow),
    [time, clock] = useState(""),
    [text, write] = useState<string>(previous?.text || ""),
    [links, buttons] = useState<string>(
      previous?.buttons?.map((b: string[]) => b.join(" | ")).join("\n") || "",
    ),
    [file, upload] = useState<File>(),
    [src, preview] = useState(""),
    [nonce] = useState(() => crypto.randomUUID()),
    [live, setLive] = useState<Row>(),
    [scheduleError, setScheduleError] = useState(""),
    [current, setCurrent] = useState(() => Date.now() / 1000),
    [uploaded, setUploaded] = useState<{ file: File; token: string }>();
  useEffect(() => {
    let active = true;
    const timer = setInterval(() => {
      setCurrent(Date.now() / 1000);
      api("availability", { id })
        .then((data) => {
          if (active) {
            setLive(data);
            setScheduleError("");
          }
        })
        .catch((e) => {
          if (active) setScheduleError(e.message);
        });
    }, 15000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [id]);
  useEffect(() => {
    if (!file) {
      preview("");
      return;
    }
    const v = URL.createObjectURL(file);
    preview(v);
    return () => URL.revokeObjectURL(v);
  }, [file]);
  if (!c) return <Status error={error} />;
  const schedule = live || c;
  const top = schedule.top,
    fast = top === 60;
  const tsOf = (t: string) => Date.parse(day + "T" + t + ":00+03:00") / 1000;
  const local = (ts: number) => new Date(ts * 1000 + 10800000).toISOString();
  const statusOf = (ts: number) => {
    if (!Number.isFinite(ts)) return "empty";
    if (ts <= current) return "past";
    if (schedule.slots.some((s: Row) => s.start < ts + top && s.finish > ts))
      return "busy";
    if (ts < current + schedule.earliest - schedule.server_now) return "soon";
    if (ts > current + schedule.latest - schedule.server_now) return "outside";
    return "free";
  };
  const labels: Record<string, string> = {
    free: "Свободно",
    busy: "Занято",
    past: "Прошло",
    soon: "Рано",
    outside: "Недоступно",
  };
  const reasons: Record<string, string> = {
    empty: "Выберите время публикации.",
    busy: "Это время занято другой рекламой. Выберите свободное.",
    past: "Это время уже прошло.",
    soon: "Слишком мало времени для согласования и оплаты.",
    outside: "Дата вне доступного периода бронирования.",
  };
  const selectedStatus = statusOf(tsOf(time));
  const refreshSchedule = async () => {
    try {
      const data = await api("availability", { id });
      setLive(data);
      setCurrent(Date.now() / 1000);
      setScheduleError("");
      return data;
    } catch (e: any) {
      setScheduleError(e.message);
      throw e;
    }
  };
  const nearest = async () => {
    const data = await refreshSchedule();
    if (data.next == null) {
      flash("Свободного времени пока нет.");
      return;
    }
    const value = local(data.next);
    date(value.slice(0, 10));
    clock(value.slice(11, 16));
  };
  const urls = links.split("\n").filter(Boolean);
  const submit = async () => {
    let token = "";
    if (file) {
      if (uploaded?.file === file) {
        token = uploaded.token;
      } else {
        const form = new FormData();
        form.append("file", file);
        token = (await api("upload", form)).token;
        setUploaded({ file, token });
      }
    }
    try {
      const res = await api("create", {
        id,
        nonce,
        ts: tsOf(time),
        text,
        buttons: urls,
        upload: token,
        price: c.stars,
      });
      go("order", res.id);
    } catch (e) {
      await refreshSchedule().catch(() => {});
      throw e;
    }
  };

  return (
    <>
      <section className="card">
        <Name c={c} />
        <p>{c.description || "Описание отсутствует"}</p>
        <a
          className="link"
          target="_blank"
          rel="noreferrer"
          href={"https://t.me/" + c.username}
        >
          Открыть канал <ExternalLink size={16} />
        </a>
        <Facts c={c} />
        <div className="between">
          <b>{fast ? "1/5 · минуты" : "1/24 · часы"}</b>
          <Price value={c.stars} />
        </div>
        <p>{c.terms || "Размещение без дополнительных условий"}</p>
        <small>
          Контроль выборочный. Если наблюдений недостаточно, заказ проверит
          модератор.
        </small>
        {!h.posting && (
          <em>Тестовые публикации отключены владельцем сервиса.</em>
        )}
        {!buy && h.posting && h.user.telegram_id !== c.owner_id && (
          <button className="primary" onClick={() => set(true)}>
            Купить рекламу
          </button>
        )}
      </section>
      {buy && (
        <section className="card">
          <h2>Материал</h2>
          {previous && (
            <em>
              Проверьте новую цену и время. Фото или видео нужно приложить
              заново.
            </em>
          )}
          <textarea
            rows={5}
            value={text}
            maxLength={file ? 1000 : 4070}
            onChange={(e) => write(e.target.value)}
            placeholder="Текст и ссылки"
          />
          <label className="soft">
            <ImagePlus size={19} />
            {file ? file.name : "Фото или видео до 10 МБ"}
            <input
              hidden
              type="file"
              accept="image/jpeg,image/png,video/mp4"
              onChange={(e) => upload(e.target.files?.[0])}
            />
          </label>
          {file && (
            <button className="link" onClick={() => upload(undefined)}>
              Убрать файл
            </button>
          )}
          <label>
            До 5 кнопок, по одной в строке
            <textarea
              rows={2}
              placeholder="Подробнее | https://example.com"
              value={links}
              onChange={(e) => buttons(e.target.value)}
            />
          </label>
          <h3>Предпросмотр</h3>
          <Material
            src={src}
            m={{
              kind: file?.type.startsWith("video") ? "video" : "photo",
              text,
              production: h.mode === "live",
              buttons: urls
                .map((v) => v.split("|").map((s) => s.trim()))
                .filter((v) => v[0] && /^https:\/\//.test(v[1])),
            }}
          />
        </section>
      )}
      <section className="card">
        <h2>Время публикации</h2>
        <label>
          По Москве
          <div className="flex">
            <input
              type="date"
              min={dayNow()}
              max={local(schedule.latest).slice(0, 10)}
              value={day}
              onChange={(e) => {
                date(e.target.value);
                clock("");
              }}
            />
            <input
              type="time"
              value={time}
              onChange={(e) => clock(e.target.value)}
            />
          </div>
        </label>
        <small>
          {fast
            ? "1 минута в топе, 5 минут в канале."
            : "1 час в топе, 24 часа в канале. Следующий пост можно разместить после окончания часа в топе."}
        </small>
        <div className="slot-legend">
          <span className="free">● Свободно</span>
          <span className="busy">● Занято</span>
          <span>● Прошло / недоступно</span>
        </div>
        <div className="slot-grid">
          {Array.from(
            { length: 24 },
            (_, i) => String(i).padStart(2, "0") + ":00",
          ).map((t) => {
            const status = statusOf(tsOf(t));
            return (
              <button
                type="button"
                className={"slot " + status + (t === time ? " selected" : "")}
                key={t}
                disabled={status !== "free" || !!scheduleError}
                aria-pressed={t === time}
                onClick={() => clock(t)}
              >
                <b>{t}</b>
                <small>{labels[status] || "Недоступно"}</small>
              </button>
            );
          })}
        </div>
        <Act cls="soft" fn={nearest}>
          Ближайшее свободное время
        </Act>
        <small>Можно указать другое время с точностью до минуты.</small>
        {scheduleError && (
          <p className="slot-warning" role="alert">
            Не удалось обновить календарь. {scheduleError}
          </p>
        )}
        {selectedStatus !== "free" && (
          <p className="slot-warning" role="status">
            {reasons[selectedStatus]}
          </p>
        )}
        {selectedStatus === "free" && (
          <small className="slot-confirm" role="status">
            Выбрано: {stamp(tsOf(time))} · свободно
          </small>
        )}
        {buy && (
          <>
            <div className="between">
              <b>Итого</b>
              <Price value={c.stars} />
            </div>
            <small>
              Одна тестовая оплата после согласования. Продавцу{" "}
              {(c.stars * 9) / 10} ⭐, комиссия {c.stars / 10} ⭐ уже включена.
            </small>
            <Act
              disabled={
                !h.posting ||
                selectedStatus !== "free" ||
                !!scheduleError ||
                (!text.trim() && !file) ||
                urls.length > 5
              }
              fn={submit}
            >
              Отправить заказ
            </Act>
          </>
        )}
      </section>
      <h2>Отзывы</h2>
      {!c.reviews.length && <Empty title="Отзывов пока нет" />}
      {c.reviews.map((v: Row, i: number) => (
        <section className="card" key={i}>
          <Price value={v.rating} />
          <p>{v.body}</p>
        </section>
      ))}
    </>
  );
}
export function Seller({ go, h }: Props) {
  const [form, set] = useState<Row>(),
    [offset, page] = useState(0),
    [day, date] = useState(dayNow),
    [version, reload] = useState(0);
  const mine = useData("channels", { offset }, version),
    schedule = useData(
      "calendar",
      { ts: Date.parse(day + "T00:00:00+03:00") / 1000 },
      version,
    );
  function update(k: string, value: any) {
    set({ ...form, [k]: value });
  }
  async function save() {
    await api(form!.id ? "edit" : "add", form!);
    set(undefined);
    reload(version + 1);
    flash("Площадка сохранена");
  }
  return (
    <>
      <h1>Мои каналы</h1>
      <div className="flex">
        <button
          className="primary"
          onClick={() =>
            set({ label: "", category: h.categories[0], text: "", price: 0 })
          }
        >
          <Plus />
          Добавить
        </button>
        <button className="soft" onClick={() => go("orders", 1)}>
          Продажи
        </button>
      </div>
      {form && (
        <Sheet close={() => set(undefined)}>
          <h2>{form.id ? "Условия" : "Новый канал"}</h2>
          <p>
            Назначьте {h.bot_name ? "@" + h.bot_name : "бота AdMarket"}{" "}
            администратором с правами публикации и удаления. Добавить канал
            может его владелец.
          </p>
          {!form.id && (
            <input
              placeholder="@username"
              onChange={(e) => update("label", e.target.value)}
            />
          )}
          <label>
            Категория
            <select
              value={form.category}
              onChange={(e) => update("category", e.target.value)}
            >
              {h.categories.map((v: string) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            Стоимость в Stars, шаг 10
            <input
              type="number"
              value={form.price || ""}
              step="10"
              onChange={(e) => update("price", Number(e.target.value))}
            />
          </label>
          <label>
            Условия размещения
            <textarea
              value={form.text}
              onChange={(e) => update("text", e.target.value)}
            />
          </label>
          <Act fn={save}>Сохранить</Act>
        </Sheet>
      )}
      {!mine.data ? (
        <Status error={mine.error} />
      ) : mine.data.length ? (
        mine.data.map((c: Row) => (
          <section className="card" key={c.chat_id}>
            <Name c={c} />
            <small>
              {statuses[c.status]} ·{" "}
              {c.paused
                ? "На паузе"
                : c.healthy
                  ? "Права проверены"
                  : "Проверьте права"}{" "}
              · ID {c.chat_id}
            </small>
            <div className="between">
              <Price value={c.stars} />
              <button
                className="link"
                onClick={() =>
                  set({
                    id: c.chat_id,
                    category: c.category,
                    text: c.terms,
                    price: c.stars || 0,
                  })
                }
              >
                Изменить
              </button>
              <Act
                cls="icon"
                fn={async () => {
                  await api("pause", { id: c.chat_id, flag: !c.paused });
                  reload(version + 1);
                }}
              >
                {c.paused ? <Play /> : <Pause />}
              </Act>
              <Act
                cls="icon"
                fn={async () => {
                  if (confirm("Убрать канал из каталога?")) {
                    await api("remove", { id: c.chat_id });
                    reload(version + 1);
                  }
                }}
              >
                <Trash2 />
              </Act>
            </div>
          </section>
        ))
      ) : (
        <Empty title="Добавьте первую площадку" />
      )}
      <Pages length={mine.data?.length} offset={offset} set={page} />
      <button className="soft" onClick={() => go("wallet")}>
        Кошелёк и заработок <ChevronRight />
      </button>
      <h2>Календарь размещений</h2>
      <input type="date" value={day} onChange={(e) => date(e.target.value)} />
      {schedule.data?.map((o: Row) => (
        <OrderRow key={o.id} o={o} go={go} />
      ))}
      {schedule.data?.length === 0 && (
        <Empty title="На этот день размещений нет" />
      )}
    </>
  );
}
export function Orders({ id, go }: Props) {
  const [flag, sell] = useState(!!id),
    [offset, page] = useState(0),
    [label, filter] = useState("");
  const { data, error } = useData("orders", { flag, offset, label });
  return (
    <>
      <h1>Заказы</h1>
      <div className="seg">
        {["Покупки", "Продажи"].map((t, i) => (
          <button
            className={flag === !!i ? "on" : ""}
            key={t}
            onClick={() => {
              sell(!!i);
              page(0);
            }}
          >
            {t}
          </button>
        ))}
      </div>
      <select
        value={label}
        onChange={(e) => {
          filter(e.target.value);
          page(0);
        }}
      >
        <option value="">Все статусы</option>
        {Object.entries(statuses)
          .filter(([k]) => k === k.toUpperCase())
          .map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
      </select>
      {!data ? (
        <Status error={error} />
      ) : data.length ? (
        data.map((o: Row) => <OrderRow o={o} go={go} key={o.id} />)
      ) : (
        <Empty title="Заказов пока нет" />
      )}
      <Pages length={data?.length} offset={offset} set={page} size={20} />
    </>
  );
}
export function Order({ id, h, go, refresh }: Props) {
  const [text, write] = useState(""),
    [rating, rate] = useState(5),
    [ver, reload] = useState(0);
  const { data: o, error } = useData("order", { id }, ver);
  if (!o) return <Status error={error} />;
  const buyer = o.buyer === h.user.telegram_id,
    seller = o.seller === h.user.telegram_id,
    stage = o.stage;
  const sync = () => {
    reload((v) => v + 1);
    refresh();
  };
  const run = async (action: string, data: Row = {}) => {
    await api(action, { id, ...data });
    sync();
  };
  const pay = async () => {
    const r = await api("invoice", { id });
    if (r.sandbox) {
      if (confirm("Провести тестовую оплату без списания Stars?"))
        await run("simulate");
    } else tg.openInvoice(r.link, () => setTimeout(sync, 1200));
  };
  return (
    <>
      <div className="between">
        <h1>Заказ №{id}</h1>
        <button className="link" onClick={sync}>
          Обновить
        </button>
      </div>
      <section className="card">
        <div className="between">
          <h3>@{o.username}</h3>
          <Price value={o.price} />
        </div>
        <em>{statuses[stage]}</em>
        <small>{stamp(o.ts)}</small>
        {o.reason && <p>{o.reason}</p>}
        <p>
          Платёж · {statuses[o.payment[0]?.state] || "Ожидается"}
          <br />
          Расчёт ·{" "}
          {o.settlement.length
            ? statuses[o.settlement[0].state] ||
              (o.settlement[0].batch ? "Доступен" : "Ожидает конвертации")
            : "До завершения"}
        </p>
        {o.mid && (
          <a
            href={"https://t.me/" + o.username + "/" + o.mid}
            target="_blank"
            rel="noreferrer"
          >
            Публикация ↗
          </a>
        )}
        {stage.startsWith("PENDING") && (
          <small>Срок до {stamp(o.deadline)}</small>
        )}
      </section>
      <Material id={id} m={o.material} />
      {buyer &&
        ["COMPLETED", "CANCELLED", "REJECTED", "REFUNDED", "EXPIRED"].includes(
          stage,
        ) && (
          <button className="soft" onClick={() => go("repeat", id)}>
            Повторить заказ
          </button>
        )}
      {seller && stage === "PENDING_APPROVAL" && (
        <>
          <small>К начислению {(o.price * 9) / 10} ⭐</small>
          <div className="flex">
            <Act fn={() => run("accept")}>Принять</Act>
            <Act cls="soft" fn={() => run("reject")}>
              Отклонить
            </Act>
          </div>
        </>
      )}
      {buyer && stage === "PENDING_PAYMENT" && (
        <Act fn={pay}>
          Оплатить {o.price} ⭐{h.mode !== "live" ? " · тест" : ""}
        </Act>
      )}
      {buyer && stage.startsWith("PENDING") && (
        <Act cls="soft" fn={() => run("cancel")}>
          Отменить заказ
        </Act>
      )}
      {stage === "MONITORING" && (seller || buyer) && (
        <>
          <textarea
            placeholder="Что произошло?"
            onChange={(e) => write(e.target.value)}
          />
          <Act cls="soft" fn={() => run("dispute", { text })}>
            Открыть спор
          </Act>
        </>
      )}
      {h.owner && stage === "SCHEDULED" && (
        <Act
          cls="danger"
          fn={async () => {
            if (confirm("Отменить публикацию и вернуть Stars?"))
              await run("admin/refund");
          }}
        >
          Возврат до публикации
        </Act>
      )}
      {h.owner && stage === "DISPUTED" && (
        <div className="flex">
          {[true, false].map((flag) => (
            <Act
              key={String(flag)}
              fn={async () => {
                if (confirm("Решение окончательное. Подтвердить?"))
                  await run("admin/resolve", { flag });
              }}
            >
              {flag ? "Начислить" : "Вернуть"}
            </Act>
          ))}
        </div>
      )}
      {buyer && stage === "COMPLETED" && !o.reviewed && (
        <section className="card">
          <div className="flex">
            {[1, 2, 3, 4, 5].map((v) => (
              <button className="icon" key={v} onClick={() => rate(v)}>
                <Star color="gold" fill={v <= rating ? "gold" : "none"} />
              </button>
            ))}
          </div>
          <textarea
            onChange={(e) => write(e.target.value)}
            placeholder="Как прошло размещение?"
          />
          <Act fn={() => run("review", { text, price: rating })}>
            Оставить отзыв
          </Act>
        </section>
      )}
      <h2>Хронология</h2>
      <section className="card">
        {o.history.map((v: Row) => (
          <div className="between" key={v.stage}>
            <b>{statuses[v.stage]}</b>
            <small>{stamp(v.ts)}</small>
          </div>
        ))}
      </section>
      <button className="soft" onClick={() => go("support", id)}>
        Поддержка
      </button>
    </>
  );
}
