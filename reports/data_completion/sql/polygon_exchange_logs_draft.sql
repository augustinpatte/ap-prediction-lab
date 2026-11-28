-- DRAFT ONLY: check column names and types using polygon_schema.sql first.
-- Dry-run and set maximum bytes billed below the remaining free quota before execution.
-- A one-day predicate still touches a monthly partition and can be expensive.
SELECT block_timestamp, address, transaction_hash, log_index, topics, data
FROM `bigquery-public-data.goog_blockchain_polygon_mainnet_us.logs`
WHERE block_timestamp >= TIMESTAMP('2025-01-01 00:00:00+00')
  AND block_timestamp < TIMESTAMP('2025-01-02 00:00:00+00')
  AND address = '0x4bfb41d5b3570defd03c39a9a4d8de6bd8b8982e';
