// Offline self-test. A short-lived key signs only a local, unpublished message.
import { Cell, loadMessage, loadMessageRelaxed } from "@ton/core";
import { WalletContractV4 } from "@ton/ton/dist/wallets/v4/WalletContractV4.js";
import { mnemonicNew, mnemonicToPrivateKey } from "@ton/crypto";
import {
  createHash,
  generateKeyPairSync,
  sign,
  randomBytes,
} from "node:crypto";
import fs from "node:fs";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import assert from "node:assert/strict";
function call(data, keyFile = "") {
  const r = spawnSync(
    process.execPath,
    [fileURLToPath(new URL("./wallet.mjs", import.meta.url))],
    {
      input: JSON.stringify(data),
      env: { TON_KEY_FILE: keyFile },
      timeout: 45000,
    },
  );
  assert.equal(r.status, 0);
  return JSON.parse(r.stdout);
}
const address = "0:" + randomBytes(32).toString("hex");
const { publicKey, privateKey } = generateKeyPairSync("ed25519");
const key = publicKey
  .export({ format: "der", type: "spki" })
  .subarray(-32)
  .toString("hex");
const proof = {
  timestamp: 1800000000,
  domain: { lengthBytes: 12, value: "example.test" },
  payload: randomBytes(32).toString("hex"),
};
const sha = (parts) =>
  createHash("sha256").update(Buffer.concat(parts)).digest();
const ts = Buffer.alloc(8);
ts.writeBigUInt64LE(1800000000n);
const msg = sha([
  Buffer.from("ton-proof-item-v2/"),
  Buffer.alloc(4),
  Buffer.from(address.slice(2), "hex"),
  Buffer.from([12, 0, 0, 0]),
  Buffer.from("example.test"),
  ts,
  Buffer.from(proof.payload),
]);
proof.signature = sign(
  null,
  sha([Buffer.from("ffff", "hex"), Buffer.from("ton-connect"), msg]),
  privateKey,
).toString("base64");
assert.equal(call({ action: "verify", proof, key, address }), true);
assert.equal(
  call({
    action: "verify",
    proof: { ...proof, payload: "different" },
    key,
    address,
  }),
  false,
);
const dir = fs.mkdtempSync(tmpdir() + "/admarket-");
try {
  const words = await mnemonicNew();
  const pair = await mnemonicToPrivateKey(words);
  const source = WalletContractV4.create({
    workchain: 0,
    publicKey: pair.publicKey,
  }).address.toRawString();
  const file = dir + "/test";
  fs.writeFileSync(file, words.join(" "), { mode: 0o600 });
  const boc = call(
    { action: "sign", source, address, nano: "1000", seqno: 1, tag: "test" },
    file,
  );
  const ext = loadMessage(Cell.fromBase64(boc).beginParse());
  assert.equal(ext.info.dest.toRawString(), source);
  assert.equal(ext.info.type, "external-in");
  assert.equal(ext.body.refs.length, 1);
  const transfer = loadMessageRelaxed(ext.body.refs[0].beginParse());
  assert.equal(transfer.info.dest.toRawString(), address);
  assert.equal(transfer.info.value.coins, 1000n);
} finally {
  fs.rmSync(dir, { recursive: true });
}
console.log(
  "TON · подпись владельца, подмена запроса и локальная сборка V4R2 проверены.",
);
