# Scanner review

Offline. Each fix has a regression test in `tests/test_continuous_intake.py`. No file bound by the daily campaign was changed.

## Defects found and fixed

| Area | Defect | Fix |
|---|---|---|
| Category | 'elections' and 'ai' markets were filed as 'other' and never scored, although training counted them as politics and tech | the registered training rule, held equal by a test |
| Missing updates | a book was carried from one polled window to the next even with unread time between them | such a book is voided; so is any book after a truncated answer |
| Timestamp order | a fill could take a later book than the first one, after a disconnection, gap, restart or late-starting read | no fill unless the reading starts at or before the due time |
| Execution windows | polled data had no way to fill an order: sweeps rarely cover the minute, and an old window voided the current book | `due_orders` and `fill_from_window`, on a book rebuilt from that window alone |
| Receipt time | rows were stamped as received at the moment they were requested | stamped on arrival |
| Refusals | a 429 from Vike did not latch: it surfaced as a generic error | reported as 429, which latches |
| Isolation | the adapter did not check the quota shared with the daily replay | refuses below a floor of 325, and refuses if quota was never observed |
| Discovery | a listing read over several pages was called complete | complete only if read in one page |
| Data integrity | two processes could write one journal and open positions twice | exclusive lock |
| Schedule | a moved end date was ignored, so windows stayed on the old date | windows move; recorded in the journal |
| Settlement | the per-run cap counted markets that had not ended and always took the same ones first | counts attempts only, order rotates daily |

## Checked, no defect found
* Determinism: same input gives the same journal bytes (existing test).
* Repeated signals: one candidate per design, model, market and horizon; one position per market and account.
* Capital: exposure is capped per event (the replay's sizing function) and per correlated group; capital returns only after a
  verified on-chain resolution.
* Crash recovery: a half-written last line is set aside; any other damage stops the run.
* Real rows from the pilot arrive in receipt order, with no regression inside a book.

## Provider interface
`intake.py` is the whole surface: a polled provider implements `capabilities`, `discover`, `fetch` and is driven by `poll_once`; a
stream sends events, `Disconnected` and `Heartbeat` to `consume`. Neither loops, sleeps or connects.

## Still not built
* The live loop, any WebSocket client, and any scheduler.
* Contiguous (incremental) reading of only the markets inside a window, which [economics.md](economics.md) shows would be needed to
  see every window.
* A polled runner must read a closed execution window within two minutes, or the order expires unfilled.
