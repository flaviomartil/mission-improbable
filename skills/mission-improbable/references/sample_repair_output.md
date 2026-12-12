# Sample Local Subgraph Repair Output

When `primary_api_ds` fails mid-run with `checksum_mismatch`:

1. Completed milestones `lit_fetch`, `schema_parse`, and `env_lock` are **preserved**.
2. `primary_api_ds` is swapped out for `mirror_local_ds` (`branch_group: dataset_source`).
3. RCPSP re-schedules the remaining frontier within the `60.0` budget and `75.0m` deadline.
4. All acceptance receipts (`AC-1`) pass and the SQLite hash-chain verifies cleanly.
