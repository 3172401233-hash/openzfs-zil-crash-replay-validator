"""Deterministic builders for crash/recovery test scenarios."""
 
from __future__ import annotations
 
from zil_recovery.model import (
    BlockState,
    DataBlock,
    Dataset,
    DeviceState,
    FileVersion,
    LogDevice,
    Pool,
    RecordType,
    Snapshot,
    ZILBlock,
    ZILRecord,
)
 
 
def make_pool(name: str = "tank", *dataset_guids: str) -> Pool:
    pool = Pool(name=name)
    for guid in dataset_guids or ("ds1",):
        pool.datasets[guid] = Dataset(guid=guid, name=f"{name}/{guid}")
    return pool
 
 
def make_device(
    pool_name: str,
    device_id: str = "slog0",
    *,
    generation: int = 1,
    state: DeviceState = DeviceState.ONLINE,
) -> LogDevice:
    return LogDevice(
        device_id=device_id,
        owner_pool=pool_name,
        generation=generation,
        state=state,
    )
 
 
def data_record(
    dataset_guid: str,
    txid: int,
    txg: int,
    *,
    path: str = "/f",
    payload: str = "payload",
    required_blocks: tuple[str, ...] = (),
    record_id: str | None = None,
) -> ZILRecord:
    return ZILRecord(
        record_id=record_id or f"rec-data-{dataset_guid}-{txid}",
        record_type=RecordType.DATA,
        dataset_guid=dataset_guid,
        txid=txid,
        txg=txg,
        path=path,
        payload=payload,
        required_blocks=required_blocks,
    )
 
 
def commit_record(dataset_guid: str, txid: int, txg: int) -> ZILRecord:
    return ZILRecord(
        record_id=f"rec-commit-{dataset_guid}-{txid}",
        record_type=RecordType.COMMIT,
        dataset_guid=dataset_guid,
        txid=txid,
        txg=txg,
    )
 
 
def zil_block(
    block_id: str,
    dataset_guid: str,
    txg: int,
    records: list[ZILRecord],
    *,
    state: BlockState = BlockState.STABLE,
    generation: int = 1,
) -> ZILBlock:
    return ZILBlock(
        block_id=block_id,
        dataset_guid=dataset_guid,
        txg=txg,
        records=records,
        state=state,
        generation=generation,
    )
 
 
def stable_block(block_id: str) -> DataBlock:
    return DataBlock(block_id=block_id, state=BlockState.STABLE)
 
 
def torn_block(block_id: str) -> DataBlock:
    return DataBlock(block_id=block_id, state=BlockState.TORN)
 
 
def committed_transaction(
    dataset_guid: str,
    txid: int,
    txg: int,
    *,
    path: str = "/f",
    payload: str = "payload",
    required_blocks: tuple[str, ...] = (),
) -> list[ZILRecord]:
    return [
        data_record(
            dataset_guid,
            txid,
            txg,
            path=path,
            payload=payload,
            required_blocks=required_blocks,
        ),
        commit_record(dataset_guid, txid, txg),
    ]
 
 
def mark_applied(dataset: Dataset, txid: int, txg: int, path: str = "/f") -> None:
    """Simulate a transaction already synced to main storage before crash."""
    dataset.applied[txid] = txg
    dataset.files[path] = FileVersion(path=path, txid=txid, txg=txg, payload="old")
 
 
def make_snapshot(dataset: Dataset, name: str, txg: int) -> Snapshot:
    snapshot = Snapshot(name=name, txg=txg)
    dataset.snapshots[name] = snapshot
    return snapshot
