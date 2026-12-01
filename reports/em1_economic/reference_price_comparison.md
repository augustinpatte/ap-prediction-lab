# Reference-price comparison (R0 versus R1)

* **R0** is the original frozen model with its original input (first-outcome historical price grids at five-minute, hourly and daily resolution,
  original maximum observation age). Its exact displayed-price convention for wide spreads cannot be reconstructed from the archive.
* **R1** is the same frozen coefficients evaluated on the midpoint of the first-outcome quote in force at the decision time (last archive row received at
  or before it). R1 is not R0 and is never substituted for it. Only R1 is evaluated, and it carries the configuration id `EM1-R1-RECORDED-MIDPOINT`.
* **Decisions changed by the convention: not quantifiable now.** A comparison needs the same market and instant under both inputs. The A2 journal (R0
  inputs) covers 2024-12 to 2026-02 and the archive begins 2026-07-25, so there is no overlap. The comparison becomes possible only with a source that
  records both a price-history grid and book quotes for the same markets (for example the prospective recorder).
