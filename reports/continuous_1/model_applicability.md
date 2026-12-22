# Which frozen models may be used continuously

All models were trained on decisions taken exactly h before the scheduled end (h = 30d, 14d, 7d, 72h, 24h, 6h or 1h), on prices
derived from trades, for markets at least one day old. Between those horizons no model is defined.

| Model | Where it applies | Used continuously? | Status |
|---|---|---|---|
| EM1 | all categories it was trained on, seven horizons | only in the window [E - h, E - h + h/12] | EXPERIMENTAL WINDOW |
| EM2-MF-0 | its registered domains and horizons | same window | EXPERIMENTAL WINDOW |
| C1 | pop-culture, 24h and 7d | only the first quote within 300 s after E - h | window not admitted |
| EM2-MF-A, EM2-MF-AX | need seven days of trade-price features | not run | inputs not collected |
| W1 | weather forecast | not wired | diagnostic only |

The window rule was tested offline before adoption (WINDOW-TOLERANCE-1, registered and committed before the result). The test
asks whether applying the model a little after the exact horizon costs log-likelihood. Figures: `window_tolerance.json`.

What this does **not** show: that any model beats the market price, live or otherwise. The test data had been explored before.
The difference between trade prices (training) and book midpoints (live) is not tested and remains a limitation.

"Continuous" therefore means: watch every change, but act only inside a model's window. A market 40 hours from its end is
watched and recorded, never scored. Repeated looks inside one window give one candidate, not many.
