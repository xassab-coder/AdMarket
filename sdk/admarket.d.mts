export type Ad = {
  title: string;
  body: string;
  link: string;
  reward: string;
  expires: number;
};
export type Event = {
  id: string;
  site: number;
  mode: "sandbox";
  created: number;
} & (
  | { kind: "integration.test" }
  | ({ reference: string; session: number; reward: string } & (
      | { kind: "task.verified" }
      | { kind: "publisher.credited"; earned: number; unit: "TEST" }
    ))
);
export function verify(
  secret: string,
  raw: Uint8Array,
  headers: Headers | Record<string, string>,
  now?: number,
): Event;
export class Client {
  constructor(base: string, key: string, secret: string);
  ad(
    telegramId: number,
    reference: string,
    consent: boolean,
  ): Promise<Ad | null>;
  stats(): Promise<{
    site: number;
    mode: "sandbox";
    risk: number;
    no_fill: number;
    requested: number;
    delivered: number;
    verified: number;
    rewarded: number;
    billed: number;
    spend: number;
    earned: number;
    commission: number;
    frozen: number;
  }>;
  test(): Promise<{ id: string }>;
  nextEvent(): Promise<Event | null>;
  ack(id: string): Promise<{ ok: boolean; duplicate?: boolean }>;
}
