-- The name the user gave on first run.
ALTER TABLE account_profiles ADD COLUMN user_name TEXT
    CHECK (user_name IS NULL OR length(trim(user_name)) > 0);
