-- Several accounts, one row each. A profile from before this version has no kind,
-- so it can't be used until the user says whether it is paper or live.
-- account_key is random and never reused: journals and chats refer to it.
ALTER TABLE account_profiles ADD COLUMN account_key TEXT;
ALTER TABLE account_profiles ADD COLUMN label TEXT
    CHECK (label IS NULL OR length(trim(label)) > 0);
ALTER TABLE account_profiles ADD COLUMN kind TEXT
    CHECK (kind IS NULL OR kind IN ('paper', 'live'));
ALTER TABLE account_profiles ADD COLUMN max_margin_fraction REAL
    CHECK (max_margin_fraction IS NULL OR (max_margin_fraction > 0 AND max_margin_fraction <= 1));
CREATE UNIQUE INDEX account_profiles_key ON account_profiles (account_key);
CREATE UNIQUE INDEX account_profiles_kind_label ON account_profiles (kind, label COLLATE NOCASE);
