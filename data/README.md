# Data

This directory contains data used by ARIA.

## Dummy data

The `dummy/` directory contains synthetic data used for development and testing.
`dummy/trade_example.json` shows the journal format.

## Local user data

Store local personal data in `user/`. Its contents are ignored by Git; only this
placeholder is tracked so the directory exists in a fresh checkout.

Trade journals are saved here as `YYMMDD-HHMM-{instrument}.json`, using UTC time.
`metadata.account_id` says which account a journal belongs to. A second plan in the same
minute gets an ID ending `.2`. ARIA's database, `aria.db`, and its automatic copies in
`backups/` are saved here too. Journals kept from a reset account are in `archive/`.

## Privacy

Real personal, financial, account, portfolio, or other sensitive user data must not be committed to this public repository.
