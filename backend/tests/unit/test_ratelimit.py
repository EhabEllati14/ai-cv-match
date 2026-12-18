import pytest

from app.core.errors import AppError
from app.core.ratelimit import Limit, RateLimiter


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


async def test_allows_exactly_max_then_blocks_with_retry_after() -> None:
    clock = FakeClock()
    rl = RateLimiter(clock=clock)
    limit = Limit(3, 60)
    for _ in range(3):
        await rl.hit("k", limit)
    with pytest.raises(AppError) as exc:
        await rl.hit("k", limit)
    assert exc.value.code == "RATE_LIMITED"
    assert exc.value.details["retry_after"] == 60


async def test_window_slides() -> None:
    clock = FakeClock()
    rl = RateLimiter(clock=clock)
    limit = Limit(1, 10)
    await rl.hit("k", limit)
    clock.t += 10.0
    await rl.hit("k", limit)  # first hit left the window exactly at its boundary


async def test_keys_are_independent() -> None:
    rl = RateLimiter(clock=FakeClock())
    await rl.hit("a", Limit(1, 60))
    await rl.hit("b", Limit(1, 60))


async def test_eviction_keeps_memory_bounded() -> None:
    clock = FakeClock()
    rl = RateLimiter(clock=clock, max_keys=2)
    await rl.hit("a", Limit(5, 60))
    await rl.hit("b", Limit(5, 60))
    clock.t += 4000
    await rl.hit("c", Limit(5, 60))
    assert set(rl._hits) == {"c"}
