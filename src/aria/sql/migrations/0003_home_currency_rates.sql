-- Margin can be stated in any currency, and is usually the user's home currency.
-- Existing values were stored in the contract's quote currency.
ALTER TABLE instruments RENAME COLUMN initial_margin_quote TO initial_margin;
ALTER TABLE instruments ADD COLUMN initial_margin_currency TEXT
    CHECK (initial_margin_currency IS NULL OR length(trim(initial_margin_currency)) = 3);
UPDATE instruments SET initial_margin_currency = quote_currency
    WHERE instrument_type = 'futures';

-- Exchange rates are entered by the user: home currency per 1 unit of a currency.
CREATE TABLE exchange_rates (
    currency TEXT NOT NULL CHECK (length(trim(currency)) = 3),
    home_currency TEXT NOT NULL CHECK (length(trim(home_currency)) = 3),
    home_per_unit REAL NOT NULL CHECK (home_per_unit > 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (currency, home_currency)
);
