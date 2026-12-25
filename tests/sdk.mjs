import assert from "node:assert/strict";
import { createHmac, randomBytes } from "node:crypto";
import { Client, verify } from "../sdk/admarket.mjs";
const secret = randomBytes(32).toString("hex"),
  now = Math.floor(Date.now() / 1000);
const e = { id: randomBytes(16).toString("hex"), kind: "integration.test" };
const raw = Buffer.from(JSON.stringify(e));
const headers = {
  "X-AdMarket-Time": String(now),
  "X-AdMarket-Signature": createHmac("sha256", secret)
    .update(now + ".")
    .update(raw)
    .digest("hex"),
};
assert.deepEqual(verify(secret, raw, headers), e);
assert.throws(() => verify(secret, raw, headers, now + 301));
assert.throws(() => verify(secret, Buffer.from("changed"), headers));
assert.throws(() => new Client("http://example.test", "invalid", secret));
const client = new Client("https://example.test", "fixture", secret);
const urls = [];
globalThis.fetch = async (url, options) => {
  assert.equal(options.headers.authorization, "Bearer fixture");
  assert.equal(options.redirect, "error");
  urls.push(url);
  return new Response(raw, { headers });
};
assert.deepEqual(await client.nextEvent(), e);
await client.ack(e.id);
assert.deepEqual(urls, [
  "https://example.test/v1/events",
  "https://example.test/v1/events/" + e.id + "/ack",
]);
console.log("JS SDK · подпись, срок, подмена и пути проверены");
