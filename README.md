# openzfs-zil-crash-replay-validator
 
A deterministic simulator and validator for ZFS Intent Log (ZIL) recovery when
power loss, log-device (SLOG) failover and `zpool import` interleave. The
project models pools, datasets, log devices, ZIL blocks/records and data
blocks in memory, then replays the log through a fail-closed engine that
enforces the synchronous-write contract.
 
## Recovery guarantees
 
The engine in `zil_recovery/replay.py` enforces:
 
- **Exactly once.** Transactions are identified by `(dataset_guid, txid)`.
  Duplicate copies of an old ZIL block across device incarnations are applied
  once; later copies are counted as `skipped_already_committed`.
- **No acknowledged loss.** A transaction carrying a durable COMMIT record is
  either fully applied or rejects the import. Every referenced data block must
  exist and be readable (`MISSING_COMMIT_DATA`).
- **Atomic uncommitted drops.** A transaction without a COMMIT record was
  never acknowledged and is dropped whole, so torn writes never leave partial
  file state.
- **TXG ownership is immutable.** Replay never reassigns a TXG. The same txid
  seen with two TXGs, or a stale log TXG that would overwrite newer main
  storage, rejects the import (`TXG_REASSIGNMENT`, `STALE_TXG_OVERWRITE`).
- **Device identity is verified.** Only online devices currently claimed by
  the pool may contribute blocks, and each block's generation must match the
  device generation. Reused devices cannot reattribute old transactions
  (`DEVICE_NOT_CLAIMED`, `DEVICE_OFFLINE`, `STALE_BLOCK_GENERATION`,
  `UNREADABLE_BLOCK`, `FOREIGN_BLOCK_OWNER`).
- **Fail closed.** Any unverifiable condition raises `ImportRejected`, marks
  the pool `REJECTED` and mutates no dataset.
- **Bounded recovery.** A five-second deadline and hard caps on ZIL blocks,
  distinct TXGs, pending transactions and tracked device states are enforced
  while parsing (`RECOVERY_DEADLINE`, `*_LIMIT_EXCEEDED`). Bounds live in
  `RecoveryLimits` and are injectable for testing.
- **Readability and isolation.** Imported datasets and snapshots stay
  readable; recovering one pool never touches another pool.
 
## Layout
 
- `zil_recovery/model.py` — pool/dataset/device/ZIL domain model.
- `zil_recovery/replay.py` — the import-time replay engine and rejection
  reasons.
- `tests/factories.py` — deterministic crash-scenario builders.
- `tests/` — 42 tests mapping one-to-one onto the recovery requirements,
  including an end-to-end interleaved-crash scenario.
 
## Running
 
```bash
python3 -m venv .venv
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```
 
`attempt_import(pool, limits, clock=...)` returns an `ImportResult` on
success or raises `ImportRejected`; `recover_pool(...)` is the raising alias.
The optional `clock` callable makes the five-second budget deterministically
testable.
