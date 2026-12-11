"""Requirement: torn writes never produce partial file state."""
 
import pytest
 
from tests.factories import (
    commit_record,
    data_record,
    make_device,
    make_pool,
    stable_block,
    torn_block,
    zil_block,
)
from zil_recovery import ImportRejected, PoolState, RejectReason, attempt_import
 
 
def test_commit_without_completed_data_block_rejects_import():
    # COMMIT reached the log and the client may have been told "done", but
    # the referenced payload block never finished writing.
    pool = make_pool("tank", "ds1")
    pool.data_blocks["b1"] = torn_block("b1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-1",
            "ds1",
            10,
            [
                data_record("ds1", 100, 10, required_blocks=("b1",)),
                commit_record("ds1", 100, 10),
            ],
        )
    )
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.MISSING_COMMIT_DATA
    assert pool.state is PoolState.REJECTED
    assert pool.datasets["ds1"].files == {}
 
 
def test_missing_block_for_committed_transaction_rejects_import():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-1",
            "ds1",
            10,
            [
                data_record("ds1", 100, 10, required_blocks=("ghost",)),
                commit_record("ds1", 100, 10),
            ],
        )
    )
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.MISSING_COMMIT_DATA
 
 
def test_uncommitted_transaction_is_dropped_whole():
    # Power died between DATA and COMMIT: the write was never acknowledged.
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block("blk-1", "ds1", 10, [data_record("ds1", 100, 10, path="/x")])
    )
 
    result = attempt_import(pool)
 
    assert result.dropped_uncommitted == 1
    assert result.applied == 0
    assert pool.datasets["ds1"].files == {}
    assert pool.datasets["ds1"].applied == {}
 
 
def test_partial_multi_file_transaction_leaves_no_trace():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    records = [
        data_record("ds1", 100, 10, path="/a"),
        data_record("ds1", 100, 10, path="/b"),
        # No COMMIT record: the whole transaction must vanish.
    ]
    pool.devices["slog0"].blocks.append(zil_block("blk-1", "ds1", 10, records))
 
    result = attempt_import(pool)
 
    assert result.dropped_uncommitted == 1
    assert pool.datasets["ds1"].files == {}
 
 
def test_committed_transaction_with_all_blocks_applies_intact():
    pool = make_pool("tank", "ds1")
    pool.data_blocks["b1"] = stable_block("b1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-1",
            "ds1",
            10,
            [
                data_record(
                    "ds1", 100, 10, path="/f", required_blocks=("b1",)
                ),
                commit_record("ds1", 100, 10),
            ],
        )
    )
 
    result = attempt_import(pool)
 
    assert result.applied == 1
    assert pool.datasets["ds1"].read_file("/f").payload == "payload"
