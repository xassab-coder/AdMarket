CREATE TABLE categories(name TEXT PRIMARY KEY, active INTEGER DEFAULT 1);
CREATE TABLE partners(
 id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(telegram_id),
 handle TEXT COLLATE NOCASE NOT NULL, kind TEXT NOT NULL, category TEXT NOT NULL,
 reward TEXT NOT NULL, hook TEXT NOT NULL, challenge TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', key_hash TEXT UNIQUE,
 no_fill INTEGER DEFAULT 0, risk INTEGER DEFAULT 0, created INTEGER NOT NULL, UNIQUE(owner,handle)
);
CREATE UNIQUE INDEX confirmed_handle ON partners(handle) WHERE state='approved';
CREATE TABLE campaigns(
 id INTEGER PRIMARY KEY, owner INTEGER NOT NULL REFERENCES users(telegram_id),
 title TEXT NOT NULL, body TEXT NOT NULL, url TEXT NOT NULL,
 question TEXT NOT NULL, choices TEXT NOT NULL, correct INTEGER NOT NULL,
 category TEXT NOT NULL, target TEXT NOT NULL, budget INTEGER NOT NULL, price INTEGER NOT NULL,
 fee_pct INTEGER NOT NULL, cooldown INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
 spent INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL, nonce TEXT NOT NULL,
 UNIQUE(owner,nonce), CHECK(spent BETWEEN 0 AND budget AND typeof(spent)='integer')
);
CREATE INDEX matching ON campaigns(state,category,target);
CREATE TABLE sessions(
 id INTEGER PRIMARY KEY, token_hash TEXT UNIQUE NOT NULL, site INTEGER NOT NULL REFERENCES partners,
 campaign INTEGER NOT NULL REFERENCES campaigns, visitor TEXT NOT NULL, reference TEXT NOT NULL,
 created INTEGER NOT NULL, expires INTEGER NOT NULL, opened INTEGER, delivered INTEGER,
 answered INTEGER, verified INTEGER, rewarded INTEGER, billed INTEGER, net INTEGER, fee INTEGER,
 state TEXT NOT NULL DEFAULT 'issued', reason TEXT, UNIQUE(site,reference)
);
CREATE INDEX frequency ON sessions(visitor,campaign,created);
CREATE INDEX traffic ON sessions(site,created);
CREATE INDEX site_answers ON sessions(site,answered);
CREATE INDEX inventory ON sessions(campaign,state,expires);
CREATE TABLE webhooks(
 id TEXT PRIMARY KEY, site INTEGER NOT NULL REFERENCES partners, sid INTEGER REFERENCES sessions,
 kind TEXT NOT NULL, body TEXT NOT NULL, created INTEGER NOT NULL,
 due INTEGER NOT NULL, attempts INTEGER DEFAULT 0, delivered INTEGER, UNIQUE(sid,kind)
);
CREATE INDEX pending_events ON webhooks(delivered,due);
CREATE TABLE referrals(uid INTEGER PRIMARY KEY, inviter INTEGER NOT NULL, ts INTEGER NOT NULL, CHECK(uid<>inviter));
CREATE TABLE invites(uid INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL);
ALTER TABLE conversions ADD COLUMN expense_nano INTEGER NOT NULL DEFAULT 0;
CREATE VIEW payable AS
 SELECT e.* FROM earnings e WHERE EXISTS(SELECT 1 FROM payments p WHERE p.oid=e.oid AND p.state='earned')
 OR (e.oid<0 AND EXISTS(SELECT 1 FROM sessions s WHERE s.id=-e.oid AND s.state='billed'));
