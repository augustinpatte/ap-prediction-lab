# V3 research families on Polymarket International versus Polymarket US

Facts from `docs/feasibility.md` (official documentation read 2026-11-27, not re-read: same day). Nothing here transfers
by assumption. V3 is read-only research and simulation on the international public endpoints only.

| V3 research family | International (used) | US public data (what exists) | Transfer |
|---|---|---|---|
| H01, H02 calibration and entry models | price history (trade-derived, assumed), Gamma, `/book` | price history is book-derived display prices (ask-based long, bid-based short); custom ranges meant for windows up to 24 hours | NO. Different price semantics, fees (theta 0.0695 flat), participants and market lists |
| H03 to H09 wallet hypotheses | proxy wallet per trade, maker and taker with `taker_only=false`, activity, positions | no public participant or wallet identifiers found | IMPOSSIBLE on US data |
| H10 consistency | live books for all outcomes of an event | book and best bid/offer without a key; WebSocket needs a key | would need a US-specific dataset and an allowlist decision |
| Execution quality (dataset D) | `/book` snapshots | `gateway.polymarket.us` book (not on the allowlist) | NO |
| Eligibility | international API is close-only for US persons | KYC, SSN, federal AML | outside this project; no geographic restriction is bypassed |

The V3 answer, whatever it is, describes international public data. It says nothing about US markets.
