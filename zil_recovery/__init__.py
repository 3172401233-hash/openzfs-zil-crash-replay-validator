"""ZIL crash-replay validator.
 
The package models a ZFS Intent Log recovery across power loss, log-device
failover and pool import, and enforces exactly-once, atomic, fail-closed
replay semantics with bounded memory and a bounded recovery window.
"""
 
from .model import (
    BlockState,
    DataBlock,
    Dataset,
    DeviceState,
    FileVersion,
    LogDevice,
    Pool,
    PoolState,
    RecordType,
    Snapshot,
    ZILBlock,
    ZILRecord,
)
from .replay import (
    ImportRejected,
    ImportResult,
    RecoveryLimits,
    RejectReason,
    attempt_import,
    recover_pool,
)
 
__all__ = [
    "BlockState",
    "DataBlock",
    "Dataset",
    "DeviceState",
    "FileVersion",
    "ImportRejected",
    "ImportResult",
    "LogDevice",
    "Pool",
    "PoolState",
    "RecoveryLimits",
    "RejectReason",
    "RecordType",
    "Snapshot",
    "ZILBlock",
    "ZILRecord",
    "attempt_import",
    "recover_pool",
]
