# Polymarket Protocol V2: how a settlement is verified

Sources, read 2026-12-08: docs.polymarket.com (v2 overview, contract integrations, onchain position data, contracts) and github.com/Polymarket/polymarket-v2-external at commit 741f8bb (`Ids.sol`, `BaseModule.sol`, `BinaryModule.sol`, `NegRiskModule.sol`, `PositionManager.sol`).

## Identity

`position id = module(8) | base hash(128) | arity(16) | reserved(64) | resolution chain(16) | condition index(16) | outcome(8)`

* Module 1 BinaryModule, 2 NegRiskModule, 3 combinatorial (unsupported here: such a market is not admitted).
* Condition id = position id with the outcome byte cleared (bytes31, zero-padded in listings). Event id also clears the index.
* Outcome 0 = YES = the first token, 1 = NO. The code requires exactly this order, or the pair is refused.
* Legacy CTF pairs are recognised as before (position ids derived from the collateral). Nothing relies on a provider flag.

## Payouts and states

* Results are `[yes, no]` in millionths. Binary results may be fractional; neg-risk results are 0 or 1 (anything else stays pending).
* `NegRiskModule.getResult` also returns results it never stores: siblings of a YES are NO, and the synthetic "Other" is YES when every real condition is NO. The verifier reads `getResult`, so derived outcomes settle.
* Unresolved, disputed (the oracle has not reported to the module) and paused-before-report all look the same: an empty result, so the position stays pending and is asked again on every run.
* Events: `ConditionResolved(bytes31,uint256[])` from the module; `RemainingConditionsDerivableAsNo` and `SyntheticConditionDerivableAsYes` announce derived ones.

## Evidence rule

1. A block with at least 128 confirmations is pinned.
2. `PositionManager.moduleById` must still point at the published module.
3. The module result must have two entries summing to 1,000,000.
4. `PositionManager.getPayout` for one share of each outcome must equal it.

No provider answer is used and none is needed. Capital counts as free from the time of the pinned block, which is later than the true resolution (conservative).

## The only contract calls the project can make

`eth_call` is still not a permitted method of the RPC client. A separate function accepts these and nothing else, with fixed argument shapes, a numbered block, and no sender, value or gas:

| Contract | Address | View function |
|---|---|---|
| PositionManager | `0x006f54f7f9a22e0000cc2ab60031000000ae9fef` | `getPayout(uint256,uint256)` |
| PositionManager | `0x006f54f7f9a22e0000cc2ab60031000000ae9fef` | `moduleById(uint256)` |
| BinaryModule | `0x1000008dd9001b968442c1000017eae6e0da00ba` | `getResult(bytes31)` |
| BinaryModule | `0x1000008dd9001b968442c1000017eae6e0da00ba` | `result(bytes31,uint256)` |
| NegRiskModule | `0x200000900045e3b6259600682756002200028933` | `getResult(bytes31)` |
| NegRiskModule | `0x200000900045e3b6259600682756002200028933` | `result(bytes31,uint256)` |

## Actual chain test (2026-12-08, pinned block 98690429, no Vike request)

Sample: all markets of 8 temperature events, observation dates 2026-12-03 to 2026-12-06 (before the reserved period), plus recent BinaryModule resolutions (short crypto markets).

* Module routing confirmed on chain: {'binary': True, 'negrisk': True}.
* Neg-risk conditions: 88 asked, 77 verified, 11 pending. 73 results stored directly, 4 derived from siblings.
* 7 events have exactly one YES range, and the station maximum rebuilt from reports falls in it in 7 of them. 1 event has no result yet.
* Resolution events traced: 3; log equals state in 3, receipt matches in 3.
* BinaryModule: 5 events read, 5 verified, state equals event in 5, fractional results seen: 0.
* An identifier that does not exist: pending.
* Cost: 470 read requests, 0.7 MB.

The pending event is real: a temperature event whose date had passed more than a day earlier still had no result on chain. The reason was not established. This is why a passed end date settles nothing.

## Assumptions (not verified)

* The proxy contracts run the published code. Polymarket can upgrade them; implementation addresses are not read.
* The RPC endpoint reports chain state honestly (same trust as for the legacy log proofs). One endpoint, not cross-checked.
* The endpoint serves state 128 blocks back. Verified on the configured endpoint only.
* Fractional binary payouts are covered by offline fixtures only: none was observed on chain.
* A disputed V2 condition was not observed as such; that it appears as an empty result follows from the contract source.
