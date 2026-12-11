"""Requirements: explicit result within five seconds and hard memory caps."""
 
import time
 
import pytest
 
from tests.factories import (
    committed_transaction,
    make_device,
    make_pool,
    zil_block,
)
from zil_recovery import (
    ImportRejected,
    RecoveryLimits,
    RejectReason,
    attempt_import,
)
 
 
class FakeClock:
    """Deterministic monotonic clock the test can advance at will."""
 
    def __init__(self) -> None:
        self.now = 0.0
 
    def __call__(self) -> float:
        return self.now
 
    def advance(self, seconds: float) -> None:
        self.now += seconds
 
 
def _pool_with_blocks(count: int):
    pool = make_pool("tank", "ds1")
    device = make_device("tank", "slog0")
    for index in range(count):
        txid = 100 + index
        device.blocks.append(
            zil_block(
                f"blk-{index}",
                "ds1",
                10 + index,
                committed_transaction("ds1", txid, 10 + index, path=f"/f{index}"),
            )
        )
    pool.devices["slog0"] = device
    return pool
 
 
def test_recovery_computes_result_inside_five_second_budget():
    pool = _pool_with_blocks(50)
    limits = RecoveryLimits(deadline_seconds=5.0)
 
    started = time.monotonic()
    result = attempt_import(pool, limits)
    elapsed = time.monotonic() - started
 
    assert elapsed < 5.0
    assert result.elapsed_seconds < 5.0
    assert result.applied == 50
 
 
def test_deadline_breach_is_an_explicit_failure():
    clock = FakeClock()
    pool = _pool_with_blocks(3)
    limits = RecoveryLimits(deadline_seconds=5.0)
 
    # The first clock read establishes the start time; later reads jump past
    # the five-second budget, modelling a wedged log device mid-import.
    reads = 0
 
    def wedged_clock() -> float:
        nonlocal reads
        reads += 1
        return 0.0 if reads == 1 else 6.0
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits, clock=wedged_clock)
    assert exc.value.reason is RejectReason.RECOVERY_DEADLINE
 
 
def test_deadline_is_rechecked_during_large_scan():
    clock = FakeClock()
    pool = _pool_with_blocks(10)
    limits = RecoveryLimits(deadline_seconds=5.0)
 
    # Each block check consults the clock; simulate a slow device mid-scan.
    call_count = 0
 
    def slow_clock() -> float:
        nonlocal call_count
        call_count += 1
        return clock() + (6.0 if call_count > 4 else 0.0)
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits, clock=slow_clock)
    assert exc.value.reason is RejectReason.RECOVERY_DEADLINE
 
 
def test_zil_block_cap_is_enforced():
    pool = _pool_with_blocks(4)
    limits = RecoveryLimits(max_zil_blocks=3)
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits)
    assert exc.value.reason is RejectReason.BLOCK_LIMIT_EXCEEDED
 
 
def test_distinct_txg_cap_is_enforced():
    pool = _pool_with_blocks(4)
    limits = RecoveryLimits(max_distinct_txgs=2)
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits)
    assert exc.value.reason is RejectReason.TXG_LIMIT_EXCEEDED
 
 
def test_pending_transaction_cap_is_enforced():
    pool = _pool_with_blocks(4)
    limits = RecoveryLimits(max_pending_transactions=2)
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits)
    assert exc.value.reason is RejectReason.PENDING_LIMIT_EXCEEDED
 
 
def test_device_state_cap_is_enforced():
    pool = make_pool("tank", "ds1")
    for index in range(3):
        pool.devices[f"slog{index}"] = make_device("tank", f"slog{index}")
    limits = RecoveryLimits(max_device_states=2)
 
    with pytest.raises(ImportRejected) as exc:
        attempt_import(pool, limits)
    assert exc.value.reason is RejectReason.DEVICE_LIMIT_EXCEEDED
 
 
def test_result_reports_bounded_resource_counters():
    pool = _pool_with_blocks(3)
    result = attempt_import(pool, RecoveryLimits())
 
    assert result.zil_blocks_scanned == 3
    assert result.distinct_txgs == 3
    assert result.pending_transactions == 3
    assert result.device_states == 1
    for key, value in result.stats.items():
        assert isinstance(value, int)
