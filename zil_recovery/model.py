"""In-memory model of a ZFS pool, its datasets and ZIL log devices.
 
The model intentionally abstracts on-disk layouts into plain Python objects so
that crash/recovery interleavings can be constructed deterministically in tests.
"""
 
from __future__ import annotations
 
from dataclasses import dataclass, field
from enum import Enum
 
 
class DeviceState(Enum):
    """Physical reachability of a log device."""
 
    ONLINE = "online"
    OFFLINE = "offline"
 
 
class BlockState(Enum):
    """Persistence state of a ZIL block or data block after a crash."""
 
    STABLE = "stable"
    TORN = "torn"
    MISSING = "missing"
 
 
class PoolState(Enum):
    """Lifecycle state of a pool relative to import."""
 
    UNIMPORTED = "unimported"
    IMPORTED = "imported"
    REJECTED = "rejected"
 
 
class RecordType(Enum):
    """ZIL record kinds.
 
    ``DATA`` carries file payload; ``COMMIT`` is the durable barrier that makes
    a transaction successful. A transaction without a committed COMMIT record
    was never acknowledged and must never surface after import.
    """
 
    DATA = "data"
    COMMIT = "commit"
 
 
@dataclass
class DataBlock:
    """A payload block referenced by a DATA record."""
 
    block_id: str
    state: BlockState = BlockState.STABLE
 
    @property
    def readable(self) -> bool:
        return self.state is BlockState.STABLE
 
 
@dataclass
class ZILRecord:
    """One record inside a ZIL block.
 
    Records belonging to the same ``(dataset_guid, txid)`` pair form one
    synchronous transaction. ``txg`` is the transaction group assigned at log
    time; replay must never reassign it.
    """
 
    record_id: str
    record_type: RecordType
    dataset_guid: str
    txid: int
    txg: int
    path: str | None = None
    payload: str | None = None
    required_blocks: tuple[str, ...] = ()
 
 
@dataclass
class ZILBlock:
    """A contiguous block of ZIL records on a log device."""
 
    block_id: str
    dataset_guid: str
    txg: int
    records: list[ZILRecord] = field(default_factory=list)
    state: BlockState = BlockState.STABLE
    # Generation of the log device that originally wrote this block. Used to
    # detect blocks left behind by a previous incarnation of a reused device.
    generation: int = 1
 
    @property
    def readable(self) -> bool:
        return self.state is BlockState.STABLE
 
 
@dataclass
class LogDevice:
    """A dedicated log (SLOG) device or a slice acting as one."""
 
    device_id: str
    owner_pool: str | None
    generation: int
    state: DeviceState = DeviceState.ONLINE
    blocks: list[ZILBlock] = field(default_factory=list)
 
 
@dataclass
class FileVersion:
    """A durable version of a file already present in main storage."""
 
    path: str
    txid: int
    txg: int
    payload: str
 
 
@dataclass
class Snapshot:
    """A read-only point-in-time view of a dataset."""
 
    name: str
    txg: int
    files: dict[str, FileVersion] = field(default_factory=dict)
 
 
@dataclass
class Dataset:
    """A dataset with its main-storage files and applied-transaction ledger."""
 
    guid: str
    name: str
    files: dict[str, FileVersion] = field(default_factory=dict)
    # txid -> txg for every transaction already applied to main storage.
    applied: dict[int, int] = field(default_factory=dict)
    snapshots: dict[str, Snapshot] = field(default_factory=dict)
 
    def read_file(self, path: str) -> FileVersion | None:
        return self.files.get(path)
 
 
@dataclass
class Pool:
    """A storage pool: datasets, log devices and the blocks they reference."""
 
    name: str
    datasets: dict[str, Dataset] = field(default_factory=dict)
    devices: dict[str, LogDevice] = field(default_factory=dict)
    data_blocks: dict[str, DataBlock] = field(default_factory=dict)
    state: PoolState = PoolState.UNIMPORTED
 
    def iter_log_blocks(self) -> list[tuple[LogDevice, ZILBlock]]:
        """Return every (device, block) pair currently held by the pool."""
        pairs: list[tuple[LogDevice, ZILBlock]] = []
        for device in self.devices.values():
            for block in device.blocks:
                pairs.append((device, block))
        return pairs
 
    def write_file(self, dataset: Dataset, record: ZILRecord) -> None:
        """Apply one DATA record to main storage idempotently."""
        version = FileVersion(
            path=record.path or "",
            txid=record.txid,
            txg=record.txg,
            payload=record.payload or "",
        )
        dataset.files[version.path] = version
        dataset.applied[record.txid] = record.txg
 
    def is_applied(self, dataset_guid: str, txid: int) -> bool:
        dataset = self.datasets.get(dataset_guid)
        return dataset is not None and txid in dataset.applied
