"""Reactive core semantics tests."""

import math

import pytest

pytestmark = pytest.mark.harness


def test_signal_identity_and_equality_ignore_equal_writes():
    from quippy import Effect, Signal, flush_effects

    runs = []
    signal = Signal(1)
    effect = Effect(lambda: runs.append(signal.value))
    try:
        assert runs == [1]

        signal.set(1)
        flush_effects()
        assert runs == [1]

        same = object()
        signal.set(same)
        signal.set(same)
        flush_effects()
        assert runs == [1, same]
    finally:
        effect.dispose()
        flush_effects()


def test_signal_custom_equals_handles_nan_and_array_like_values():
    from quippy import Effect, Signal, flush_effects

    def nan_equals(a, b):
        both_nan = isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b)
        return both_nan or a == b

    nan_runs = []
    nan_signal = Signal(float("nan"), equals=nan_equals)
    nan_effect = Effect(lambda: nan_runs.append(nan_signal.value))
    try:
        nan_signal.set(float("nan"))
        flush_effects()
        assert len(nan_runs) == 1
    finally:
        nan_effect.dispose()
        flush_effects()

    class ArrayLike:
        def __init__(self, items):
            self.items = list(items)

        def __eq__(self, other):
            raise ValueError("ambiguous truth value")

        def equals(self, other):
            return isinstance(other, ArrayLike) and self.items == other.items

    array_runs = []
    array_signal = Signal(ArrayLike([1, 2]), equals=ArrayLike.equals)
    array_effect = Effect(lambda: array_runs.append(array_signal.value.items))
    try:
        array_signal.set(ArrayLike([1, 2]))
        flush_effects()
        assert len(array_runs) == 1

        array_signal.set(ArrayLike([3, 4]))
        flush_effects()
        assert array_runs[-1] == [3, 4]
        assert len(array_runs) == 2
    finally:
        array_effect.dispose()
        flush_effects()


def test_signal_set_only_queues_effects_and_never_runs_them():
    from quippy import Effect, Signal, flush_effects

    runs = []
    signal = Signal(0)
    effect = Effect(lambda: runs.append(signal.value))
    try:
        runs.clear()
        signal.set(1)
        assert runs == []
        flush_effects()
        assert runs == [1]
    finally:
        effect.dispose()
        flush_effects()


def test_computed_is_lazy_cached_and_recomputes_after_invalidation():
    from quippy import Computed, Signal

    computes = []
    signal = Signal(2)

    def derive():
        computes.append(signal.value)
        return signal.value * 10

    computed = Computed(derive)
    assert computes == []

    assert computed.value == 20
    assert computed.value == 20
    assert computes == [2]

    signal.set(2)
    assert computed.value == 20
    assert computes == [2]

    signal.set(3)
    assert computes == [2]
    assert computed.value == 30
    assert computed.value == 30
    assert computes == [2, 3]


def test_computed_propagates_invalidation_through_chains_to_subscribers():
    from quippy import Computed, Effect, Signal, flush_effects

    signal = Signal(1)
    first = Computed(lambda: signal.value + 1)
    second = Computed(lambda: first.value * 2)
    runs = []
    effect = Effect(lambda: runs.append(second.value))
    try:
        assert runs == [4]

        signal.set(2)
        assert runs == [4]
        flush_effects()
        assert runs == [4, 6]
    finally:
        effect.dispose()
        flush_effects()


def test_computed_over_invalidates_when_recomputed_value_is_equal():
    from quippy import Computed, Effect, Signal, flush_effects

    signal = Signal(2)
    computed = Computed(lambda: signal.value % 2)
    runs = []
    effect = Effect(lambda: runs.append(computed.value))
    try:
        signal.set(4)
        flush_effects()
        assert runs == [0, 0]
    finally:
        effect.dispose()
        flush_effects()


def test_computed_reentrant_read_raises_clear_runtime_error():
    from quippy import Computed

    computed = None

    def derive():
        assert computed is not None
        return computed.value

    computed = Computed(derive)
    with pytest.raises(RuntimeError, match="re-entrant read"):
        computed.value


def test_computed_throwing_compute_propagates_without_caching_and_stays_dirty():
    from quippy import Computed, Signal

    signal = Signal(5)
    attempts = 0

    def derive():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ValueError("boom")
        return signal.value * 2

    computed = Computed(derive)
    with pytest.raises(ValueError, match="boom"):
        computed.value
    assert attempts == 1

    assert computed.value == 10
    assert attempts == 2
    assert computed.value == 10
    assert attempts == 2


def test_effect_clears_and_retracks_dependencies_each_run():
    from quippy import Effect, Signal, flush_effects

    first = Signal(0)
    second = Signal(0)
    use_first = True
    runs = []

    def track():
        if use_first:
            runs.append(("first", first.value))
        else:
            runs.append(("second", second.value))

    effect = Effect(track)
    try:
        assert runs == [("first", 0)]

        use_first = False
        first.set(1)
        flush_effects()
        assert runs == [("first", 0), ("second", 0)]

        # The rerun above switched to second, so first is no longer subscribed.
        first.set(2)
        flush_effects()
        assert runs == [("first", 0), ("second", 0)]

        second.set(3)
        flush_effects()
        assert runs == [("first", 0), ("second", 0), ("second", 3)]
    finally:
        effect.dispose()
        flush_effects()


def test_effect_is_deduped_and_fifo_ordered_per_flush():
    from quippy import Effect, Signal, flush_effects

    shared = Signal(0)
    other = Signal(0)
    log = []

    def first_effect():
        log.append(("first", shared.value))

    def second_effect():
        log.append(("second", shared.value, other.value))

    effect_a = Effect(first_effect)
    effect_b = Effect(second_effect)
    try:
        log.clear()
        other.set(1)
        shared.set(1)
        other.set(2)
        flush_effects()
        assert log == [("second", 1, 2), ("first", 1)]

        log.clear()
        shared.set(2)
        flush_effects()
        assert log == [("second", 2, 2), ("first", 2)]
    finally:
        effect_a.dispose()
        effect_b.dispose()
        flush_effects()


def test_effect_dispose_is_idempotent_removes_from_queue_and_unsubscribes():
    from quippy import Effect, Signal, flush_effects, has_pending_effects

    signal = Signal(0)
    runs = []
    effect = Effect(lambda: runs.append(signal.value))
    runs.clear()

    signal.set(1)
    assert has_pending_effects()
    effect.dispose()
    effect.dispose()
    assert not has_pending_effects()
    flush_effects()
    assert runs == []

    signal.set(2)
    assert not has_pending_effects()
    flush_effects()
    assert runs == []


def test_untrack_suppresses_subscription_only_for_dynamic_extent():
    from quippy import Effect, Signal, flush_effects, untrack

    suppressed = Signal(0)
    tracked = Signal(0)
    runs = []

    def effect_fn():
        runs.append(untrack(lambda: suppressed.value))
        runs.append(tracked.value)

    effect = Effect(effect_fn)
    try:
        assert runs == [0, 0]
        suppressed.set(1)
        flush_effects()
        assert runs == [0, 0]

        tracked.set(1)
        flush_effects()
        assert runs == [0, 0, 1, 1]
    finally:
        effect.dispose()
        flush_effects()


def test_batch_nests_and_flushes_only_at_outermost_exit():
    from quippy import Effect, Signal, batch, flush_effects

    signal = Signal(0)
    runs = []
    effect = Effect(lambda: runs.append(signal.value))
    try:
        runs.clear()
        with batch():
            signal.set(1)
            with batch():
                signal.set(2)
            assert runs == []
        assert runs == [2]
    finally:
        effect.dispose()
        flush_effects()


def test_batch_flushes_in_finally_when_body_raises():
    from quippy import Effect, Signal, batch, flush_effects

    signal = Signal(0)
    runs = []
    effect = Effect(lambda: runs.append(signal.value))
    try:
        runs.clear()
        with pytest.raises(KeyError, match="body"):
            with batch():
                signal.set(1)
                raise KeyError("body")
        assert runs == [1]
    finally:
        effect.dispose()
        flush_effects()


def test_batch_chains_flush_exception_to_body_exception():
    from quippy import Effect, Signal, batch, flush_effects

    signal = Signal(0)
    should_fail = False

    def effect_fn():
        if should_fail:
            raise ValueError("flush failed")
        signal.value

    effect = Effect(effect_fn)
    try:
        should_fail = True
        with pytest.raises(ValueError, match="flush failed") as info:
            with batch():
                signal.set(1)
                raise KeyError("body failed")
        assert isinstance(info.value.__cause__, KeyError)
    finally:
        effect.dispose()
        flush_effects()


def test_reentrant_flush_from_inside_effect_raises():
    from quippy import Effect, Signal, flush_effects

    trigger = Signal(0)
    calls = []

    def effect_fn():
        if trigger.value:
            calls.append("before-flush")
            flush_effects()

    effect = Effect(effect_fn)
    try:
        trigger.set(1)
        with pytest.raises(RuntimeError, match="re-entrant"):
            flush_effects()
        assert calls == ["before-flush"]
    finally:
        effect.dispose()
        flush_effects()

    with pytest.raises(RuntimeError, match="re-entrant"):
        Effect(lambda: flush_effects())


def test_flush_run_cap_raises_cycle_error_instead_of_hanging():
    from quippy import Effect, Signal, flush_effects, has_pending_effects

    signal = Signal(0)
    runs = 0

    def cycle():
        nonlocal runs
        runs += 1
        signal.set(signal.value + 1)

    effect = Effect(cycle)
    try:
        with pytest.raises(RuntimeError, match="cycle"):
            flush_effects()
        assert runs == 1001
        assert not has_pending_effects()
    finally:
        effect.dispose()
        flush_effects()


def test_signal_set_asserts_ui_thread_owner():
    import threading

    from quippy import Signal

    signal = Signal(0)
    errors = []

    def worker():
        try:
            signal.set(1)
        except BaseException as error:
            errors.append(error)

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join()

    assert len(errors) == 1
    assert isinstance(errors[0], AssertionError)
    assert signal.value == 0


def test_signal_write_during_composition_build_raises_always_on():
    from quippy import App, Box, Composite, Signal, State
    from quippy.testing import TestHarness

    class BadCompose(Composite):
        def create_state(self):
            state = State()
            state.signal = Signal(0)
            return state

        def compose(self, state):
            state.signal.set(1)
            yield Box()

    with pytest.raises(RuntimeError, match="composition/build"):
        TestHarness(App(BadCompose()))


def test_computed_dispose_is_idempotent_unsubscribes_and_prevents_reads():
    from quippy import Computed, Effect, Signal, flush_effects

    signal = Signal(1)
    computes = []

    def derive():
        computes.append(signal.value)
        return signal.value * 2

    computed = Computed(derive)
    runs = []
    effect = Effect(lambda: runs.append(computed.value))
    try:
        assert runs == [2]
        assert computes == [1]

        computed.dispose()
        computed.dispose()
        runs.clear()

        signal.set(2)
        flush_effects()
        assert runs == []
        assert computes == [1]

        with pytest.raises(RuntimeError, match="disposed"):
            computed.value
    finally:
        effect.dispose()
        flush_effects()


def test_signal_owner_thread_is_main_thread_not_import_thread():
    import subprocess
    import sys

    script = """
import threading

loaded = {}

def load():
    import quippy
    loaded["quippy"] = quippy

thread = threading.Thread(target=load)
thread.start()
thread.join()

quippy = loaded["quippy"]
signal = quippy.Signal(0)
signal.set(1)
assert signal.value == 1
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_state_disposes_owned_effect_through_test_harness_shutdown():
    from quippy import App, Box, Composite, Signal, State, flush_effects
    from quippy.testing import TestHarness

    runs = []
    signals = []

    class Root(Composite):
        def create_state(self):
            state = State()
            state.signal = Signal(0)
            signals.append(state.signal)
            state.effect(lambda: runs.append(state.signal.value))
            return state

        def compose(self, state):
            yield Box()

    harness = TestHarness(App(Root()))
    try:
        harness.turn()
        assert runs == [0]
        harness.close()

        signals[0].set(1)
        flush_effects()
        assert runs == [0]
    finally:
        harness.close()
