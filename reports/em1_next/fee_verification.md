# Fee verification

Date: 2026-11-29

## Status

Fee verification remains partial. `reports/em1_operational/fee_verification.json` records the
documented taker formula:

`shares * feeRate * price * (1 - price)`

with fees rounded to five decimal places. The current published politics election rate differs from
the assumed historical politics rate, and the current crypto rate depends on the specific market, so
category alone is insufficient.

## What the code does

- The historical category rate is used only as the frozen historical decision basis.
- When Gamma/CLOB metadata is available, the engine computes an unrounded current fee estimate as a
  cross-check and labels it as not verified for rounding or timing.
- Tick size and minimum order size are validated when a book is admitted.
- A missing CLOB fee descriptor is treated as unverified, not as zero.
- The engine does not substitute a later favourable quote for the first valid post-latency quote.

## What is still missing

- Market-specific fee parameters for every admitted market.
- The applicable mathematical formula for each fee-enabled market.
- Precision and rounding behaviour at the share level.
- Confirmation that the fee descriptor matches the market that will actually be traded.
- A frozen cost policy for a new confirmatory arm.

## Consequence

Historical economic results use assumed fees. They are L2 exploratory. A confirmatory result must use
verified current fees for the relevant arm, and any calculation that still uses an unknown fee must be
labelled accordingly.

## Implementation reference

`src/appl/em1_paper/public.py` validates fee-curve metadata and `src/appl/v4_em1/execution.py` applies
the fee curve per marginal share. Tests cover non-finite parameters, mismatched token labels, missing
descriptors and the distinction between historical and current estimates.
