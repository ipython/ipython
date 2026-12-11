import pytest
from unittest.mock import Mock

from IPython.core import events
import IPython.testing.tools as tt


@events._define_event
def ping_received():
    pass


@events._define_event
def event_with_argument(argument):
    pass


@pytest.fixture
def em():
    return events.EventManager(
        get_ipython(),
        {
            "ping_received": ping_received,
            "event_with_argument": event_with_argument,
        },
    )


def test_register_unregister(em):
    cb = Mock()

    em.register("ping_received", cb)
    em.trigger("ping_received")
    assert cb.call_count == 1

    em.unregister("ping_received", cb)
    em.trigger("ping_received")
    assert cb.call_count == 1


def test_bare_function_missed_unregister(em):
    def cb1():
        ...

    def cb2():
        ...

    em.register("ping_received", cb1)
    with pytest.raises(ValueError):
        em.unregister("ping_received", cb2)
    em.unregister("ping_received", cb1)


def test_cb_error(em):
    cb = Mock(side_effect=ValueError)
    em.register("ping_received", cb)
    with tt.AssertPrints("Error in callback"):
        em.trigger("ping_received")


def test_cb_keyboard_interrupt(em):
    cb = Mock(side_effect=KeyboardInterrupt)
    em.register("ping_received", cb)
    with tt.AssertPrints("Error in callback"):
        em.trigger("ping_received")


def test_unregister_during_callback(em):
    invoked = [False] * 3

    def func1(*_):
        invoked[0] = True
        em.unregister("ping_received", func1)
        em.register("ping_received", func3)

    def func2(*_):
        invoked[1] = True
        em.unregister("ping_received", func2)

    def func3(*_):
        invoked[2] = True

    em.register("ping_received", func1)
    em.register("ping_received", func2)

    em.trigger("ping_received")
    assert [True, True, False] == invoked
    assert [func3] == em.callbacks["ping_received"]


@pytest.mark.parametrize("event", ["pre_execute", "pre_run_cell"])
@pytest.mark.parametrize("store_history", [False, True])
def test_pre_event_keyboard_interrupt_aborts_cell(event, store_history):
    ip = get_ipython()
    ip.user_ns["_kb_test_ran"] = False
    later_pre_cb = Mock()
    post_results = []

    def interrupt_cb(*_args):
        raise KeyboardInterrupt("interrupted")

    def post_cb(res):
        post_results.append(res)

    ip.events.register(event, interrupt_cb)
    ip.events.register("pre_run_cell", later_pre_cb)
    ip.events.register("post_run_cell", post_cb)
    try:
        result = ip.run_cell("_kb_test_ran = True", store_history=store_history)
    finally:
        ip.events.unregister(event, interrupt_cb)
        ip.events.unregister("pre_run_cell", later_pre_cb)
        ip.events.unregister("post_run_cell", post_cb)

    assert ip.user_ns["_kb_test_ran"] is False
    assert result.success is False
    assert isinstance(result.error_before_exec, KeyboardInterrupt)
    assert result.error_in_exec is None
    assert ip.last_execution_succeeded is False
    assert ip.last_execution_result is result
    assert later_pre_cb.call_count == 0
    assert post_results == [result]
    if store_history:
        assert len(ip.history_manager.input_hist_parsed) == ip.execution_count


@pytest.mark.parametrize("event", ["pre_execute", "pre_run_cell"])
def test_pre_event_exception_still_runs_cell(event):
    ip = get_ipython()
    ip.user_ns["_err_test_ran"] = False

    def failing_cb(*_args):
        raise ValueError("boom")

    ip.events.register(event, failing_cb)
    try:
        with tt.AssertPrints("Error in callback"):
            result = ip.run_cell("_err_test_ran = True")
    finally:
        ip.events.unregister(event, failing_cb)

    assert ip.user_ns["_err_test_ran"] is True
    assert result.success is True


@pytest.mark.parametrize("event", ["post_execute", "post_run_cell"])
def test_post_event_keyboard_interrupt_is_caught(event):
    ip = get_ipython()
    ip.user_ns["_post_kb_ran"] = False

    def interrupt_cb(*_args):
        raise KeyboardInterrupt("post interrupt")

    ip.events.register(event, interrupt_cb)
    try:
        with tt.AssertPrints("Error in callback"):
            result = ip.run_cell("_post_kb_ran = True")
    finally:
        ip.events.unregister(event, interrupt_cb)

    assert ip.user_ns["_post_kb_ran"] is True
    assert result.success is True
