# Scanner integration status

**Not integrated.** No candidate passes gates G1 to G5, and the registration allows integration only for those that do.

The scanner code, its configuration and its frozen model list are unchanged by CONTINUOUS-3. It remains disabled.

## If a future model passes, what would change

* A second kind of trigger: evaluate on each fresh book at any time from 1 h to 30 d, instead of only inside windows. The existing one-position-per-market rule already stops repeated signals.
* A pinned model file with its hash, loaded like the frozen ones.
* Speed is not a constraint: about 0.16 ms per prediction for CT-C.
* CT-D would also need seven days of price history, which the current provider feed does not supply.
