-- What the account started with, to show how much it has earned or lost.
-- Existing accounts get none, because the current balance is not the starting one.
ALTER TABLE account_profiles ADD COLUMN start_balance NUMERIC
    CHECK (start_balance IS NULL OR start_balance > 0);
