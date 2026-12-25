CREATE TABLE IF NOT EXISTS users (
            telegram_id INTEGER PRIMARY KEY,
            first_name TEXT NOT NULL,
            username TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
CREATE TABLE IF NOT EXISTS channels (
            chat_id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(telegram_id),
            title TEXT NOT NULL, username TEXT NOT NULL, subscribers INTEGER NOT NULL,
            category TEXT NOT NULL, price_kopecks INTEGER NOT NULL CHECK(price_kopecks > 0),
            status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY, buyer_id INTEGER NOT NULL, seller_id INTEGER NOT NULL, channel_id INTEGER NOT NULL, offer_id INTEGER UNIQUE, price INTEGER NOT NULL, material TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS ad_requests (
          id INTEGER PRIMARY KEY, buyer_id INTEGER NOT NULL, description TEXT NOT NULL,
          category TEXT NOT NULL, budget INTEGER NOT NULL CHECK(budget>=100),
          status TEXT NOT NULL DEFAULT 'open', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE IF NOT EXISTS ad_offers (
          id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES ad_requests(id),
          channel_id INTEGER NOT NULL REFERENCES channels(chat_id), seller_id INTEGER NOT NULL,
          price INTEGER NOT NULL CHECK(price>=100), created_at TEXT DEFAULT CURRENT_TIMESTAMP,
          UNIQUE(request_id,channel_id));
CREATE TABLE IF NOT EXISTS channel_stats(chat_id INTEGER PRIMARY KEY, avg_views REAL, samples INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS moderation_log (id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, admin_id INTEGER NOT NULL, decision TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS blocked_users(uid INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS admin_actions(id INTEGER PRIMARY KEY, actor INTEGER, target INTEGER, action TEXT, ts INTEGER);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY,
    uid INTEGER NOT NULL,
    oid INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('start','legacy','hold','release','refund','payout','fee')),
    available INTEGER NOT NULL CHECK(typeof(available)='integer'),
    held INTEGER NOT NULL CHECK(typeof(held)='integer'),
    ts INTEGER NOT NULL,
    UNIQUE(uid,oid,kind)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_final ON ledger(oid) WHERE kind IN ('release','refund');
CREATE INDEX IF NOT EXISTS journal ON ledger(oid);
CREATE TABLE IF NOT EXISTS outbox (
    id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, body TEXT NOT NULL,
    oid INTEGER, kind TEXT, due INTEGER DEFAULT 0, tries INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    cid INTEGER, mid INTEGER, ts INTEGER, edited INTEGER, fingerprint TEXT,
    PRIMARY KEY (cid,mid,ts,edited,fingerprint)
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY, uid INTEGER, question TEXT, answer TEXT
);
CREATE INDEX IF NOT EXISTS seller_orders ON orders(seller_id,id);
CREATE INDEX IF NOT EXISTS buyer_orders ON orders(buyer_id,id);
CREATE INDEX IF NOT EXISTS channel_orders ON orders(channel_id,status);
CREATE INDEX IF NOT EXISTS due_notifications ON outbox(due);
CREATE INDEX IF NOT EXISTS events_by_time ON events(ts);
