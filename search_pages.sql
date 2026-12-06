CREATE TABLE IF NOT EXISTS pilot_search_page (
  owner INTEGER PRIMARY KEY REFERENCES pilot_member(uid),
  pages TEXT NOT NULL,
  page_count INTEGER NOT NULL CHECK (page_count > 1),
  next_index INTEGER NOT NULL DEFAULT 1,
  expires_at INTEGER NOT NULL
);
