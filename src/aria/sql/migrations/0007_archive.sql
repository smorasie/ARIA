-- An archived account is hidden and read-only until it is restored.
ALTER TABLE account_profiles ADD COLUMN archived_at TEXT;
