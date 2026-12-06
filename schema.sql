CREATE TABLE IF NOT EXISTS pilot_member (
  uid INTEGER PRIMARY KEY,
  approved INTEGER NOT NULL DEFAULT 0 CHECK (approved IN (0,1)),
  criteria TEXT NOT NULL DEFAULT '{}',
  editing TEXT CHECK (editing IN ('roles','country','format','salary','keywords'))
);

CREATE TABLE IF NOT EXISTS pilot_update (
  id INTEGER PRIMARY KEY,
  received_at INTEGER NOT NULL DEFAULT (unixepoch())
);

CREATE TABLE IF NOT EXISTS pilot_card (
  owner INTEGER NOT NULL REFERENCES pilot_member(uid),
  job_key TEXT NOT NULL,
  title TEXT NOT NULL,
  url TEXT NOT NULL,
  mark TEXT NOT NULL CHECK (mark IN ('saved','seen','skip')),
  PRIMARY KEY(owner, job_key, mark)
);
