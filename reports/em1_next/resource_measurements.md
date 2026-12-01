# Resource measurements and profiles

Date: 2026-11-29

## Active profile

The active profile is still `baseline`, which preserves the original project limits:

- Cumulative download allowance: 5 GB.
- Active local storage allowance: 5 GB.
- Temporary raw retention: no automatic expiry.
- Additional financial expenditure: 0 USD.

`reports/em1_next/resource_measurement.json` records the current usage:

- Cumulative download ledger: 3,483,237,378 bytes, about 3.48 GB.
- Remaining download allowance: 1,516,762,622 bytes, about 1.52 GB.
- Active storage under `data/`: 274,298,952 bytes, about 0.27 GB.
- Remaining storage allowance: about 4.73 GB.

These are measured from the existing ledger and repository, not typed estimates.

## Proposed research profile

`config/resource_profiles.yaml` defines an opt-in `research` profile:

- 50 GB cumulative downloads.
- 10 GB active storage.
- 30-day temporary raw retention.
- 0 USD additional expenditure.

It is not active. Activation is explicit and does not reset the ledger:

`.venv/bin/python -m appl em1-resources --activate research --confirm`

The command records the choice in `data/resource_profile.json`. It does not authorize a download and
it does not spend money.

## Daily and session allowances

The current profile schema covers cumulative download, active storage, retention days and zero
monetary expenditure. A daily or per-session cap is not yet enforced because there is no permitted
long-running collector to measure against. Adding an unmeasured cap would create a false sense of
control. The correct next step is to measure a bounded pilot, then set a daily cap from observed bytes.

## Listing projection

The prior audit projected about 3.09 GB for one listing page every five minutes over 30 days. That is
listing metadata only and excludes books, RPC, retries and protocol overhead. It is already close to
the remaining baseline allowance. Incremental discovery and targeted refreshes are therefore
necessary before any long period, not optional optimizations.

## Storage distinction

Cumulative network consumption is not reduced by deleting local files. Retention cleanup reduces
active storage only. The ledger and the active-storage measurement are deliberately separate.
