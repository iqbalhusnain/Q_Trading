# Recovery contract before fault injection

Scope is one audited account per local file, schema v4, frozen Strategy C.
Use WAL, synchronous FULL, foreign keys and BEGIN IMMEDIATE. Nested
savepoints release into the caller, never acknowledge them as commits.
A companion SQLite write transaction fences managed writers for the
connection lifetime. Heartbeat age alone never authorizes takeover.
Readers use a stable read transaction. Termination releases OS locks.

| Worker notification | Required restart |
| --- | --- |
| Before/after order stage, before fill insert, after fill, position, cash posting or strategy write | Discard uncommitted session including staged orders. Redeliver from its original opening. |
| During momentum, scheduled exit, between shared exit and entry, inside simultaneous batch | Roll back the entire open batch to the last committed boundary. |
| After confirmed isolated flip close | Keep close and its original paired intent. Restore only momentum from the pending action. Delete marker inside the completing session. |
| During valuation or input journal insertion | Neither daily equity nor its journal may survive alone. |
| After fill-day commit, valuation commit or committed no-fill day with exposure | Skip the acknowledged or unacknowledged committed prefix. Recover pending decisions and local bars from SQLite. |
| During online backup | Ignore staging directory. Source and previously published snapshots stay usable. |

The supervisor waits for a flushed checkpoint with a blocked child before
killing that child. Recovery runs in a fresh interpreter. Compare ordered
financial records, identities, strategy state and daily marks with an
uninterrupted account and independently reconstruct balances to USD 1e-6.
This tests process death only. It cannot simulate storage or power loss.

Reject missing sources, schema or identity drift, altered committed inputs,
failed independent reconstruction, orphan pending orders and inconsistent
markers before resuming. Never repair in place. Progress JSON is telemetry.
Use an independently verified online snapshot, restore into a new file and
replay the remaining immutable input. Preserve rejected evidence.
