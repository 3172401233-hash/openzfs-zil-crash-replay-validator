"""Requirement: every synchronous transaction is applied exactly once."""
 
import pytest
 
from tests.factories import (
    committed_transaction,
    make_device,
    make_pool,
    mark_applied,
    zil_block,
)
from zil_recovery import attempt_import
 
 
def test_duplicate_zil_blocks_apply_transaction_once():
    # The same old ZIL block survives on both the failed and the failover
    # log device, so the transaction appears twice in the scan.
    pool = make_pool("tank", "ds1")
    records = committed_transaction("ds1", txid=100, txg=10)
    old_block = zil_block("blk-old", "ds1", 10, list(records))
    dup_block = zil_block("blk-dup", "ds1", 10, list(records))
 
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(old_block)
    pool.devices["slog1"] = make_device("tank", "slog1")
    pool.devices["slog1"].blocks.append(dup_block)
 
    result = attempt_import(pool)
 
    assert result.applied == 1
    assert result.skipped_already_committed == 1
    assert pool.datasets["ds1"].applied == {100: 10}
    assert pool.datasets["ds1"].read_file("/f").txid == 100
 
 
def test_already_synced_transaction_is_not_replayed():
    pool = make_pool("tank", "ds1")
    dataset = pool.datasets["ds1"]
    mark_applied(dataset, txid=100, txg=10)
 
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block("blk-old", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
 
    result = attempt_import(pool)
 
    assert result.applied == 0
    assert result.skipped_already_committed == 1
    assert dataset.read_file("/f").payload == "old"
 
 
def test_distinct_transactions_all_apply_once_each():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "blk-1",
            "ds1",
            10,
            committed_transaction("ds1", 100, 10, path="/a")
            + committed_transaction("ds1", 101, 10, path="/b"),
        )
    )
 
    result = attempt_import(pool)
 
    assert result.applied == 2
    assert set(pool.datasets["ds1"].applied) == {100, 101}
 
 
def test_replay_is_idempotent_across_repeated_imports():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block("blk-1", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
 
    first = attempt_import(pool)
    second = attempt_import(pool)
 
    assert first.applied == 1
    assert second.applied == 0
    assert second.skipped_already_committed == 1
