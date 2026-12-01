# Reference-price verification

Date: 2026-11-29

## Finding

Original reference-price equivalence is not established. The existing audit
`reports/em1_operational/reference_price_audit.json` remains correct: the historical endpoint's price
convention is unknown, and the live midpoint diagnostic is not proven equivalent.

## What the original model used

The frozen EM1 input is the first-listed outcome's historical price grid. The selection rule is the
finest covering grid with the last observation at or before the decision cutoff, subject to the
original age limits. The model coefficients are frozen.

## What the live diagnostic uses

The diagnostic path uses the midpoint of the recorded side-A REST book at the decision cutoff. It is
labelled `EM1-MIDPOINT-DIAGNOSTIC` and is a different evaluated system. Its provenance check proves
only that the stored reference equals the recorded book midpoint at that receipt time. It does not
prove that the historical endpoint used the same convention.

## Local evidence review

The local `priceset` data contains price history and outcome availability, but no contemporaneous book
snapshot for the same markets. The Vike sample contains recorded depth, but for one post-cutoff
5-minute crypto market that is not in the A2 or priceset universes. There is therefore no local pair
of contemporaneous price-history and book observations that could test equivalence.

## Decision

Keep two distinct research candidates:

1. Original frozen EM1 with the original historical price-grid convention.
2. A separately registered EM1 midpoint-input variant.

Do not pool their results. Do not describe midpoint results as if they validated the original model.

## What would establish equivalence

A provider-permitted, point-in-time record that contains, for the same market and timestamp:

- the historical price-history value and its publication and receipt times,
- the displayed best bid and ask,
- the last trade,
- the computed midpoint.

The record must be captured prospectively or from an archive that preserves publication semantics.
Reconstructing it from later responses is not acceptable.
