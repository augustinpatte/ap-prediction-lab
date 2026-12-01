# Settlement scalability and verification

**Correction.** The earlier report compared 40 scanned blocks per minute with about 28.6 new Polygon blocks per minute, which is only true
for one open condition. The scanner kept a separate cursor per condition, so each cursor must cover the whole chain: required work is chain
growth times the number of open conditions.

| Open conditions | Scan mode | Blocks per minute required | Capacity (40/min) | Keeps up |
|---:|---|---:|---:|---|
| 1 | per_condition | 28.6 | 40.0 | yes |
| 1 | shared_cursor | 28.6 | 40.0 | yes |
| 10 | per_condition | 285.7 | 40.0 | **no** |
| 10 | shared_cursor | 28.6 | 40.0 | yes |
| 100 | per_condition | 2857.1 | 40.0 | **no** |
| 100 | shared_cursor | 28.6 | 40.0 | yes |

**Implemented.** One shared cursor reads every `ConditionResolution` log by address and topic0 and matches conditions locally, so work is
independent of the number of open positions. A found log is journalled before the cursor moves, so a transient API lag cannot lose a
resolution; the verification is retried from the journal. Early, late, disputed and unknown-timing resolutions are all found because the
cursor never skips ahead of an open position. Conflicting logs block settlement and keep positions pending.

**Measured limit (this endpoint).** The configured Polygon endpoint (Alchemy free tier) rejects `eth_getLogs` ranges above 10 blocks
(tested: 10 ok with 8 logs, 100 rejected). Catching up a 13-day backlog therefore needs about 53,000 calls; that is why the pilot driver
asks the provider for a block hint and then verifies one 10-block window and the receipt on chain. The hint is untrusted; the log is the proof.

**Tests added:** per-condition arithmetic, shared-cursor independence from condition count, restart, duplicate settlement, fractional
payout, early and late resolution, API lag retry, conflicting evidence, on-chain token mapping (neg-risk stays pending), receipt mismatch,
insufficient confirmations.

**Token mapping.** Token ids are compared with position ids derived locally from the condition id and USDC.e. A match confirms index-set order
and collateral; a mismatch (neg-risk or other collateral) leaves the position pending. Unsupported structures are never settled by guess.
