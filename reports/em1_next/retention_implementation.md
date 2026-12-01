# Retention implementation

Date: 2026-11-29

## Design

`src/appl/em1_paper/retention.py` separates permanent scientific evidence from disposable raw
observations. Age alone never authorizes deletion.

Permanent or protected classes include:

- Portfolio databases and their journals.
- Download and resource-profile records.
- Reports, experiments, configuration and preregistration manifests.
- Processed research datasets and the Vike sample.
- Files referenced by a report or manifest.
- Raw segments referenced by an open position.
- Unreadable files and unsupported file types.

Disposable raw observations include:

- Old raw segments that are not referenced and not needed by an open position.
- Duplicate non-compressible segments, where one copy is kept.
- Old JSONL or log segments that can be compressed with a verified round trip.

## Dry run

`reports/em1_next/retention_dry_run.json` is a real dry run over the repository with 30 days:

- Eligible deletions: 0.
- Protected files: 2, both referenced by reports or manifests.
- Recent files not eligible: 25,319.
- Estimated reclaimable bytes: 0.

This is the expected result. The repository's raw data is recent or referenced, and the planner
correctly refuses to delete it.

## Apply behaviour

`apply_retention` is transactional:

1. It refuses a plan that is not a dry-run plan.
2. It verifies each file's SHA-256 immediately before moving it.
3. It stages files in a quarantine directory under `data/.retention_trash/`.
4. It verifies compression by decompressing and comparing the digest.
5. It runs SQLite integrity checks on every portfolio database.
6. On any failure, it restores every staged file and removes compression outputs.
7. On success, it removes the quarantine directory and reports reclaimed bytes.

No real dataset was deleted during this campaign. The tests use synthetic temporary files.

## Commands

Preview:

`.venv/bin/python -m appl em1-retention --days 30`

Apply after reviewing the preview:

`.venv/bin/python -m appl em1-retention --days 30 --apply`

The apply command is intentionally separate. It is not run automatically and it is not a background
daemon.
