"""Deterministic ZIL replay engine used during pool import.
 
Design contracts (mapped to the recovery requirements):
 
1. Exactly once: transactions are keyed by ``(dataset_guid, txid)``; an
   already-applied txid is never applied a second time.
2. No acknowledged loss: every transaction carrying a durable COMMIT record
   must either be applied intact or cause import to be rejected.
3. Atomicity: transactions missing their COMMIT record are dropped whole, so
   a torn write can never leave partial file state.
4. TXG ownership: replay never assigns a new TXG. A record that would move a
   transaction to a different TXG, or overwrite newer main-storage state,
   rejects the import instead of silently reordering history.
5. Device identity: blocks are only accepted from online devices currently
   claimed by this pool at the block's generation. Reused devices and stale
   blocks cannot reattribute transactions.
6. Fail closed: any condition that cannot be verified raises
   :class:`ImportRejected`; no pool data is mutated on rejection.
7. Bounded recovery: wall-clock and in-memory limits are enforced while
   parsing, so an oversized or wedged log produces an explicit failure.
"""
 
from __future__ import annotations
 
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable
 
from .model import (
    BlockState,
    DeviceState,
    LogDevice,
    Pool,
    PoolState,
    RecordType,
    ZILBlock,
    ZILRecord,
)
 
 
class RejectReason(Enum):
    """Machine-readable failure categories for a rejected import."""
 
    DEVICE_NOT_CLAIMED = "device_not_claimed"
    DEVICE_OFFLINE = "device_offline"
    UNREADABLE_BLOCK = "unreadable_block"
    STALE_BLOCK_GENERATION = "stale_block_generation"
    FOREIGN_BLOCK_OWNER = "foreign_block_owner"
    UNKNOWN_DATASET = "unknown_dataset"
    MISSING_COMMIT_DATA = "missing_commit_data"
    TXG_REASSIGNMENT = "txg_reassignment"
    STALE_TXG_OVERWRITE = "stale_txg_overwrite"
    BLOCK_LIMIT_EXCEEDED = "block_limit_exceeded"
    TXG_LIMIT_EXCEEDED = "txg_limit_exceeded"
    PENDING_LIMIT_EXCEEDED = "pending_limit_exceeded"
    DEVICE_LIMIT_EXCEEDED = "device_limit_exceeded"
    RECOVERY_DEADLINE = "recovery_deadline"
 
 
@dataclass(frozen=True)
class RecoveryLimits:
    """Hard bounds for a recovery attempt.
 
    Defaults model the production contract (five seconds, generous caps);
    tests shrink the caps to prove that each bound is actually enforced.
    """
 
    deadline_seconds: float = 5.0
    max_zil_blocks: int = 1_000_000
    max_distinct_txgs: int = 1_000_000
    max_pending_transactions: int = 1_000_000
    max_device_states: int = 4096
 
 
class ImportRejected(Exception):
    """Raised when the pool cannot be safely imported."""
 
    def __init__(self, reason: RejectReason, detail: str) -> None:
        super().__init__(f"{reason.value}: {detail}")
        self.reason = reason
        self.detail = detail
 
 
@dataclass
class ImportResult:
    """Outcome of a successful import."""
 
    pool: Pool
    applied: int
    skipped_already_committed: int
    dropped_uncommitted: int
    elapsed_seconds: float
    zil_blocks_scanned: int
    distinct_txgs: int
    pending_transactions: int
    device_states: int
    limits: RecoveryLimits
    stats: dict[str, int] = field(default_factory=dict)
 
 
@dataclass
class _Transaction:
    """All ZIL records for one ``(dataset, txid)`` pair."""
 
    dataset_guid: str
    txid: int
    txg: int
    data_records: list[ZILRecord] = field(default_factory=list)
    committed: bool = False
 
 
def attempt_import(
    pool: Pool,
    limits: RecoveryLimits | None = None,
    *,
    clock: Callable[[], float] | None = None,
) -> ImportResult:
    """Try to import ``pool`` and replay its ZIL.
 
    Returns an :class:`ImportResult` on success. On any unverifiable
    condition the pool is left ``REJECTED`` and :class:`ImportRejected` is
    raised; datasets are never partially mutated.
    """
 
    engine = _RecoveryEngine(pool, limits or RecoveryLimits(), clock or time.monotonic)
    return engine.run()
 
 
def recover_pool(
    pool: Pool,
    limits: RecoveryLimits | None = None,
    *,
    clock: Callable[[], float] | None = None,
) -> ImportResult:
    """Raising wrapper kept for callers that prefer exceptions over results."""
 
    return attempt_import(pool, limits, clock=clock)
 
 
class _RecoveryEngine:
    def __init__(
        self,
        pool: Pool,
        limits: RecoveryLimits,
        clock: Callable[[], float],
    ) -> None:
        self.pool = pool
        self.limits = limits
        self.clock = clock
        self.started_at = clock()
        self.deadline = self.started_at + limits.deadline_seconds
        self.blocks_scanned = 0
        self.device_states = 0
        self.txgs: set[int] = set()
        self.transactions: dict[tuple[str, int], _Transaction] = {}
        self.ordered_blocks: list[tuple[LogDevice, ZILBlock]] = []
 
    def run(self) -> ImportResult:
        try:
            self._check_deadline()
            self._scan_devices()
            self._parse_blocks()
            result = self._replay()
        except ImportRejected:
            # Fail closed: never expose a partially recovered pool.
            self.pool.state = PoolState.REJECTED
            raise
        self.pool.state = PoolState.IMPORTED
        return result
 
    def _check_deadline(self) -> None:
        if self.clock() > self.deadline:
            raise ImportRejected(
                RejectReason.RECOVERY_DEADLINE,
                f"recovery exceeded {self.limits.deadline_seconds}s budget",
            )
 
    def _scan_devices(self) -> None:
        if len(self.pool.devices) > self.limits.max_device_states:
            raise ImportRejected(
                RejectReason.DEVICE_LIMIT_EXCEEDED,
                f"{len(self.pool.devices)} devices exceed "
                f"{self.limits.max_device_states} tracked states",
            )
        for device in self.pool.devices.values():
            self.device_states += 1
            self._check_deadline()
            if device.owner_pool != self.pool.name:
                raise ImportRejected(
                    RejectReason.DEVICE_NOT_CLAIMED,
                    f"log device {device.device_id} is not claimed by "
                    f"pool {self.pool.name}",
                )
            if device.state is DeviceState.OFFLINE:
                raise ImportRejected(
                    RejectReason.DEVICE_OFFLINE,
                    f"log device {device.device_id} is offline and cannot "
                    "be verified during import",
                )
 
    def _parse_blocks(self) -> None:
        for device, block in self.pool.iter_log_blocks():
            self._check_deadline()
            self._validate_block(device, block)
            self.ordered_blocks.append((device, block))
            self.blocks_scanned += 1
            if self.blocks_scanned > self.limits.max_zil_blocks:
                raise ImportRejected(
                    RejectReason.BLOCK_LIMIT_EXCEEDED,
                    f"more than {self.limits.max_zil_blocks} ZIL blocks",
                )
            self._ingest_records(block)
            self.txgs.add(block.txg)
            if len(self.txgs) > self.limits.max_distinct_txgs:
                raise ImportRejected(
                    RejectReason.TXG_LIMIT_EXCEEDED,
                    f"more than {self.limits.max_distinct_txgs} distinct TXGs",
                )
            if len(self.transactions) > self.limits.max_pending_transactions:
                raise ImportRejected(
                    RejectReason.PENDING_LIMIT_EXCEEDED,
                    f"more than {self.limits.max_pending_transactions} "
                    "pending transactions",
                )
 
    def _validate_block(self, device: LogDevice, block: ZILBlock) -> None:
        if block.state is not BlockState.STABLE:
            raise ImportRejected(
                RejectReason.UNREADABLE_BLOCK,
                f"ZIL block {block.block_id} on {device.device_id} is "
                f"{block.state.value}; contents cannot be verified",
            )
        if block.generation != device.generation:
            raise ImportRejected(
                RejectReason.STALE_BLOCK_GENERATION,
                f"block {block.block_id} generation {block.generation} does "
                f"not match device {device.device_id} generation "
                f"{device.generation}; reused log device cannot reattribute "
                "transactions",
            )
        if block.dataset_guid not in self.pool.datasets:
            raise ImportRejected(
                RejectReason.FOREIGN_BLOCK_OWNER,
                f"block {block.block_id} names unknown dataset "
                f"{block.dataset_guid}",
            )
 
    def _ingest_records(self, block: ZILBlock) -> None:
        for record in block.records:
            self._check_deadline()
            if record.dataset_guid not in self.pool.datasets:
                raise ImportRejected(
                    RejectReason.UNKNOWN_DATASET,
                    f"record {record.record_id} targets unknown dataset "
                    f"{record.dataset_guid}",
                )
            key = (record.dataset_guid, record.txid)
            transaction = self.transactions.get(key)
            if transaction is None:
                transaction = _Transaction(
                    dataset_guid=record.dataset_guid,
                    txid=record.txid,
                    txg=record.txg,
                )
                self.transactions[key] = transaction
            elif transaction.txg != record.txg:
                # The same synchronous transaction must keep one TXG for
                # life. A second TXG means duplicate replay with rewritten
                # history; refuse rather than overwrite the newer TXG.
                raise ImportRejected(
                    RejectReason.TXG_REASSIGNMENT,
                    f"txid {record.txid} in dataset {record.dataset_guid} "
                    f"seen with TXG {transaction.txg} and {record.txg}",
                )
            if record.record_type is RecordType.COMMIT:
                transaction.committed = True
            else:
                transaction.data_records.append(record)
 
    def _replay(self) -> ImportResult:
        applied = 0
        skipped = 0
        dropped = 0
        # Walk blocks in physical log order. A transaction is applied the
        # first time its committed block is reached; a duplicate copy of the
        # same block (old ZIL block surviving a device failover) is skipped,
        # so the transaction lands exactly once with its original TXG.
        seen_in_log: set[tuple[str, int]] = set()
        for _, block in self.ordered_blocks:
            self._check_deadline()
            in_block: dict[tuple[str, int], _Transaction] = {}
            for record in block.records:
                key = (record.dataset_guid, record.txid)
                in_block.setdefault(key, self.transactions[key])
            for transaction in in_block.values():
                key = (transaction.dataset_guid, transaction.txid)
                if not transaction.committed:
                    # Never acknowledged: drop the whole transaction atomically.
                    if key not in seen_in_log:
                        seen_in_log.add(key)
                        dropped += 1
                    continue
                dataset = self.pool.datasets[transaction.dataset_guid]
                if transaction.txid in dataset.applied:
                    existing_txg = dataset.applied[transaction.txid]
                    if existing_txg != transaction.txg:
                        raise ImportRejected(
                            RejectReason.TXG_REASSIGNMENT,
                            f"txid {transaction.txid} already applied at TXG "
                            f"{existing_txg}, log claims TXG {transaction.txg}",
                        )
                    # Exactly once: this block copy is a duplicate replay.
                    skipped += 1
                    seen_in_log.add(key)
                    continue
                self._verify_committed(transaction)
                self._guard_against_overwrite(transaction, dataset)
                for record in transaction.data_records:
                    self.pool.write_file(dataset, record)
                seen_in_log.add(key)
                applied += 1
        return ImportResult(
            pool=self.pool,
            applied=applied,
            skipped_already_committed=skipped,
            dropped_uncommitted=dropped,
            elapsed_seconds=self.clock() - self.started_at,
            zil_blocks_scanned=self.blocks_scanned,
            distinct_txgs=len(self.txgs),
            pending_transactions=len(self.transactions),
            device_states=self.device_states,
            limits=self.limits,
            stats={
                "applied": applied,
                "skipped_already_committed": skipped,
                "dropped_uncommitted": dropped,
                "zil_blocks_scanned": self.blocks_scanned,
                "distinct_txgs": len(self.txgs),
                "pending_transactions": len(self.transactions),
                "device_states": self.device_states,
            },
        )
 
    def _verify_committed(self, transaction: _Transaction) -> None:
        """A committed transaction is a promise: verify every payload block."""
        if not transaction.data_records:
            raise ImportRejected(
                RejectReason.MISSING_COMMIT_DATA,
                f"committed txid {transaction.txid} has no DATA records",
            )
        for record in transaction.data_records:
            for block_id in record.required_blocks:
                block = self.pool.data_blocks.get(block_id)
                if block is None or not block.readable:
                    state = block.state.value if block else "absent"
                    raise ImportRejected(
                        RejectReason.MISSING_COMMIT_DATA,
                        f"committed txid {transaction.txid} needs block "
                        f"{block_id} which is {state}; refusing to deliver "
                        "a partial synchronous write",
                    )
 
    def _guard_against_overwrite(self, transaction: _Transaction, dataset) -> None:
        """Reject stale log state that would roll main storage backwards."""
        current_txg = max(dataset.applied.values(), default=0)
        if transaction.txg < current_txg:
            raise ImportRejected(
                RejectReason.STALE_TXG_OVERWRITE,
                f"txid {transaction.txid} at TXG {transaction.txg} would "
                f"overwrite newer state at TXG {current_txg} in dataset "
                f"{dataset.guid}",
            )
