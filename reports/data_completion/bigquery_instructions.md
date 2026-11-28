# BigQuery sandbox preparation

Google documents a sandbox with 1 TiB of query processing per month and no billing account requirement. A Google account and Google Cloud project are required. Open https://console.cloud.google.com/bigquery, sign in, and create a sandbox project without linking a billing account. Follow https://docs.cloud.google.com/bigquery/docs/sandbox.

Run `sql/polygon_schema.sql` first to inspect actual column names and partition columns. No historical data query has been verified here. For any subsequent query, filter a narrow range on the actual partitioning column and verified contract addresses. Check the dry-run estimate and set a maximum bytes billed limit below the remaining free quota before execution. A LIMIT on result rows alone does not limit scanning. Do not submit wallet identifiers or protected records without reviewing the query.
