# Data

This directory contains data used by ARIA.

## Dummy data

The `dummy/` directory contains synthetic data used for development and testing.
`dummy/trade_example.json` shows the journal format.

## Local user data

Store local personal data in `user/`. Its contents are ignored by Git; only this
placeholder is tracked so the directory exists in a fresh checkout.

Trade journals are saved here as `YYMMDD-HHMM-{instrument}.json`, using UTC time.
ARIA's database, `aria.db`, is saved here too.

## Privacy

Real personal, financial, account, portfolio, or other sensitive user data must not be committed to this public repository.
