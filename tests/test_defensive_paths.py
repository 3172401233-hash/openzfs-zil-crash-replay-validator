"""Coverage for defensive failure branches and model convenience methods."""
 
import pytest
 
from tests.factories import (
    BlockState,
    commit_record,
    data_record,
    make_device,
    make_pool,
    zil_block,
)
from zil_recovery import (
    DataBlock,
    ImportRejected,
    RejectReason,
    attempt_import,
    recover_pool,
)
 
 
def test_recover_pool_alias_behaves_like_attempt_import():
    pool = make_pool("tank", "ds1")
    pool.devices["slog0"] = make_device("tank", "slog0")
    pool.devices["slog0"].blocks.append(
        zil_block(
            "b",
            "ds1",
            10,
            [data_record("ds1", 100, 10), commit_record("ds1", 100, 10)],
        )
    )
 
    result = recover_pool(pool)
    assert result.applied == 1
 
 
def test_block_targeting_unknown_dataset_is_rejected():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    device.blocks.append(
        zil_block(
            "b",
            "ghost-dataset",
            10,
            [
                data_record("ghost-dataset", 100, 10),
                commit_record("ghost-dataset", 100, 10),
            ],
        )
    )
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.FOREIGN_BLOCK_OWNER
 
 
def test_record_targeting_unknown_dataset_is_rejected():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    # Block header names a valid dataset, but a record inside names another.
    block = zil_block(
        "b",
        "ds1",
        10,
        [
            data_record("ghost", 100, 10),
            commit_record("ghost", 100, 10),
        ],
    )
    device.blocks.append(block)
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.UNKNOWN_DATASET
 
 
def test_committed_transaction_without_data_records_is_rejected():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    device.blocks.append(zil_block("b", "ds1", 10, [commit_record("ds1", 100, 10)]))
    pool.devices["slog0"] = device
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool)
    assert exc.value.reason is RejectReason.MISSING_COMMIT_DATA
 
 
def test_model_readability_and_application_helpers():
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    block = zil_block(
        "b",
        "ds1",
        10,
        [data_record("ds1", 100, 10), commit_record("ds1", 100, 10)],
    )
    device.blocks.append(block)
    pool.devices["slog0"] = device
    pool.data_blocks["missing-ish"] = DataBlock(
        block_id="missing-ish", state=BlockState.MISSING
    )
 
    assert block.readable is True
    assert pool.data_blocks["missing-ish"].readable is False
 
    attempt_import(pool)
 
    assert pool.is_applied("ds1", 100) is True
    assert pool.is_applied("ds1", 999) is False
    assert pool.is_applied("ghost", 100) is False
 
 
def test_duplicate_committed_block_after_apply_is_skipped():
    pool = make_pool("tank", "ds1")
    records = [data_record("ds1", 100, 10), commit_record("ds1", 100, 10)]
    first = make_device("tank", "slog0")
    first.blocks.append(zil_block("b1", "ds1", 10, list(records)))
    second = make_device("tank", "slog1")
    second.blocks.append(zil_block("b2", "ds1", 10, list(records)))
    pool.devices["slog0"] = first
    pool.devices["slog1"] = second
 
    result = attempt_import(pool)
 
    assert result.applied == 1
    assert result.skipped_already_committed == 1
 
 
def test_third_copy_of_same_block_is_also_skipped():
    pool = make_pool("tank", "ds1")
    records = [data_record("ds1", 100, 10), commit_record("ds1", 100, 10)]
    for suffix in ("0", "1", "2"):
        device = make_device("tank", f"slog{suffix}")
        device.blocks.append(zil_block(f"b{suffix}", "ds1", 10, list(records)))
        pool.devices[f"slog{suffix}"] = device
 
    result = attempt_import(pool)
 
    assert result.applied == 1
    assert result.skipped_already_committed == 2
    assert pool.datasets["ds1"].applied == {100: 10}
