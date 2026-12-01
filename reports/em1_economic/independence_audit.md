# Independence audit

Training outcomes were known before **2026-10-01** (frozen manifest). The pilot's decision day is **2026-11-16**, after that cutoff.

* Previously studied ids scanned locally: 231,104 condition ids and
  57,234 token ids (every JSON, JSONL, Parquet, YAML and Markdown file under data, reports,
  experiments and config).
* Pool: 509 conditions. Exact-id overlap with studied conditions: 0. With studied tokens: 0.
* Event and related-event overlap: **UNKNOWN**. The provider returns no event id, so independence at event level cannot be established, and
  the report must not claim it. Slug families are reported as a conservative heuristic only.
* No outcome was read to establish independence.
