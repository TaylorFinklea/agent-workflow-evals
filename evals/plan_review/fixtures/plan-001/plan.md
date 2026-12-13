# Dispatch queue

Request: Move the pending queue to an explicit state field while preserving queue membership at cutover. The board is offline during the upgrade.

1. Save an offline database snapshot and the current pending IDs. In a transaction, add a non-null text column state to parcels with default 'pending'. Keep sent_at for the history panel.
2. Replace the pending view with a filter on state = 'pending'. Commit and switch the writer to set state to 'sent' alongside sent_at on dispatch.
3. Compare pending IDs before and after the upgrade. On a scratch copy also confirm that a new parcel enters the queue on insertion and leaves on dispatch. Restore the snapshot and previous writer before reopening if any check fails.
