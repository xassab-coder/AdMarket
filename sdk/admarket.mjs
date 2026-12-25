// Server-side only. Requires Node 22+.
import { createHmac, timingSafeEqual } from "node:crypto";
export function verify(secret, raw, headers, now = Date.now() / 1000) {
  const h = new Headers(headers),
    t = h.get("x-admarket-time"),
    sig = h.get("x-admarket-signature");
  if (
    !secret ||
    !/^\d+$/.test(t ?? "") ||
    Math.abs(now - Number(t)) > 300 ||
    !/^[a-f0-9]{64}$/.test(sig ?? "")
  )
    throw Error("Событие устарело или подпись отсутствует");
  const hash = createHmac("sha256", secret)
    .update(t + ".")
    .update(raw)
    .digest();
  if (!timingSafeEqual(hash, Buffer.from(sig, "hex")))
    throw Error("Неверная подпись");
  return JSON.parse(Buffer.from(raw).toString("utf8"));
}
export class Client {
  #base;
  #key;
  #secret;
  constructor(base, key, secret) {
    const u = new URL(base);
    if (
      u.protocol !== "https:" ||
      u.username ||
      u.password ||
      u.pathname !== "/" ||
      u.search ||
      u.hash
    )
      throw Error("Нужен HTTPS-адрес AdMarket");
    this.#base = u.origin + "/v1/";
    this.#key = key;
    this.#secret = secret;
  }
  async #request(path, body) {
    const r = await fetch(this.#base + path, {
      method: body ? "POST" : "GET",
      headers: {
        authorization: "Bearer " + this.#key,
        "content-type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
      redirect: "error",
      signal: AbortSignal.timeout(10000),
    });
    if (!r.ok) throw Error("AdMarket HTTP " + r.status);
    if (r.status === 204) return null;
    return path === "events"
      ? verify(this.#secret, new Uint8Array(await r.arrayBuffer()), r.headers)
      : r.json();
  }
  async ad(telegram_id, reference, consent) {
    return (await this.#request("ads", { telegram_id, reference, consent })).ad;
  }
  stats() {
    return this.#request("stats");
  }
  test() {
    return this.#request("test", {});
  }
  nextEvent() {
    return this.#request("events");
  }
  ack(id) {
    if (!/^[a-f0-9]{32}$/.test(id)) throw Error("Неверный ID");
    return this.#request("events/" + id + "/ack", {});
  }
}
