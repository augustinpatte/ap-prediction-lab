# Vike L3 engineering pilot

Date: 2026-11-30

## Purpose

Prove that the replay path parses recorded depth, validates it, executes at the recorded ask and
settles against a recorded outcome. This is not EM1 evidence.

## Input

The already-local Vike free sample at `data/v4_em1/vike_book_events.parquet`, one post-cutoff
Bitcoin Up or Down 5-minute market. No new download was made.

`reports/em1_next/vike_l3_pilot.json` records the exact market, timestamps and result.

## Result

- Recorded snapshots available: 4,798.
- Decision time: 2026-11-27T15:46:03.819Z.
- First recorded snapshot at or after decision plus 300 seconds: 2026-11-27T15:51:05.206Z.
- Recorded best bid and ask at that snapshot: 0.40 and 0.41.
- Simulated acquisition: one position, cost about $10.29.
- Outcome: the selected side lost, realised simulated P&L about -$10.29.

The replay did not assume a price. It used the recorded ladder and the first valid post-latency
snapshot within the 60-second window.

## Limitations

- One 5-minute market does not cover any EM1 horizon.
- One market is not a sample and says nothing about profitability.
- The market carries a restricted flag. That flag is not treated as research permission.
- The sample is post-cutoff, so it is not training contamination, but it is also not independent
  confirmation.

## What it establishes

The L3 code path works end to end: parse, validate, execute, mark and settle. That is the capability
needed for a larger permitted archive pilot. It is not an economic result.
