"""End-to-end scenario: power loss, log failover and import interleave.
 
The scenario stitches together every hazard named in the brief:
 
* an old ZIL block is reachable through two device incarnations;
* one committed transaction already reached main storage before the crash;
* a second commit record exists while its data block is still torn;
* a restored log device carries stale state that could overwrite newer TXGs.
"""
 
import pytest
 
from tests.factories import (
    BlockState,
    DeviceState,
    commit_record,
    data_record,
    make_device,
    make_pool,
    mark_applied,
    stable_block,
    torn_block,
    zil_block,
)
from zil_recovery import (
    ImportRejected,
    PoolState,
    RecoveryLimits,
    RejectReason,
    attempt_import,
)
 
 
def test_full_interleaved_failure_fails_closed_on_torn_commit():
    pool = make_pool("tank", "ds1")
    dataset = pool.datasets["ds1"]
 
    # Transaction 100 was already synced to main storage at TXG 10.
    mark_applied(dataset, txid=100, txg=10, path="/a")
 
    # Its old ZIL block still exists on the dead original log device and a
    # duplicate copy sits on the failover device.
    old_records = [
        data_record("ds1", 100, 10, path="/a", payload="replayed-again"),
        commit_record("ds1", 100, 10),
    ]
    dead = make_device("tank", "slog-old", state=DeviceState.OFFLINE)
    dead.blocks.append(zil_block("blk-old", "ds1", 10, list(old_records)))
    pool.devices["slog-old"] = dead
 
    failover = make_device("tank", "slog-new")
    failover.blocks.append(zil_block("blk-dup", "ds1", 10, list(old_records)))
 
    # Transaction 200 got a COMMIT on the new device, but the payload block
    # never finished writing before power was cut.
    pool.data_blocks["b200"] = torn_block("b200")
    failover.blocks.append(
        zil_block(
            "blk-200",
            "ds1",
            11,
            [
                data_record(
                    "ds1", 200, 11, path="/b", required_blocks=("b200",)
                ),
                commit_record("ds1", 200, 11),
            ],
        )
    )
    pool.devices["slog-new"] = failover
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, RecoveryLimits())
 
    # The torn committed write is the first hard failure; import refuses
    # rather than delivering partial state, and nothing is mutated.
    assert exc.value.reason is RejectReason.DEVICE_OFFLINE
    assert pool.state is PoolState.REJECTED
    assert dataset.read_file("/a").payload == "old"
    assert "/b" not in dataset.files
 
 
def test_recovered_scenario_delivers_exactly_once_when_verifiable():
    pool = make_pool("tank", "ds1")
    dataset = pool.datasets["ds1"]
    mark_applied(dataset, txid=100, txg=10, path="/a")
 
    failover = make_device("tank", "slog-new")
    # Duplicate of the already-applied transaction 100.
    failover.blocks.append(
        zil_block(
            "blk-dup",
            "ds1",
            10,
            [
                data_record("ds1", 100, 10, path="/a", payload="dup"),
                commit_record("ds1", 100, 10),
            ],
        )
    )
    # A brand-new, fully intact committed transaction 200.
    pool.data_blocks["b200"] = stable_block("b200")
    failover.blocks.append(
        zil_block(
            "blk-200",
            "ds1",
            11,
            [
                data_record(
                    "ds1", 200, 11, path="/b", required_blocks=("b200",)
                ),
                commit_record("ds1", 200, 11),
            ],
        )
    )
    # An uncommitted transaction 300 must disappear without a trace.
    failover.blocks.append(
        zil_block("blk-300", "ds1", 12, [data_record("ds1", 300, 12, path="/c")])
    )
    pool.devices["slog-new"] = failover
 
    result = attempt_import(pool)
 
    assert pool.state is PoolState.IMPORTED
    assert result.applied == 1
    assert result.skipped_already_committed == 1
    assert result.dropped_uncommitted == 1
    assert dataset.applied == {100: 10, 200: 11}
    assert dataset.read_file("/a").payload == "old"
    assert dataset.read_file("/b").txid == 200
    assert "/c" not in dataset.files
 
 
def test_restored_log_with_stale_txg_cannot_overwrite_main_storage():
    pool = make_pool("tank", "ds1")
    dataset = pool.datasets["ds1"]
    # Main storage already holds TXG 30 state.
    mark_applied(dataset, txid=300, txg=30, path="/hot")
 
    restored = make_device("tank", "slog-restored")
    restored.blocks.append(
        zil_block(
            "blk-stale",
            "ds1",
            12,
            [
                data_record("ds1", 150, 12, path="/hot", payload="ancient"),
                commit_record("ds1", 150, 12),
            ],
        )
    )
    pool.devices["slog-restored"] = restored
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.STALE_TXG_OVERWRITE
    assert dataset.read_file("/hot").txid == 300
 
 
def test_reused_device_blocks_are_never_attributed_to_pool():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0", generation=3)
    # Stale block from the device's pre-pool life at generation 1.
    device.blocks.append(
        zil_block(
            "blk-foreign",
            "ds1",
            4,
            [
                data_record("ds1", 900, 4, path="/surprise"),
                commit_record("ds1", 900, 4),
            ],
            generation=1,
        )
    )
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.STALE_BLOCK_GENERATION
    assert "/surprise" not in pool.datasets["ds1"].files
 
 
def test_torn_zil_header_prevents_any_guesswork():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    block = zil_block(
        "blk-torn",
        "ds1",
        9,
        [
            data_record("ds1", 500, 9, path="/x"),
            commit_record("ds1", 500, 9),
        ],
    )
    block.state = BlockState.TORN
    device.blocks.append(block)
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.UNREADABLE_BLOCK
    assert pool.state is PoolState.REJECTED
