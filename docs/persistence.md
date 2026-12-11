# Persistent state

SQLite uses WAL and foreign keys. Each successful command writes one runtime event inside the same transaction as its domain changes. The audit process appends a deterministic digest to its ordered event chain without storing request bodies.

The storage process creates a consistent SQLite backup and checks its integrity before atomically replacing `latest.snapshot`. Copy it outside the active volume before removing the volume. Restore to a separate database while the service is stopped, open the copy and run `PRAGMA integrity_check` before switching the configured path.

Schema initialization applies the root domain schema once. Ordered migration files are named by their intended application order and are applied under a write lock.

`removal_orders` keeps the full removal registration: candidate routes, the night roster, per-route impact analysis, the recommended route and, after confirmation, the removed route ID plus its original snapshot. Confirmation updates the order and marks the recommended route removed in one transaction, so a retry of an old order cannot remove a replacement route of the same color.
