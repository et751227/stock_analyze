# Transaction recovery gate

The daily collector is a single-writer workload. A pending or unconfirmed transaction, malformed run record, or leftover run temporary file blocks new writes. Never remove these records merely to resume scheduling.

## Reconcile without writing

1. Stop the collector timer, verify the service and any manually started collector have exited, and keep all other writers for this dataset stopped. A client timeout alone does not establish that the database transaction ended. A DBA must verify no relevant backend is still running or waiting to commit. If uncertain, stay blocked.
2. Preserve a restricted backup of the entire data directory and the deployed source revision. Record the target database identity, run ID, date, original state, and file hashes. Verify the recorded plan filename and SHA256, both exact raw filenames and their SHA256, and both metadata filenames and hashes. Verify each response's requested and returned date, success status, and source. Missing or inconsistent evidence is a blocking incident. Do not substitute the newest raw file.
3. With the deployed parser, parse the two exact raw files and regenerate the rollback-only SQL plan. Compare its bytes to the recorded plan. Do not execute the plan against production as a reconciliation shortcut.
4. Use a consistent PostgreSQL read-only transaction to export all rows for that date from both snapshot tables and both ingestion-run rows. Compare every business-key and persisted data column with the expected parsed rows, including source, NULLs, numerics and unmatched database rows. Exclude only database-generated timestamps from business-field equality; separately inspect timestamps and completion metadata. Verify both ingestion runs have the correct date, dataset, source, COMPLETE status and counts. Compare numerics as exact decimals, not floats. Counts alone are insufficient.
5. Record one of MATCHED_EXPECTED_STATE, MISMATCHED_STATE, or UNKNOWN. A match establishes resulting state, not necessarily the identity of the transaction that produced it. A mismatch or unknown does not establish rollback. Keep writes blocked until reviewed remediation and a repeat comparison establish acceptable state.

## Release of a blocked run

There is deliberately no automatic unlock. With the timer stopped and the process lock held, an authorized operator may resolve a matched state only after preserving the original record and independent reconciliation evidence (including operator, time, database identity, file hashes, full comparison result and approval). Use an atomic durable replacement of the original record with status COMMITTED and an explicit reconciliation annotation that says the expected state was confirmed, not that the original commit was proven. Preserve original status, run ID and evidence references. A temporary record must be investigated and archived before removal; never discard it on sight. If evidence is incomplete, leave the gate closed. Resume only after checking every unresolved record. Record the decision in the private operational log.

## Evidence persistence and limits

Raw response, metadata and rollback plan are exclusively created, flushed, fsynced, read back, and their directory entries fsynced before any apply. The pending record is atomically replaced and its directory fsynced before database execution. A filesystem or device that does not honor fsync is outside this guarantee. Provision the private data root durably before startup. Retain raw/plan/run evidence in the existing restricted backup process; the one-time pre-cutover archive alone is not continuing coverage. Never publish raw evidence or private runtime details.

The procedure is a manual operational gate; no automated reconciliation or disaster-recovery guarantee is claimed. Test it in an isolated database before production authorization.
