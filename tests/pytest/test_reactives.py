"""Tests for `shiny.reactive`."""

import asyncio
import warnings
from typing import Any, Callable, List

import pytest

from shiny import App, render, req, ui
from shiny._connection import MockConnection
from shiny._deprecated import ShinyDeprecationWarning
from shiny.reactive import Value
from shiny.reactive import _core as reactive_core
from shiny.reactive import calc, effect, event, flush, invalidate_later, isolate
from shiny.reactive._core import ReactiveWarning
from shiny.types import ActionButtonValue, SilentException

from .mocktime import MockTime, yield_event_loop


@pytest.mark.asyncio
async def test_flush_runs_newly_invalidated():
    """
    Make sure that a flush will also run any calcs that were invalidated during the
    flush.
    """

    v1 = Value(1)
    v2 = Value(2)

    v2_result = None

    # In practice, on the first flush, Effects run in the order that they were created.
    # Our test checks that o2 runs _after_ o1.
    @effect()
    def o2():
        nonlocal v2_result
        v2_result = v2()

    @effect()
    def o1():
        v2.set(v1())

    await flush()
    assert v2_result == 1
    assert o2._exec_count == 2
    assert o1._exec_count == 1


@pytest.mark.asyncio
async def test_flush_runs_newly_invalidated_async():
    """
    Make sure that a flush will also run any calcs that were invalidated during the
    flush. (Same as previous test, but async.)
    """

    v1 = Value(1)
    v2 = Value(2)

    v2_result = None

    # In practice, on the first flush, Effects run in the order that they were
    # created. Our test checks that o2 runs _after_ o1.
    @effect()
    async def o2():
        nonlocal v2_result
        v2_result = v2()

    @effect()
    async def o1():
        v2.set(v1())

    await flush()
    assert v2_result == 1
    assert o2._exec_count == 2
    assert o1._exec_count == 1


# ======================================================================
# Setting Value to same value doesn't invalidate downstream
# ======================================================================
@pytest.mark.asyncio
async def test_reactive_value_same_no_invalidate():
    v = Value(1)

    @effect()
    def o():
        v()

    await flush()
    assert o._exec_count == 1

    v.set(1)
    await flush()
    assert o._exec_count == 1


# ======================================================================
# Intializing reactive.Value to MISSING, and unsetting
# ======================================================================
@pytest.mark.asyncio
async def test_reactive_value_unset():
    v = Value[int]()

    with isolate():
        assert v.is_set() is False
        with pytest.raises(SilentException):
            v()

    val: int = 0

    @effect()
    def o():
        nonlocal val
        val = v()

    await flush()
    assert o._exec_count == 1
    assert val == 0

    v.set(1)
    await flush()
    assert o._exec_count == 2
    assert val == 1
    with isolate():
        assert v.is_set() is True

    v.unset()
    await flush()
    assert o._exec_count == 3
    assert val == 1
    with isolate():
        assert v.is_set() is False
        with pytest.raises(SilentException):
            v()


# ======================================================================
# reactive.Value.is_set() invalidates dependents only when set state changes
# ======================================================================
@pytest.mark.asyncio
async def test_reactive_value_is_set():
    v = Value[int]()
    v_is_set: bool = False

    @effect()
    def o():
        nonlocal v_is_set
        v_is_set = v.is_set()

    await flush()
    assert o._exec_count == 1
    assert v_is_set is False

    v.set(1)
    await flush()
    assert o._exec_count == 2
    assert v_is_set is True

    v.set(2)
    await flush()
    assert o._exec_count == 2
    assert v_is_set is True

    v.unset()
    await flush()
    assert o._exec_count == 3
    assert v_is_set is False

    v.unset()
    await flush()
    assert o._exec_count == 3
    assert v_is_set is False

    v.set(1)
    await flush()
    assert o._exec_count == 4
    assert v_is_set is True


# ======================================================================
# Value._set(force=True) does not spuriously invalidate is_set() dependents
# ======================================================================
@pytest.mark.asyncio
async def test_reactive_value_force_set_preserves_is_set():
    v = Value[int]()
    v_is_set: bool = False
    value_count: int = 0

    @effect()
    def is_set_observer():
        nonlocal v_is_set
        v_is_set = v.is_set()

    @effect()
    def value_observer():
        nonlocal value_count
        if v.is_set():
            v()
            value_count += 1

    await flush()
    assert is_set_observer._exec_count == 1
    assert v_is_set is False
    assert value_count == 0

    # Initial set: both is_set and value dependents fire
    v._set(1)
    await flush()
    assert is_set_observer._exec_count == 2
    assert v_is_set is True
    assert value_count == 1

    # force=True with same value: value dependents fire, is_set does NOT
    v._set(1, force=True)
    await flush()
    assert is_set_observer._exec_count == 2  # unchanged
    assert v_is_set is True
    assert value_count == 2  # re-ran

    # force=True again: same behavior
    v._set(1, force=True)
    await flush()
    assert is_set_observer._exec_count == 2  # still unchanged
    assert value_count == 3  # re-ran again


# ======================================================================
# Recursive calls to calcs
# ======================================================================
@pytest.mark.asyncio
async def test_recursive_calc():
    v = Value(5)
    seen: list[tuple[int, int]] = []

    @calc()
    def r() -> int:
        if v() == 0:
            return 0
        v.set(v() - 1)
        return 1 + r()

    @effect()
    def o():
        # The second read is cached: the outermost run's result, not the base case.
        seen.append((r(), r()))

    await flush()
    assert o._exec_count == 2
    assert r._exec_count == 6
    assert seen == [(5, 5), (5, 5)]
    with isolate():
        assert v() == 0


@pytest.mark.asyncio
async def test_recursive_async_calc():
    v = Value(5)
    seen: list[tuple[int, int]] = []

    @calc()
    async def r() -> int:
        if v() == 0:
            return 0
        v.set(v() - 1)
        return 1 + await r()

    @effect()
    async def o():
        seen.append((await r(), await r()))

    await flush()
    assert o._exec_count == 2
    assert r._exec_count == 6
    assert seen == [(5, 5), (5, 5)]
    with isolate():
        assert v() == 0


# ======================================================================
# async
# ======================================================================


@pytest.mark.asyncio
async def test_async_sequential():
    x: Value[int] = Value(1)
    results: list[int] = []
    exec_order: list[str] = []

    async def react_chain(n: int):
        @calc()
        async def r():
            exec_order.append(f"r{n}-1")
            await asyncio.sleep(0)
            exec_order.append(f"r{n}-2")
            return x() + 10

        @effect()
        async def _():
            exec_order.append(f"o{n}-1")
            await asyncio.sleep(0)
            exec_order.append(f"o{n}-2")
            val = await r()
            exec_order.append(f"o{n}-3")
            results.append(val + n * 100)

    await asyncio.gather(react_chain(1), react_chain(2))
    await flush()
    x.set(5)
    await flush()

    assert results == [111, 211, 115, 215]

    # A flush starts each effect in priority order and doesn't wait for its async
    # part, so the two effects interleave at each `await`. The order is deterministic
    # because CPython runs ready callbacks FIFO.
    # fmt: off
    assert exec_order == [
        'o1-1', 'o1-2', 'r1-1', 'o2-1', 'r1-2', 'o1-3', 'o2-2', 'r2-1', 'r2-2', 'o2-3',
        'o1-1', 'o1-2', 'r1-1', 'o2-1', 'r1-2', 'o1-3', 'o2-2', 'r2-1', 'r2-2', 'o2-3',
    ]
    # fmt: on


# ======================================================================
# isolate()
# ======================================================================
@pytest.mark.asyncio
async def test_isolate_basic_without_context():
    # isolate() works with calc and Value; allows executing without a reactive context.
    v = Value(1)

    @calc()
    def r():
        return v() + 10

    def get_r():
        return r()

    with isolate():
        assert v() == 1
        assert (lambda: v())() == 1
        assert r() == 11
        assert (lambda: r())() == 11
        assert get_r() == 11


@pytest.mark.asyncio
async def test_isolate_prevents_dependency():
    v = Value(1)

    @calc()
    def r():
        return v() + 10

    v_dep = Value(1)  # Use this only for invalidating the effect
    o_val = None

    @effect()
    def o():
        nonlocal o_val
        v_dep()
        with isolate():
            o_val = r()

    await flush()
    assert o_val == 11

    # Changing v() shouldn't invalidate o
    v.set(2)
    await flush()
    assert o_val == 11
    assert o._exec_count == 1

    # v_dep() should invalidate the effect
    v_dep.set(2)
    await flush()
    assert o_val == 12
    assert o._exec_count == 2


@pytest.mark.asyncio
async def test_isolate_invalidates_its_context_on_exit():
    # Matches R's isolate()
    v = Value(1)
    invalidated: List[str] = []

    with isolate():
        v()
        reactive_core.get_current_context().on_invalidate(
            lambda: invalidated.append("read")
        )
        assert invalidated == []
    assert invalidated == ["read"]

    # Also for a `with isolate():` body that reads nothing, and for one that raises
    with isolate():
        reactive_core.get_current_context().on_invalidate(
            lambda: invalidated.append("no read")
        )
    assert invalidated == ["read", "no read"]

    with pytest.raises(ValueError):
        with isolate():
            reactive_core.get_current_context().on_invalidate(
                lambda: invalidated.append("error")
            )
            raise ValueError("boom")
    assert invalidated == ["read", "no read", "error"]


@pytest.mark.asyncio
async def test_isolate_leaves_nothing_registered_on_what_it_reads():
    v = Value(1)

    @calc()
    def r():
        return v() + 10

    for _ in range(3):
        with isolate():
            v()
            r()

    # The calc's own run depends on `v`; the isolated reads don't
    assert len(v._value_dependents._dependents) == 1
    assert len(r._dependents._dependents) == 0


@pytest.mark.asyncio
async def test_event_leaves_nothing_registered_on_what_it_reads():
    # @event runs its function in isolate(), so every @event effect depends on this
    trigger = Value(0)
    v = Value(1)

    @effect()
    @event(trigger)
    def _():
        v()

    for i in range(1, 4):
        trigger.set(i)
        await flush()

    assert len(v._value_dependents._dependents) == 0


# ======================================================================
# async isolate
# ======================================================================
@pytest.mark.asyncio
async def test_isolate_async_basic_value():
    async def f():
        return 123

    with isolate():
        assert await f() == 123


@pytest.mark.asyncio
async def test_isolate_async_basic_without_context():
    # async isolate works with calc and Value; allows executing without a reactive
    # context.
    v = Value(1)

    @calc()
    async def r():
        return v() + 10

    async def get_r():
        return await r()

    with isolate():
        assert await r() == 11
        assert await get_r() == 11


@pytest.mark.asyncio
async def test_isolate_async_prevents_dependency():
    v = Value(1)

    @calc()
    async def r():
        return v() + 10

    v_dep = Value(1)  # Use this only for invalidating the effect
    o_val = None

    @effect()
    async def o():
        nonlocal o_val
        v_dep()
        with isolate():
            o_val = await r()

    await flush()
    assert o_val == 11

    # Changing v() shouldn't invalidate o
    v.set(2)
    await flush()
    assert o_val == 11
    assert o._exec_count == 1

    # v_dep() should invalidate the effect
    v_dep.set(2)
    await flush()
    assert o_val == 12
    assert o._exec_count == 2


# ======================================================================
# Priority for effects
# ======================================================================
@pytest.mark.asyncio
async def test_effect_priority():
    v = Value(1)
    results: list[int] = []

    @effect(priority=1)
    def o1():
        v()
        results.append(1)

    @effect(priority=2)
    def o2():
        v()
        results.append(2)

    @effect(priority=1)
    def o3():
        v()
        results.append(3)

    await flush()
    assert results == [2, 1, 3]

    # Add another effect with priority 2. Only this one will run (until we
    # invalidate others by changing v).
    @effect(priority=2)
    def o4():
        v()
        results.append(4)

    results.clear()
    await flush()
    assert results == [4]

    # Change v and run again, to make sure results are stable
    results.clear()
    v.set(2)
    await flush()
    assert results == [2, 4, 1, 3]

    results.clear()
    v.set(3)
    await flush()
    assert results == [2, 4, 1, 3]


# Same as previous, but with async
@pytest.mark.asyncio
async def test_async_effect_priority():
    v = Value(1)
    results: list[int] = []

    @effect(priority=1)
    async def o1():
        v()
        results.append(1)

    @effect(priority=2)
    async def o2():
        v()
        results.append(2)

    @effect(priority=1)
    async def o3():
        v()
        results.append(3)

    await flush()
    assert results == [2, 1, 3]

    # Add another effect with priority 2. Only this one will run (until we
    # invalidate others by changing v).
    @effect(priority=2)
    async def o4():
        v()
        results.append(4)

    results.clear()
    await flush()
    assert results == [4]

    # Change v and run again, to make sure results are stable
    results.clear()
    v.set(2)
    await flush()
    assert results == [2, 4, 1, 3]

    results.clear()
    v.set(3)
    await flush()
    assert results == [2, 4, 1, 3]


# ======================================================================
# Destroying effects
# ======================================================================
@pytest.mark.asyncio
async def test_effect_destroy():
    v = Value(1)
    results: list[int] = []

    @effect()
    def o1():
        v()
        results.append(1)

    await flush()
    assert results == [1]

    v.set(2)
    o1.destroy()
    await flush()
    assert results == [1]

    # Same as above, but destroy before running first time
    v = Value(1)
    results: list[int] = []

    @effect()
    def o2():
        v()
        results.append(1)

    o2.destroy()
    await flush()
    assert results == []


# ======================================================================
# Error handling
# ======================================================================
@pytest.mark.asyncio
async def test_error_handling():
    vals: List[str] = []

    @effect()
    def _():
        vals.append("o1")

    @effect()
    def _():
        vals.append("o2-1")
        raise Exception("Error here!")
        vals.append("o2-2")

    @effect()
    def _():
        vals.append("o3")

    # Error in effect should get converted to warning.
    with pytest.warns(ReactiveWarning):
        await flush()
    # All effects should have executed.
    assert vals == ["o1", "o2-1", "o3"]

    vals: List[str] = []

    @calc()
    def r():
        vals.append("r")
        raise Exception("Error here!")

    @effect()
    def _():
        vals.append("o1-1")
        r()
        vals.append("o1-2")

    @effect()
    def _():
        vals.append("o2")

    # Error in effect should get converted to warning.
    with pytest.warns(ReactiveWarning):
        await flush()
    assert vals == ["o1-1", "r", "o2"]


@pytest.mark.asyncio
async def test_calc_error_rethrow():
    # Make sure calcs re-throw errors.
    vals: List[str] = []
    v = Value(1)

    @calc()
    def r():
        vals.append("r")
        raise Exception("Error here!")

    @effect()
    def _():
        v()
        vals.append("o1-1")
        r()
        vals.append("o1-2")

    @effect()
    def _():
        v()
        vals.append("o2-2")
        r()
        vals.append("o2-2")

    with pytest.warns(ReactiveWarning):
        await flush()
    assert vals == ["o1-1", "r", "o2-2"]

    v.set(2)
    with pytest.warns(ReactiveWarning):
        await flush()
    assert vals == ["o1-1", "r", "o2-2", "o1-1", "o2-2"]


# ======================================================================
# Invalidating dependents
# ======================================================================
# For https://github.com/posit-dev/py-shiny/issues/26
@pytest.mark.asyncio
async def test_dependent_invalidation():
    trigger = Value(0)
    v = Value(0)
    error_occurred = False

    @effect()
    def _():
        trigger()

        try:
            with isolate():
                r()
                val = v()
                v.set(val + 1)
        except Exception:
            nonlocal error_occurred
            error_occurred = True

    @effect()
    def _():
        r()

    @calc()
    def r():
        return v()

    await flush()
    trigger.set(1)
    await flush()

    with isolate():
        val = v()

    assert val == 2
    assert error_occurred is False


# ------------------------------------------------------------
# req() pauses execution in @effect() and @calc()
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_req():
    n_times = 0

    @effect()
    def _():
        req(False)
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 0

    @effect()
    def _():
        req(True)
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 1

    @calc()
    def r():
        req(False)
        return 1

    val = None

    @effect()
    def _():
        nonlocal val
        val = r()

    await flush()
    assert val is None

    @calc()
    def r2():
        req(True)
        return 1

    @effect()
    def _():
        nonlocal val
        val = r2()

    await flush()
    assert val == 1


@pytest.mark.asyncio
async def test_invalidate_later():
    mock_time = MockTime()
    with mock_time():

        @effect()
        def obs1():
            invalidate_later(1)

        # Initial run happens immediately
        await flush()
        assert obs1._exec_count == 1

        # If not enough time passes, no re-execution occurs
        await mock_time.advance_time(0.5)
        assert obs1._exec_count == 1

        # Re-execute after one second (total)
        await mock_time.advance_time(0.5)
        assert obs1._exec_count == 2

        # Make sure it happens repeatedly
        await mock_time.advance_time(10)
        assert obs1._exec_count == 12

        # After destruction, no more re-executions
        obs1.destroy()
        await mock_time.advance_time(10)
        assert obs1._exec_count == 12


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "args, kwargs, warns",
    [
        ((1,), {}, False),
        ((), {"delay_secs": 1}, False),
        ((), {"delay": 1}, True),
    ],
)
async def test_invalidate_later_delay_args(
    args: tuple[float, ...],
    kwargs: dict[str, Any],
    warns: bool,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(reactive_core, "_invalidate_later_delay_warned", False)
    mock_time = MockTime()
    with mock_time(), warnings.catch_warnings(record=True) as record:
        warnings.simplefilter("always")

        @effect()
        def obs1():
            invalidate_later(*args, **kwargs)

        await flush()
        await mock_time.advance_time(1)
        assert obs1._exec_count == 2
        obs1.destroy()

    deprecations = [w for w in record if w.category is ShinyDeprecationWarning]
    # Warns once per process, not on every re-execution.
    assert len(deprecations) == (1 if warns else 0)
    if warns:
        assert "delay_secs" in str(deprecations[0].message)


def test_invalidate_later_delay_bad_args():
    with pytest.raises(TypeError, match="both"):
        invalidate_later(1, delay=1)  # pyright: ignore[reportCallIssue]
    with pytest.raises(TypeError, match="missing required argument"):
        invalidate_later()  # pyright: ignore[reportCallIssue]


@pytest.mark.asyncio
async def test_invalidate_later_invalidation():
    mock_time = MockTime()
    with mock_time():
        rv = Value(0)

        @effect()
        def obs1():
            if rv() == 0:
                invalidate_later(1)

        await flush()
        assert obs1._exec_count == 1

        # Change rv, triggering invalidation of obs1. The expected behavior is that
        # the invalidation causes the invalidate_later call to be cancelled.
        rv.set(1)
        await flush()
        assert obs1._exec_count == 2

        # Advance time to long after the invalidate_later would have fired, and ensure
        # nothing happens.
        await mock_time.advance_time(10)
        assert obs1._exec_count == 2
        await flush()
        assert obs1._exec_count == 2


@pytest.mark.asyncio
async def test_mock_time():
    mock_time = MockTime()

    with mock_time():
        results: List[str] = []

        async def add_result_later(delay: float, msg: str):
            await asyncio.sleep(delay)
            results.append(msg)

        asyncio.create_task(add_result_later(10, "a"))
        asyncio.create_task(add_result_later(5, "b"))
        task_c = asyncio.create_task(add_result_later(15, "c"))

        await mock_time.advance_time(11)

        assert results == ["b", "a"]
        # Prevent asyncio from complaining about a pending task not being complete
        task_c.cancel()


def strand_a_requested_round() -> None:
    # An earlier test's loop stopped with a round still requested
    stopped_loop = asyncio.new_event_loop()
    stopped_loop.close()
    reactive_core._reactive_environment._loop = stopped_loop
    reactive_core._reactive_environment._round_requested = True


def strand_a_queued_effect() -> None:
    # An earlier test made an effect with no loop running (so no round was
    # requested) and never flushed it
    reactive_core._reactive_environment._effect_queue.put(0, reactive_core.Context())


@pytest.mark.asyncio
@pytest.mark.parametrize("strand", [strand_a_requested_round, strand_a_queued_effect])
async def test_mock_time_ignores_rounds_left_by_earlier_tests(
    strand: Callable[[], None],
):
    # No round will run for what an earlier test left, so `advance_time()` must not
    # wait for one
    env = reactive_core._reactive_environment
    strand()
    try:
        mock_time = MockTime()
        with mock_time():
            sleeper = asyncio.create_task(asyncio.sleep(1))
            # Let the sleeper start waiting (its own `advance_time(0)` included)
            while not mock_time._sleepers or mock_time._is_advancing:
                await yield_event_loop()
            advance = asyncio.create_task(mock_time.advance_time(2))
            # Count loop turns, not seconds: the loop's clock is the mocked one
            for _ in range(100):
                if advance.done():
                    break
                await yield_event_loop()
            finished = advance.done()
            advance.cancel()
            sleeper.cancel()
    finally:
        while not env._effect_queue.empty():
            env._effect_queue.get()

    assert finished
    assert advance.exception() is None


# ------------------------------------------------------------
# @reactive.event() works as expected
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_event_decorator():
    n_times = 0

    # By default, runs every time that event expression is _not_ None (ignore_none=True)
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0))
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 0

    # Unless ignore_none=False
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0), ignore_none=False)
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 1

    # Or if one of the args is not None
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0), lambda: True)
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 2

    # Is invalidated properly by reactive values
    v = Value(1)

    @effect()
    @event(v)
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 3

    v.set(1)
    await flush()
    assert n_times == 3

    v.set(2)
    await flush()
    assert n_times == 4

    # Doesn't run on init
    v = Value(1)

    @effect()
    @event(v, ignore_init=True)
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 4

    v.set(2)
    await flush()
    assert n_times == 5

    # Isolates properly
    v = Value(1)
    v2 = Value(1)

    @effect()
    @event(v)
    def _():
        nonlocal n_times
        n_times += v2()

    await flush()
    assert n_times == 6

    v2.set(2)
    await flush()
    assert n_times == 6

    # works with @calc()
    v2 = Value(1)

    @calc()
    @event(lambda: v2(), ignore_init=True)
    def r2b():
        return 1

    @effect()
    def _():
        nonlocal n_times
        n_times += r2b()

    await flush()
    assert n_times == 6

    v2.set(2)
    await flush()
    assert n_times == 7


# ------------------------------------------------------------
# @event() works as expected with async
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_event_async_decorator():
    n_times = 0

    # By default, runs every time that event expression is _not_ None (ignore_none=True)
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0))
    async def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 0

    # Unless ignore_none=False
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0), ignore_none=False)
    async def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 1

    # Or if one of the args is not None
    @effect()
    @event(lambda: None, lambda: ActionButtonValue(0), lambda: True)
    async def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 2

    # Is invalidated properly by reactive values
    v = Value(1)

    @effect()
    @event(v)
    async def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 3

    v.set(1)
    await flush()
    assert n_times == 3

    v.set(2)
    await flush()
    assert n_times == 4

    # Doesn't run on init
    v = Value(1)

    @effect()
    @event(v, ignore_init=True)
    async def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 4

    v.set(2)
    await flush()
    assert n_times == 5

    # Isolates properly
    v = Value(1)
    v2 = Value(1)

    @effect()
    @event(v)
    async def _():
        nonlocal n_times
        n_times += v2()

    await flush()
    assert n_times == 6

    v2.set(2)
    await flush()
    assert n_times == 6

    # works with @calc()
    v2 = Value(1)

    @calc()
    async def r_a():
        await asyncio.sleep(0)  # Make sure the async function yields control
        return 1

    @calc()
    @event(lambda: v2(), r_a, ignore_init=True)
    async def r2b():
        await asyncio.sleep(0)  # Make sure the async function yields control
        return 1

    @effect()
    async def _():
        nonlocal n_times
        await asyncio.sleep(0)
        n_times += await r2b()

    await flush()
    assert n_times == 6

    v2.set(2)
    await flush()
    assert n_times == 7


# ------------------------------------------------------------
# @event() handles silent exceptions in event function
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_event_silent_exception():
    n_times = 0
    x = Value[bool]()

    @effect()
    @event(x)
    def _():
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 0

    x.set(True)
    await flush()
    assert n_times == 1

    x.unset()
    await flush()
    assert n_times == 1

    x.set(True)
    await flush()
    assert n_times == 2


# ------------------------------------------------------------
# @event() handles silent exceptions in event function, async
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_event_silent_exception_async():
    n_times = 0
    x = Value[bool]()

    async def req_fn() -> int:
        await asyncio.sleep(0)
        x()
        return 1234

    @effect()
    @event(req_fn)
    async def _():
        await asyncio.sleep(0)
        nonlocal n_times
        n_times += 1

    await flush()
    assert n_times == 0

    x.set(True)
    await flush()
    assert n_times == 1

    x.unset()
    await flush()
    assert n_times == 1

    x.set(True)
    await flush()
    assert n_times == 2


# ------------------------------------------------------------
# @event() throws runtime errors if passed wrong type
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_event_type_check():
    with pytest.raises(TypeError):
        # Should complain about missing argument to @event().
        @event()
        async def _(): ...

    with pytest.raises(TypeError):
        # Should complain that @event() can't take the result of @Effect (which returns
        # None).
        @event(lambda: 1)  # pyright: ignore[reportArgumentType]
        @effect()
        async def _(): ...

    with pytest.raises(TypeError):
        # Should complain that @event must be applied before @Calc.
        @event(lambda: 1)
        @calc()
        async def _(): ...

    with pytest.raises(TypeError):
        # Should complain that @event must be applied before @render.text. At some point
        # in the future, this may be allowed.
        @event(lambda: 1)  # pyright: ignore[reportArgumentType]
        @render.text
        async def _(): ...

    with pytest.raises(TypeError):
        # Should complain that @event must be applied before @output.
        @event(lambda: 1)  # pyright: ignore[reportArgumentType]
        @render.text
        async def _(): ...

    # These are OK
    @event(lambda: 1)
    async def _(): ...

    @effect()
    @event(lambda: 1)
    async def _(): ...

    @calc()
    @event(lambda: 1)
    async def _(): ...

    @render.text
    @event(lambda: 1)
    async def _(): ...


# ------------------------------------------------------------
# @output() throws runtime errors if passed wrong type
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_output_type_check():
    conn = MockConnection()
    session = App(ui.TagList(), None)._create_session(conn)
    output = session.output

    with pytest.raises(TypeError):
        # Should complain about bare function
        @output  # pyright: ignore[reportArgumentType,reportUntypedFunctionDecorator]
        def _(): ...

    with pytest.raises(TypeError):
        # Should complain about @event
        @output  # pyright: ignore[reportArgumentType,reportUntypedFunctionDecorator]
        @event(lambda: 1)
        def _(): ...

    with pytest.raises(TypeError):
        # Should complain about @event, even with render.text. Although maybe in the
        # future this will be allowed.
        @output  # pyright: ignore[reportArgumentType,reportUntypedFunctionDecorator]
        @event(lambda: 1)  # pyright: ignore[reportArgumentType]
        @render.text
        def _(): ...

    with pytest.raises(TypeError):
        # Should complain about @Calc
        @output  # pyright: ignore[reportArgumentType,reportUntypedFunctionDecorator]
        @calc
        def _(): ...

    with pytest.raises(TypeError):
        # Should complain about @Effet
        @output  # pyright: ignore[reportArgumentType,reportUntypedFunctionDecorator]
        @effect
        def _(): ...

    @render.text
    def _(): ...

    @render.plot
    @event(lambda: 1)
    def _(): ...


# ------------------------------------------------------------
# @effect()'s .suspend()/.resume() works as expected
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_effect_pausing():
    a = Value(float(1))

    @calc()
    def funcA():
        return a()

    @effect()
    def obsB():
        funcA()

    # Important: suspend() only affects effect at invalidation time

    # Effects are invalidated at creation time, so it will run once regardless
    # of being suspended
    obsB.suspend()
    await flush()
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    # When resuming, if nothing changed, don't do anything
    obsB.resume()
    await flush()
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    # Make sure suspended effects do not flush, but do invalidate
    obsB_invalidated = False

    def _():
        nonlocal obsB_invalidated
        obsB_invalidated = True

    obsB.on_invalidate(_)
    obsB.suspend()
    a.set(2)
    await flush()
    assert obsB_invalidated
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    obsB.resume()
    a.set(2.5)
    obsB.suspend()
    await flush()
    assert funcA._exec_count == 2
    assert obsB._exec_count == 2

    a.set(3)
    await flush()
    assert funcA._exec_count == 2
    assert obsB._exec_count == 2

    # If on_invalidate() is added _after_ obsB is suspended and the a changes,
    # then it shouldn't get run (on_invalidate runs on invalidation, not on flush)
    a.set(4)
    obsB_invalidated2 = False

    def _():
        nonlocal obsB_invalidated2
        obsB_invalidated2 = True

    obsB.on_invalidate(_)
    obsB.resume()
    await flush()
    assert not obsB_invalidated2
    assert funcA._exec_count == 3
    assert obsB._exec_count == 3

    obsB.suspend()
    a.set(5)
    obsB.destroy()
    obsB.resume()
    await flush()
    assert funcA._exec_count == 3
    assert obsB._exec_count == 3


# ------------------------------------------------------------
# @effect()'s .suspend()/.resume() works as expected (with async)
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_effect_async_pausing():
    a = Value(float(1))

    @calc()
    async def funcA():
        return a()

    @effect()
    async def obsB():
        await funcA()

    # Important: suspend() only affects effect at invalidation time

    # Effects are invalidated at creation time, so it will run once regardless
    # of being suspended
    obsB.suspend()
    await flush()
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    # When resuming, if nothing changed, don't do anything
    obsB.resume()
    await flush()
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    # Make sure suspended effects do not flush, but do invalidate
    obsB_invalidated = False

    def _():
        nonlocal obsB_invalidated
        obsB_invalidated = True

    obsB.on_invalidate(_)
    obsB.suspend()
    a.set(2)
    await flush()
    assert obsB_invalidated
    assert funcA._exec_count == 1
    assert obsB._exec_count == 1

    obsB.resume()
    a.set(2.5)
    obsB.suspend()
    await flush()
    assert funcA._exec_count == 2
    assert obsB._exec_count == 2

    a.set(3)
    await flush()
    assert funcA._exec_count == 2
    assert obsB._exec_count == 2

    # If on_invalidate() is added _after_ obsB is suspended and a changes,
    # then it shouldn't get run (on_invalidate runs on invalidation, not on flush)
    a.set(4)
    obsB_invalidated2 = False

    def _():
        nonlocal obsB_invalidated2
        obsB_invalidated2 = True

    obsB.on_invalidate(_)
    obsB.resume()
    await flush()
    assert not obsB_invalidated2
    assert funcA._exec_count == 3
    assert obsB._exec_count == 3

    obsB.suspend()
    a.set(5)
    obsB.destroy()
    obsB.resume()
    await flush()
    assert funcA._exec_count == 3
    assert obsB._exec_count == 3


@pytest.mark.asyncio
async def test_observer_async_suspended_resumed_observers_run_at_most_once():
    a = Value(1)

    @effect()
    async def obs():
        print(a())

    # First flush should run obs once
    assert obs._exec_count == 0
    await flush()
    assert obs._exec_count == 1

    # Modify the dependency at each stage of suspend/resume/flush should still
    # only result in one run of obs()
    a.set(2)
    obs.suspend()
    a.set(3)
    obs.resume()
    a.set(4)
    await flush()
    assert obs._exec_count == 2


def test_calc_rejects_function_with_params():
    with pytest.raises(TypeError, match="no required parameters"):

        @calc  # pyright: ignore[reportArgumentType,reportCallIssue,reportUntypedFunctionDecorator]
        def bad_calc(x: int) -> int:
            return x


def test_calc_accepts_function_with_no_params():
    @calc
    def good_calc():
        return 1


def test_calc_warns_function_with_default_params():
    with pytest.warns(UserWarning, match="parameter.*with default values: x"):

        @calc
        def good_calc(x: int = 1) -> int:
            return x


def test_effect_rejects_function_with_params():
    with pytest.raises(TypeError, match="no required parameters"):

        @effect  # pyright: ignore[reportArgumentType]
        def bad_effect(x: int) -> None:
            pass


def test_effect_accepts_function_with_no_params():
    @effect
    def good_effect():
        pass


def test_effect_warns_function_with_default_params():
    with pytest.warns(UserWarning, match="parameter.*with default values: x"):

        @effect
        def good_effect(x: int = 1) -> None:
            pass


def test_calc_warning_stacklevel_points_to_caller():
    import warnings

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        @calc
        def my_calc(x: int = 1) -> int:
            return x

    assert len(w) == 1
    assert w[0].filename == __file__


def test_effect_warning_stacklevel_points_to_caller():
    import warnings

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        @effect
        def my_effect(x: int = 1) -> None:
            pass

    assert len(w) == 1
    assert w[0].filename == __file__


# -- reactive.event validation ------------------------------------------------


def test_event_rejects_function_with_params():
    trigger = Value(0)

    with pytest.raises(TypeError, match="no required parameters"):

        @event(trigger)  # pyright: ignore[reportArgumentType]
        def bad_event(x: int) -> None:
            pass


def test_event_accepts_function_with_no_params():
    trigger = Value(0)

    @event(trigger)
    def good_event():
        pass


def test_event_warns_function_with_default_params():
    trigger = Value(0)

    with pytest.warns(UserWarning, match="parameter.*with default values: x"):

        @event(trigger)
        def good_event(x: int = 1) -> None:
            pass


def test_event_warning_stacklevel_points_to_caller():
    import warnings

    trigger = Value(0)

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        @event(trigger)
        def my_event(x: int = 1) -> None:
            pass

    assert len(w) == 1
    assert w[0].filename == __file__


def test_event_calc_stacked_warns_only_once():
    import warnings

    trigger = Value(0)

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        @calc
        @event(trigger)
        def my_calc(x: int = 1) -> int:
            return x

    assert len(w) == 1
    assert "reactive.event" in str(w[0].message)


def test_event_effect_stacked_warns_only_once():
    import warnings

    trigger = Value(0)

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")

        @effect
        @event(trigger)
        def my_effect(x: int = 1) -> None:
            pass

    assert len(w) == 1
    assert "reactive.event" in str(w[0].message)

    assert len(w) == 1
    assert w[0].filename == __file__


# ------------------------------------------------------------
# req(cancel_output=True) is silent in an effect
# ------------------------------------------------------------
@pytest.mark.asyncio
async def test_effect_req_cancel_output_is_silent():
    @effect()
    def _():
        req(False, cancel_output=True)

    with warnings.catch_warnings():
        warnings.simplefilter("error", ReactiveWarning)
        await flush()
