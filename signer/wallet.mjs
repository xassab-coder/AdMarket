import {
  Address,
  internal,
  external,
  beginCell,
  storeMessage,
  SendMode,
} from "@ton/core";
import { WalletContractV4 } from "@ton/ton/dist/wallets/v4/WalletContractV4.js";
import { mnemonicToPrivateKey, signVerify } from "@ton/crypto";
import { createHash } from "node:crypto";
import fs from "node:fs";

const hash = (data) => createHash("sha256").update(data).digest();
function verify({ address, proof, key }) {
  const account = Address.parseRaw(address);
  const wc = Buffer.alloc(4),
    len = Buffer.alloc(4),
    ts = Buffer.alloc(8);
  wc.writeInt32BE(account.workChain);
  len.writeUInt32LE(proof.domain.lengthBytes);
  ts.writeBigUInt64LE(BigInt(proof.timestamp));
  const body = Buffer.concat([
    Buffer.from("ton-proof-item-v2/"),
    wc,
    account.hash,
    len,
    Buffer.from(proof.domain.value),
    ts,
    Buffer.from(proof.payload),
  ]);
  const digest = hash(
    Buffer.concat([
      Buffer.from([255, 255]),
      Buffer.from("ton-connect"),
      hash(body),
    ]),
  );
  return signVerify(
    digest,
    Buffer.from(proof.signature, "base64"),
    Buffer.from(key, "hex"),
  );
}
async function sign({ source, address, tag, nano, seqno }) {
  const file = process.env.TON_KEY_FILE;
  if (!file || fs.statSync(file).mode & 0o077) throw Error();
  const keys = await mnemonicToPrivateKey(
    fs.readFileSync(file, "utf8").trim().split(/\s+/),
  );
  const wallet = WalletContractV4.create({
    workchain: 0,
    publicKey: keys.publicKey,
  });
  if (wallet.address.toRawString() !== source || seqno <= 0) throw Error();
  const body = wallet.createTransfer({
    seqno,
    secretKey: keys.secretKey,
    timeout: Math.floor(Date.now() / 1000) + 90,
    sendMode: SendMode.PAY_GAS_SEPARATELY,
    messages: [
      internal({
        to: Address.parseRaw(address),
        bounce: true,
        value: BigInt(nano),
        body: tag,
      }),
    ],
  });
  return beginCell()
    .store(storeMessage(external({ to: wallet.address, body })))
    .endCell()
    .toBoc()
    .toString("base64");
}
try {
  const data = JSON.parse(fs.readFileSync(0, "utf8"));
  const out = data.action === "verify" ? verify(data) : await sign(data);
  process.stdout.write(JSON.stringify(out));
} catch {
  process.exitCode = 1;
}
