# EM1 diagnostic command

Status: experimental and incomplete. Confirmatory mode is disabled. The public resolution adapter records evidence but does not prove redeemability or apply a live payout. The original live reference convention is unverified. Do not treat this command as a completed prospective research engine.

Commands actually run from the repository root:

```sh
.venv/bin/python -m appl em1-paper --help
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 0.2 --state data/em1_paper/diagnostic.db --max-markets 3 --max-mb 2 --immediate-diagnostic
```

The second command was interrupted with Ctrl-C during discovery. It was then restarted with:

```sh
.venv/bin/python -m appl em1-paper --mode diagnostic --minutes 0.2 --state data/em1_paper/diagnostic.db --max-markets 3 --max-mb 2 --immediate-diagnostic --resume
```

The immediate option evaluates the existing 1h model only if a permitted market is discovered; it is an engineering invocation, not a genuine scheduled EM1 decision. The measured run found none. Use a new state path for a new run. The same mode, sampling configuration, model and immediate setting are required when resuming. The scheduler allows up to 10 seconds of invocation delay but requires all inputs by the scheduled cutoff. The maximum A/B receipt skew is 2 seconds. Post-latency execution uses validated REST books, not a claim about the first exchange-wide quote change. The fee schedule is assumed historical cost, not verified live fees; cash- or depth-constrained partial fills differ from the original allocation. Public redemption is not applied.

The HTTP client now meters decoded response chunks, including error bodies, and serializes response reads within a client. A chunk may exceed the remaining cap, and compressed transport overhead, buffered interrupted data, and simultaneous independent clients are not fully metered. Cumulative usage is recorded in the project ledger. Inspect the implementation checklist before relying on the program.

Public endpoint references: [Gamma market listing](https://docs.polymarket.com/api-reference/markets/list-markets), [CLOB order book](https://docs.polymarket.com/api-reference/market-data/get-order-book), and [resolution state](https://docs.polymarket.com/api-reference/markets/get-resolution-state). The documented resolution fields do not by themselves demonstrate redeemability.

The commands above document the earlier implementation. Its database has the older fingerprint and cannot safely resume with the current code. Use a new diagnostic state after resolving data-use authorization; an audited migration has not been implemented.
