"""Helpers shared by the integration tests."""

import asyncio
import time
from collections.abc import Awaitable, Callable

import pytest


async def eventually[T](
    probe: Callable[[], Awaitable[T]],
    *,
    until: Callable[[T], bool] = bool,
    timeout_s: float = 10.0,
) -> T:
    """Poll ``probe`` until ``until(result)`` holds; fail the test after ``timeout_s``."""
    deadline = time.monotonic() + timeout_s
    while True:
        result = await probe()
        if until(result):
            return result
        if time.monotonic() > deadline:
            pytest.fail(f"condition not met within {timeout_s} s; last value: {result!r}")
        await asyncio.sleep(0.05)
