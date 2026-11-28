# Polygon RPC endpoint (optional, free, read-only)

The blockchain channel (Channel A) needs one HTTPS JSON-RPC endpoint for Polygon mainnet. It is optional: without it
the project runs on the Data API alone and the reports say that block numbers, log indexes and on-chain settlement
could not be reconciled.

**What happened on 2026-11-27:** three keyless public endpoints were tried through the read-only client. Two
(`polygon-rpc.com`, `polygon-bor-rpc.publicnode.com`) failed the TLS handshake from this Mac. One (`1rpc.io/matic`)
answered for a handful of recent transactions (enough to verify the new exchange's event layout, see
`docs/api_verification.md`) and then returned `410 Gone`. The client treats that as a refusal and stops. It cannot
fetch transactions older than a few days from a keyless node (a May 2026 transaction returned no receipt: pruned).

**How to get a personal free endpoint (no payment, no wallet, no card):**
1. Open the website of a provider with a free tier that includes Polygon mainnet (Alchemy, Infura and QuickNode all
   do at the time of writing; check the current pricing page and choose the free plan only).
2. Create an account with an email address. Do NOT add a payment method and do NOT upgrade a plan.
3. Create one "app" or "endpoint" for **Polygon PoS mainnet** (chain id 137).
4. Copy the **HTTPS** URL (not the WebSocket one). It looks like `https://polygon-mainnet.<provider>.com/v2/<token>`.
5. In the project folder: `cp .env.example .env`, then paste the URL after `POLYGON_RPC_URL=` and save.
   `.env` is git-ignored. Never paste the URL in a chat, a commit or a report; the token inside it is a credential for
   your free quota (not for any money).
6. Test it: `.venv/bin/python -m appl chain-check` (reads the latest block number and nothing else).

Free tiers cap `eth_getLogs` block ranges and monthly calls; the client surfaces those errors and does not work around
them. Historical depth beyond the provider's retention needs an archive plan, which is paid: out of scope.

## Measured on 2026-11-27 (V3.1)
- A keyless public endpoint (`1rpc.io/matic`) answered 32 calls, returned receipts for recent transactions, had no receipts for most transactions older than about 90 days, and then refused with HTTP 403. The client stopped at the refusal (no retry, no workaround). Details: `reports/v3_1_quality/blockchain_reconciliation.json`.
- Run the bounded campaign once your own endpoint is in `.env`: `.venv/bin/python -m appl v31-chain --n 300 --max-calls 900 --max-mb 40`, then `.venv/bin/python -m appl v31-report`.
- Free plans differ in archive depth and monthly call quotas: the campaign reports the archive coverage by transaction age and the calls used, so the free quota is measured, not assumed.
