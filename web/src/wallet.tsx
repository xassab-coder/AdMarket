import { TonConnectUIProvider, useTonConnectUI } from "@tonconnect/ui-react";
import { Act, api, flash, Props, stamp, ton } from "./shared";
function Connect({ refresh, h }: Props) {
  const [ui] = useTonConnectUI();
  return (
    <Act
      cls="soft"
      fn={async () => {
        if (ui.connected) await ui.disconnect();
        const { token } = await api("challenge");
        ui.setConnectionNetwork(h.mode === "live" ? "-239" : "-3");
        ui.setConnectRequestParameters({
          state: "ready",
          value: { tonProof: token },
        });
        const wallet = await ui.connectWallet();
        const item = wallet.connectItems?.tonProof;
        if (!item || !("proof" in item))
          throw Error("Кошелёк не подтвердил владение");
        await api("connect", {
          text: wallet.account.address,
          label: String(wallet.account.chain),
          proof: item.proof,
        });
        flash("Адрес подтверждён");
        refresh();
      }}
    >
      Подключить через TON Connect
    </Act>
  );
}
export default function Wallet(props: Props) {
  const { h, go, refresh } = props,
    c = h.cfg,
    w = h.wallet,
    f = h.funds;
  return (
    <>
      <h1>Финансы</h1>
      <em>
        {h.mode === "sandbox"
          ? "Песочница · все суммы тестовые, переводов нет. Единицы заданий приравнены к учебным Stars."
          : "Telegram Test · только тестовые Stars и TON testnet"}
      </em>
      <section className="card">
        <small>К выплате</small>
        <h1>{ton(f.available)}</h1>
        <p>Ожидает разблокировки и конвертации · {f.waiting} ⭐</p>
        {!!f.unlock && (
          <small>Ближайшая разблокировка · {stamp(f.unlock)}</small>
        )}
        <p>Ваша доля за всё время · {f.earned} ⭐</p>
        <button className="link" onClick={() => go("history")}>
          История операций и выплат →
        </button>
      </section>
      <section className="card">
        <h2>Кошелёк TON</h2>
        <small>
          {h.mode === "live" ? "Основная сеть" : "Тестовая сеть TON"}
        </small>
        <p>{w.address || "Подключите активный личный кошелёк"}</p>
        {w.valid_after > Date.now() / 1000 && (
          <small>Выплаты доступны после {stamp(w.valid_after)}</small>
        )}
        <TonConnectUIProvider
          manifestUrl={location.origin + "/tonconnect-manifest.json"}
          language="ru"
          restoreConnection={false}
        >
          <Connect {...props} />
        </TonConnectUIProvider>
      </section>
      <section className="card">
        <h2>Вывод средств</h2>
        <p>
          Комиссия AdMarket 10%. Курс фиксируется при конвертации владельцем для
          каждой партии.
        </p>
        <small>
          {c.rate
            ? "Текущий курс · " + ton(c.rate) + " за " + c.rate_per + " ⭐"
            : "Курс пока не установлен"}
        </small>
        <small>
          Округление каждой доли до нанотона ·{" "}
          {["вниз", "к ближайшему, от половины вверх", "вверх"][c.rounding]}.
          Ожидание после оплаты · {c.hold_days} дн. Переводы формируются из
          целых начислений по порядку.
        </small>
        <p>
          Лимиты · {ton(c.minimum)} — {ton(c.maximum)}
          <br />
          Удержание за перевод · {ton(c.seller_fee)}
          <br />
          Остальные сетевые расходы и издержки конвертации несёт AdMarket.
        </p>
        {!!f.available && !f.portion && (
          <em>Лимит ниже суммы начисления. Обратитесь в поддержку.</em>
        )}
        {!!c.payout_stop && <em>Отправка приостановлена</em>}
        <Act
          disabled={
            !w.address ||
            f.portion <= c.seller_fee ||
            f.portion < c.minimum ||
            !c.maximum
          }
          fn={async () => {
            if (
              confirm(
                "Получатель " +
                  w.address +
                  " · " +
                  ton(f.portion - c.seller_fee) +
                  "?",
              )
            ) {
              await api("withdraw", {
                price: f.portion,
                id: f.first,
                values: { fee: c.seller_fee },
              });
              refresh();
              go("history");
            }
          }}
        >
          Вывести {ton(Math.max(0, f.portion - c.seller_fee))}
        </Act>
      </section>
    </>
  );
}
