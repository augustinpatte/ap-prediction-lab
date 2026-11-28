-- Metadata only. Inspect partitioning and exact types before constructing a bounded data query.
SELECT table_name, column_name, data_type, is_partitioning_column
FROM `bigquery-public-data.goog_blockchain_polygon_mainnet_us.INFORMATION_SCHEMA.COLUMNS`
WHERE table_name IN ('blocks', 'logs', 'receipts', 'transactions', 'decoded_events')
ORDER BY table_name, ordinal_position;
