import { useEffect, useState } from "react";
import { Star, ChevronRight, X, Clock, AlertCircle } from "lucide-react";
export const tg = (window as any).Telegram?.WebApp;
export type Row = Record<string, any>;
export type Go = (page: string, id?: number) => void;
export type Props = {
  go: Go;
  id: number;
  h: Row;
  refresh: () => void;
  back: () => void;
};

export const statuses: Record<string, string> = {
  conversion_cost: "Расходы конвертации",
  ad_spend: "Расход сети",
  ad_fee: "Комиссия сети",
  ad_earned: "Доход сети",
  paused: "На паузе",
  active: "Активна",
  finished: "Завершена",
  review: "Проверка",
  CREATED: "Создан",
  PENDING_APPROVAL: "На согласовании",
  PENDING_PAYMENT: "Ждёт оплаты",
  PAID: "Оплачен",
  SCHEDULED: "Запланирован",
  PUBLISHED: "Опубликован",
  MONITORING: "Размещён",
  COMPLETED: "Выполнен",
  REFUNDED: "Возвращён",
  DISPUTED: "На проверке",
  REJECTED: "Отклонён",
  CANCELLED: "Отменён",
  FAILED: "Ожидает возврата",
  EXPIRED: "Срок истёк",
  queued: "В очереди",
  sent: "Проверяем перевод",
  done: "Выплачено",
  approved: "Одобрен",
  pending: "На модерации",
  rejected: "Отклонён",
  hidden: "Скрыт",
  held: "Оплачен",
  earned: "Начислен",
  refunded: "Возврат выполнен",
  received: "Оплата",
  commission: "Комиссия",
  seller: "Заработок",
  converted: "Конвертация",
  credit: "Зачислено",
  reserved: "В очереди",
  network: "Сетевая комиссия",
  withheld: "Удержано за перевод",
  refund: "Возврат",
};
export const cfgLabels: Record<string, string> = {
  referrals: "Приглашения",
  network_fee_pct: "Комиссия новых кампаний, % (0, 10, 20)",
  approval: "Согласование, сек.",
  payment: "Оплата, сек.",
  hold_days: "Ожидание, дней",
  change_delay: "Смена кошелька, сек.",
  paused: "Пауза продаж",
  payout_stop: "Стоп выплат",
  rate: "Курс, нанотонов",
  rate_per: "За сколько Stars",
  rounding: "Округление · 0 вниз, 1 ближайшее, 2 вверх",
  minimum: "Минимум, нано",
  maximum: "Максимум, нано",
  daily: "Суточный лимит, нано",
  reserve_nano: "Запас на газ, нано",
  seller_fee: "Удержание с продавца, нано",
  fragment_min: "Минимум Fragment, ⭐",
  available_xtr: "Доступно в Fragment, ⭐",
  sim_balance: "Тестовый баланс, нано",
  session: "Срок входа, сек.",
  remind: "Напоминание, сек.",
  lead: "Запас до публикации, сек.",
  fast_lead: "Запас для 1/5, сек.",
  late: "Опоздание, до 120 сек.",
  fast_late: "Опоздание 1/5, до 20 сек.",
  horizon_days: "Бронирование вперёд, дней",
};
export const stamp = (n: number) =>
  n
    ? new Date(n * 1000).toLocaleString("ru-RU", {
        timeZone: "Europe/Moscow",
        day: "numeric",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      }) + " МСК"
    : "—";
export const fmt = (n: number) =>
  n == null ? "—" : n.toLocaleString("ru-RU", { maximumFractionDigits: 2 });
export function ton(n: number) {
  if (n == null) return "Нет данных";
  const v = BigInt(n),
    abs = v < 0 ? -v : v;
  return (
    (v < 0 ? "−" : "") +
    String(abs / 1000000000n) +
    "," +
    String(abs % 1000000000n)
      .padStart(9, "0")
      .replace(/0{1,7}$/, "") +
    " TON"
  );
}
export function flash(message: string) {
  window.dispatchEvent(new CustomEvent("notice", { detail: message }));
}
export async function api(path: string, data: Row = {}, binary = false) {
  const form = data instanceof FormData;
  const resp = await fetch("/api/" + path, {
    method: "POST",
    headers: {
      "X-Telegram-Init-Data": tg?.initData || "",
      ...(form ? {} : { "content-type": "application/json" }),
    },
    body: form ? data : JSON.stringify(data),
  });
  if (!resp.ok)
    throw Error(
      (await resp.json().catch(() => ({}))).error || "Ошибка запроса",
    );
  return binary ? URL.createObjectURL(await resp.blob()) : await resp.json();
}
export function useData(action: string, data: Row = {}, version = 0) {
  const [state, set] = useState<{
    action?: string;
    data?: any;
    error?: string;
  }>({});
  const key = JSON.stringify(data);
  useEffect(() => {
    let active = true;
    set({});
    const timer = setTimeout(
      () =>
        api(action, JSON.parse(key))
          .then((data) => {
            if (active) set({ action, data });
          })
          .catch((e) => {
            if (active) set({ action, error: e.message });
          }),
      action === "catalog" ? 220 : 0,
    );
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [action, key, version]);
  return state.action === action ? state : {};
}
export function Status({ error }: { error?: string }) {
  return error ? <Empty title={error} /> : <div className="loader" />;
}
export function Empty({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty">
      <AlertCircle size={21} />
      <strong>{title}</strong>
      {hint && <small>{hint}</small>}
    </div>
  );
}
export function Image({
  id,
  label = "",
  kind = "avatar",
}: {
  id: number;
  label?: string;
  kind?: string;
}) {
  const [url, set] = useState("");
  useEffect(() => {
    if (!id) return;
    let active = true,
      src = "";
    api(kind === "avatar" ? "avatar" : "file", { id }, true)
      .then((v) => {
        src = v;
        if (active) set(v);
        else URL.revokeObjectURL(v);
      })
      .catch(() => {});
    return () => {
      active = false;
      URL.revokeObjectURL(src);
    };
  }, [id, kind]);
  if (kind === "avatar")
    return (
      <span className="avatar">
        {url ? <img src={url} /> : label.slice(0, 1)}
      </span>
    );
  if (!url)
    return <small>Загрузка медиа… Материал также доступен в чате</small>;
  return kind === "video" ? (
    <video controls playsInline src={url} />
  ) : (
    <img src={url} />
  );
}
export function Price({ value }: { value: number }) {
  return (
    <span className="price">
      <Star size={16} fill="#ffc85b" color="#ffc85b" />
      {fmt(value)}
    </span>
  );
}
export function OrderRow({ o, go }: { o: Row; go: Go }) {
  return (
    <button className="row" onClick={() => go("order", o.id)}>
      <span className="sq">
        <Clock />
      </span>
      <div className="grow">
        <b>
          №{o.id} · @{o.username}
        </b>
        <small>{stamp(o.scheduled)}</small>
        <em>{statuses[o.stage]}</em>
      </div>
      <Price value={o.price} />
      <ChevronRight size={17} />
    </button>
  );
}
export function Pages({
  length,
  offset,
  set,
  size = 12,
}: {
  length: number;
  offset: number;
  set: (n: number) => void;
  size?: number;
}) {
  return (
    <div className="flex">
      {offset > 0 && (
        <button className="soft" onClick={() => set(offset - size)}>
          Назад
        </button>
      )}
      {length === size && (
        <button className="soft" onClick={() => set(offset + size)}>
          Далее
        </button>
      )}
    </div>
  );
}
export function Sheet({
  close,
  children,
}: {
  close: () => void;
  children: React.ReactNode;
}) {
  return (
    <div className="shade" onClick={close}>
      <section className="sheet" onClick={(e) => e.stopPropagation()}>
        <button aria-label="Закрыть" className="icon close" onClick={close}>
          <X />
        </button>
        {children}
      </section>
    </div>
  );
}
export function Act({
  fn,
  children,
  disabled = false,
  cls = "primary",
}: {
  fn: () => Promise<any>;
  children: React.ReactNode;
  disabled?: boolean;
  cls?: string;
}) {
  const [busy, set] = useState(false);
  return (
    <button
      className={cls}
      disabled={disabled || busy}
      onClick={async () => {
        set(true);
        try {
          await fn();
        } catch (e: any) {
          flash(e.message);
        } finally {
          set(false);
        }
      }}
    >
      {busy ? "Подождите…" : children}
    </button>
  );
}
