"""Requirements: datasets/snapshots stay readable; unaffected pools keep I/O."""
 
from tests.factories import (
    committed_transaction,
    make_device,
    make_pool,
    make_snapshot,
    mark_applied,
    zil_block,
)
from zil_recovery import PoolState, attempt_import
 
 
def test_dataset_files_remain_readable_after_import():
    pool = make_pool("tank", "ds1")
    mark_applied(pool.datasets["ds1"], txid=50, txg=5, path="/existing")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block("b", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
 
    result = attempt_import(pool)
 
    assert pool.state is PoolState.IMPORTED
    assert pool.datasets["ds1"].read_file("/existing").txid == 50
    assert pool.datasets["ds1"].read_file("/f").txid == 100
    assert result.pool is pool
 
 
def test_snapshots_remain_readable_after_import():
    pool = make_pool("tank", "ds1")
    snapshot = make_snapshot(pool.datasets["ds1"], "snap1", txg=3)
    mark_applied(pool.datasets["ds1"], txid=40, txg=4, path="/snap-file")
    snapshot.files["/snap-file"] = pool.datasets["ds1"].files["/snap-file"]
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block("b", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
 
    attempt_import(pool)
 
    assert "snap1" in pool.datasets["ds1"].snapshots
    assert pool.datasets["ds1"].snapshots["snap1"].files["/snap-file"].txid == 40
 
 
def test_recovery_of_one_pool_does_not_touch_another_pool():
    damaged = make_pool("damaged", "ds1")
    damaged.devices["slog0"] = make_device("damaged", "slog0")
    damaged.devices["slog0"].blocks.append(
        zil_block("b", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
 
    healthy = make_pool("healthy", "ds1")
    mark_applied(healthy.datasets["ds1"], txid=1, txg=1, path="/keep")
 
    attempt_import(damaged)
 
    assert healthy.state is PoolState.UNIMPORTED
    assert healthy.datasets["ds1"].read_file("/keep").txid == 1
 
 
def test_rejected_pool_leaves_snapshots_intact():
    import pytest
 
    from tests.factories import commit_record, data_record, torn_block
    from zil_recovery import ImportRejected, RejectReason
 
    pool = make_pool("tank", "ds1")
    make_snapshot(pool.datasets["ds1"], "snap1", txg=1)
    pool.data_blocks["b1"] = torn_block("b1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "b",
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
    assert "snap1" in pool.datasets["ds1"].snapshots
    assert pool.state is PoolState.REJECTED
