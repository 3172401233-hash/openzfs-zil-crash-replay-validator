"""Requirement: replay and device failover must never rewrite TXG ownership."""
 
import pytest
 
from tests.factories import (
    commit_record,
    data_record,
    make_device,
    make_pool,
    mark_applied,
    zil_block,
)
from zil_recovery import ImportRejected, PoolState, RejectReason, attempt_import
 
 
def test_same_transaction_with_two_txgs_is_rejected():
    # Duplicate replay of an old ZIL block assigned the transaction a new TXG.
    pool = make_pool("tank", "ds1")
    first = [data_record("ds1", 100, 10), commit_record("ds1", 100, 10)]
    rewritten = [data_record("ds1", 100, 12), commit_record("ds1", 100, 12)]
 
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(zil_block("blk-a", "ds1", 10, first))
    pool.devices["slog1"] = make_device("tank", "slog1")
    pool.devices["slog1"].blocks.append(zil_block("blk-b", "ds1", 12, rewritten))
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.TXG_REASSIGNMENT
    assert pool.state is PoolState.REJECTED
    assert pool.datasets["ds1"].applied == {}
 
 
def test_applied_txg_conflict_with_log_is_rejected():
    pool = make_pool("tank", "ds1")
    mark_applied(pool.datasets["ds1"], txid=100, txg=10)
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-a",
            "ds1",
            11,
            [data_record("ds1", 100, 11), commit_record("ds1", 100, 11)],
        )
    )
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.TXG_REASSIGNMENT
 
 
def test_stale_log_cannot_overwrite_newer_committed_state():
    pool = make_pool("tank", "ds1")
    mark_applied(pool.datasets["ds1"], txid=100, txg=20, path="/newer")
    pool.devices["slog0"] = make_device("tank", "slog0")
    # A restored log device replays an older, never-seen-here transaction.
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-old",
            "ds1",
            11,
            [
                data_record("ds1", 99, 11, path="/newer", payload="stale"),
                commit_record("ds1", 99, 11),
            ],
        )
    )
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.STALE_TXG_OVERWRITE
    assert pool.datasets["ds1"].read_file("/newer").payload == "old"
 
 
def test_replay_preserves_original_txg():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-a",
            "ds1",
            17,
            [data_record("ds1", 100, 17), commit_record("ds1", 100, 17)],
        )
    )
 
    attempt_import(pool)
 
    assert pool.datasets["ds1"].applied == {100: 17}
    assert pool.datasets["ds1"].read_file("/f").txg == 17
