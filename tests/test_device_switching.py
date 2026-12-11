"""Requirement: device failover and reuse cannot change transaction ownership."""
 
import pytest
 
from tests.factories import (
    committed_transaction,
    make_device,
    make_pool,
    zil_block,
)
from zil_recovery import (
    DeviceState,
    ImportRejected,
    PoolState,
    RejectReason,
    attempt_import,
)
 
 
def test_block_from_reused_device_with_old_generation_is_rejected():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0", generation=2)
    # The block was written by generation 1 of this physical device before it
    # was re-provisioned into the pool.
    device.blocks.append(
        zil_block(
            "stale",
            "ds1",
            5,
            committed_transaction("ds1", 100, 5),
            generation=1,
        )
    )
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.STALE_BLOCK_GENERATION
    assert pool.state is PoolState.REJECTED
 
 
def test_unclaimed_device_is_rejected():
    pool = make_pool("tank", "ds1")
    foreign = make_device("otherpool", "slog9")
    foreign.blocks.append(
        zil_block("b", "ds1", 5, committed_transaction("ds1", 100, 5))
    )
    pool.devices["slog9"] = foreign
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.DEVICE_NOT_CLAIMED
 
 
def test_offline_device_holding_committed_data_fails_closed():
    pool = make_pool("tank", "ds1")
    dead = make_device("tank", "slog0", state=DeviceState.OFFLINE)
    dead.blocks.append(
        zil_block("b", "ds1", 5, committed_transaction("ds1", 100, 5))
    )
    pool.devices["slog0"] = dead
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.DEVICE_OFFLINE
    assert pool.datasets["ds1"].files == {}
 
 
def test_failover_to_new_device_replays_with_original_identity():
    # The old device died; its current-generation blocks were rebuilt onto a
    # fresh device. Ownership and TXG must remain unchanged.
    pool = make_pool("tank", "ds1")
    new_device = make_device("tank", "slog1", generation=1)
    new_device.blocks.append(
        zil_block("b1", "ds1", 10, committed_transaction("ds1", 100, 10))
    )
    pool.devices["slog1"] = new_device
 
    result = attempt_import(pool)
 
    assert result.applied == 1
    assert pool.datasets["ds1"].applied == {100: 10}
 
 
def test_torn_zil_block_is_not_guessed_at():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    block = zil_block(
        "torn",
        "ds1",
        10,
        committed_transaction("ds1", 100, 10),
    )
    from zil_recovery import BlockState
 
    block.state = BlockState.TORN
    device.blocks.append(block)
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.UNREADABLE_BLOCK
