-- Additive migration. Existing accounts, vaults and public snapshots are untouched.
CREATE TABLE IF NOT EXISTS user_library (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  revision INTEGER NOT NULL,
  encrypted_payload TEXT NOT NULL,
  iv TEXT NOT NULL
);
