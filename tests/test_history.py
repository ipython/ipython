# coding: utf-8
"""Tests for the IPython tab-completion machinery."""
# -----------------------------------------------------------------------------
# Module imports
# -----------------------------------------------------------------------------

# stdlib
import io
import gc
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from datetime import datetime
from pathlib import Path

from tempfile import TemporaryDirectory

# our own packages
from traitlets.config.loader import Config

from IPython.core.history import (
    HistoryAccessor,
    HistoryManager,
    HistorySavingThread,
    extract_hist_ranges,
)

import pytest


def test_proper_default_encoding():
    assert sys.getdefaultencoding() == "utf-8"


def hmmax_instance_maker(N: int):
    if os.name == "nt":

        @pytest.fixture()
        def inner():
            pass

    else:

        @pytest.fixture()
        def inner():
            assert HistoryManager._max_inst == 1
            HistoryManager._max_inst = N
            lh = len(HistoryManager._instances)
            try:
                yield
                gc.collect()
                assert len(HistoryManager._instances) == lh
            finally:
                HistoryManager._max_inst = 1

    return inner


hmmax2 = hmmax_instance_maker(2)
hmmax3 = hmmax_instance_maker(3)


def test_history(hmmax2):
    ip = get_ipython()
    with TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        hist_manager_ori = ip.history_manager
        hist_file = tmp_path / "history_test_history1.sqlite"
        try:
            ip.history_manager = HistoryManager(shell=ip, hist_file=hist_file)
            hist = ["a=1", "def f():\n    test = 1\n    return test", "b='€Æ¾÷ß'"]
            for i, h in enumerate(hist, start=1):
                ip.history_manager.store_inputs(i, h)

            ip.history_manager.db_log_output = True
            # Doesn't match the input, but we'll just check it's stored.
            ip.history_manager.output_hist_reprs[3] = "spam"
            ip.history_manager.store_output(3)

            assert ip.history_manager.input_hist_raw == [""] + hist

            # Detailed tests for _get_range_session
            grs = ip.history_manager._get_range_session
            assert list(grs(start=2, stop=-1)) == list(zip([0], [2], hist[1:-1]))
            assert list(grs(start=-2)) == list(zip([0, 0], [2, 3], hist[-2:]))
            assert list(grs(output=True)) == list(
                zip([0, 0, 0], [1, 2, 3], zip(hist, [None, None, "spam"]))
            )

            # Check whether specifying a range beyond the end of the current
            # session results in an error (gh-804)
            ip.run_line_magic("hist", "2-500")

            # Check that we can write non-ascii characters to a file
            ip.run_line_magic("hist", "-f %s" % (tmp_path / "test1"))
            ip.run_line_magic("hist", "-pf %s" % (tmp_path / "test2"))
            ip.run_line_magic("hist", "-nf %s" % (tmp_path / "test3"))
            ip.run_line_magic("save", "%s 1-10" % (tmp_path / "test4"))

            # New session
            ip.history_manager.reset()
            newcmds = ["z=5", "class X(object):\n    pass", "k='p'", "z=5"]
            for i, cmd in enumerate(newcmds, start=1):
                ip.history_manager.store_inputs(i, cmd)
            gothist = ip.history_manager.get_range(start=1, stop=4)
            assert list(gothist) == list(zip([0, 0, 0], [1, 2, 3], newcmds))
            # Previous session:
            gothist = ip.history_manager.get_range(-1, 1, 4)
            assert list(gothist) == list(zip([1, 1, 1], [1, 2, 3], hist))

            newhist = [(2, i, c) for (i, c) in enumerate(newcmds, 1)]

            # Check get_hist_tail
            gothist = ip.history_manager.get_tail(5, output=True, include_latest=True)
            expected = [(1, 3, (hist[-1], "spam"))] + [
                (s, n, (c, None)) for (s, n, c) in newhist
            ]
            assert list(gothist) == expected

            gothist = ip.history_manager.get_tail(2)
            expected = newhist[-3:-1]
            assert list(gothist) == expected

            # Check get_hist_search

            gothist = ip.history_manager.search("*test*")
            assert list(gothist) == [(1, 2, hist[1])]

            gothist = ip.history_manager.search("*=*")
            assert list(gothist) == [
                (1, 1, hist[0]),
                (1, 2, hist[1]),
                (1, 3, hist[2]),
                newhist[0],
                newhist[2],
                newhist[3],
            ]

            gothist = ip.history_manager.search("*=*", n=4)
            assert list(gothist) == [
                (1, 3, hist[2]),
                newhist[0],
                newhist[2],
                newhist[3],
            ]

            gothist = ip.history_manager.search("*=*", unique=True)
            assert list(gothist) == [
                (1, 1, hist[0]),
                (1, 2, hist[1]),
                (1, 3, hist[2]),
                newhist[2],
                newhist[3],
            ]

            gothist = ip.history_manager.search("*=*", unique=True, n=3)
            assert list(gothist) == [(1, 3, hist[2]), newhist[2], newhist[3]]

            gothist = ip.history_manager.search("b*", output=True)
            assert list(gothist) == [(1, 3, (hist[2], "spam"))]

            # Cross testing: check that magic %save can get previous session.
            testfilename = (tmp_path / "test.py").resolve()
            ip.run_line_magic("save", str(testfilename) + " ~1/1-3")
            with io.open(testfilename, encoding="utf-8") as testfile:
                assert testfile.read() == "# coding: utf-8\n" + "\n".join(hist) + "\n"

            # Duplicate line numbers - check that it doesn't crash, and
            # gets a new session
            ip.history_manager.store_inputs(1, "rogue")
            ip.history_manager.writeout_cache()
            assert ip.history_manager.session_number == 3

            # Check that session and line values are not just max values
            sessid, lineno, entry = newhist[-1]
            assert lineno > 1
            ip.history_manager.reset()
            lineno = 1
            ip.history_manager.store_inputs(lineno, entry)
            gothist = ip.history_manager.search("*=*", unique=True)
            hist = list(gothist)[-1]
            assert sessid < hist[0]
            assert hist[1:] == (lineno, entry)
        finally:
            # Ensure saving thread is shut down before we try to clean up the
            # files, and close the database deterministically rather than
            # relying on garbage collection.
            ip.history_manager.end_session()
            ip.history_manager.close()
            # swap back
            ip.history_manager = hist_manager_ori


def test_extract_hist_ranges():
    instr = "1 2/3 ~4/5-6 ~4/7-~4/9 ~9/2-~7/5 ~10/"
    expected = [
        (0, 1, 2),  # 0 == current session
        (2, 3, 4),
        (-4, 5, 7),
        (-4, 7, 10),
        (-9, 2, None),  # None == to end
        (-8, 1, None),
        (-7, 1, 6),
        (-10, 1, None),
    ]
    actual = list(extract_hist_ranges(instr))
    assert actual == expected


def test_extract_hist_ranges_empty_str():
    instr = ""
    expected = [(0, 1, None)]  # 0 == current session, None == to end
    actual = list(extract_hist_ranges(instr))
    assert actual == expected


@pytest.mark.parametrize(
    "instr,expected,description",
    [
        ("21-23", [(0, 21, 24)], "Just line numbers"),
        ("25-", [(0, 25, None)], "Line start, no end"),
        ("~4/", [(-4, 1, None)], "with trailing slash"),
        # ("~4", [(-4, 1, None)], "without trailing slash"),
        ("~4/1-5", [(-4, 1, 6)], "with line ranges and trailing slash"),
        (
            "~4/1- ~5/ ~6/1-3",
            [(-4, 1, None), (-5, 1, None), (-6, 1, 4)],
            "multiple sessions with mixed syntax",
        ),
        ("~10/ ~20/", [(-10, 1, None), (-20, 1, None)], "larger session numbers"),
        # ("~1", [(-1, 1, None)], "single digit session without slash"),
        ("~1/", [(-1, 1, None)], "single digit session with slash"),
        # ("~2", [(-2, 1, None)], "backward compatibility without slash"),
        ("~2/", [(-2, 1, None)], "backward compatibility with slash"),
        ("4-", [(0, 4, None)], "from line 4 onward in current session"),
        ("~4/4-", [(-4, 4, None)], "from line 4 onward in session 4"),
        ("2/4-", [(2, 4, None)], "from line 4 onward in session 2"),
        ("~5/10-", [(-5, 10, None)], "from line 10 onward in session 5"),
    ],
)
def test_misc_extract_hist_ranges(instr, expected, description):
    actual = list(extract_hist_ranges(instr))
    assert (
        actual == expected
    ), f"Failed for '{instr}' ({description}): expected {expected}, got {actual}"


def test_magic_rerun():
    """Simple test for %rerun (no args -> rerun last line)"""
    ip = get_ipython()
    ip.run_cell("a = 10", store_history=True)
    ip.run_cell("a += 1", store_history=True)
    assert ip.user_ns["a"] == 11
    ip.run_cell("%rerun", store_history=True)
    assert ip.user_ns["a"] == 12


def test_timestamp_type():
    ip = get_ipython()
    info = ip.history_manager.get_session_info()
    assert isinstance(info[1], datetime)


def test_hist_file_config(hmmax3):
    cfg = Config()
    tfile = tempfile.NamedTemporaryFile(delete=False)
    tfile.close()
    cfg.HistoryManager.hist_file = Path(tfile.name)
    try:
        with HistoryManager(shell=get_ipython(), config=cfg) as hm:
            assert hm.hist_file == cfg.HistoryManager.hist_file
    finally:
        gc.collect()
        try:
            Path(tfile.name).unlink()
        except OSError:
            pass


def test_histmanager_memory_fallback_reopens_db(hmmax3, tmp_path, caplog):
    hist_file = tmp_path / "history.sqlite"
    ip = get_ipython()
    lock = None
    try:
        # Create the on-disk database, then release it so we can lock it below.
        with HistoryManager(shell=ip, hist_file=hist_file) as hm1:
            hm1.end_session()

        lock = sqlite3.connect(hist_file)
        lock.execute("BEGIN IMMEDIATE")

        # Fail on the held lock right away instead of waiting out the 5s default timeout
        connection_options = {"check_same_thread": False, "timeout": 0}
        with HistoryManager(
            shell=ip, hist_file=hist_file, connection_options=connection_options
        ) as hm2:
            assert hm2.hist_file == ":memory:"
            assert hm2.db.execute("PRAGMA database_list").fetchall() == [
                (0, "main", "")
            ]

            hm2.store_inputs(1, "a = 1")
            hm2.writeout_cache()
            assert list(hm2.get_tail(1, include_latest=True)) == [
                (hm2.session_number, 1, "a = 1")
            ]
    finally:
        if lock is not None:
            lock.rollback()
            lock.close()
        caplog.clear()
        gc.collect()


def test_histmanager_thread_start_failure_uses_memory(
    hmmax2, tmp_path, monkeypatch, caplog
):
    def fail_start(self):
        raise RuntimeError("thread unavailable")

    monkeypatch.setattr("IPython.core.history.HistorySavingThread.start", fail_start)

    with HistoryManager(
        shell=get_ipython(), hist_file=tmp_path / "history.sqlite"
    ) as hm:
        assert hm.hist_file == ":memory:"
        assert hm.db.execute("PRAGMA database_list").fetchall() == [(0, "main", "")]
        assert hm.save_thread is None

        hm.store_inputs(1, "a = 1")
        hm.writeout_cache()
        assert list(hm.get_tail(1, include_latest=True)) == [
            (hm.session_number, 1, "a = 1")
        ]
    caplog.clear()
    gc.collect()


def _wait_for_thread_db(thread, timeout=5.0):
    """Wait until the saving thread has opened its private connection."""
    deadline = time.monotonic() + timeout
    while thread.db is None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert thread.db is not None, "saving thread never opened its connection"
    return thread.db


def test_saving_thread_closes_db_on_normal_stop(hmmax2, tmp_path):
    """A stopped saving thread must close its own sqlite connection.

    The thread keeps a separate connection from the HistoryManager; if it is
    left open the ``sqlite3.Connection`` gets garbage collected unclosed, which
    raises a spurious ``ResourceWarning`` in whatever code is running at the
    time (a source of cross-test flakiness).
    """
    hm = HistoryManager(shell=get_ipython(), hist_file=tmp_path / "history.sqlite")
    try:
        thread = hm.save_thread
        assert thread is not None
        conn = _wait_for_thread_db(thread)

        hm.end_session()
        thread.stop()
        assert not thread.is_alive()
        assert thread.db is None
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    finally:
        hm.close()
        hm = None
        gc.collect()


def test_saving_thread_closes_db_on_error(hmmax2, tmp_path):
    """The saving thread must close its connection even when it errors out.

    ``run()`` used to close the connection only on the clean-stop path, so an
    unexpected error (more likely on Windows, where a cross-thread sqlite or
    file-locking failure can surface) left the connection open to be collected
    later and emit a ``ResourceWarning``.
    """
    hm = HistoryManager(shell=get_ipython(), hist_file=tmp_path / "history.sqlite")
    try:
        thread = hm.save_thread
        assert thread is not None
        conn = _wait_for_thread_db(thread)

        # Force the writeout to raise, driving run() into its except branch.
        def boom(*args, **kwargs):
            raise RuntimeError("boom")

        hm.writeout_cache = boom
        thread.save_flag.set()
        thread.join(timeout=5)
        assert not thread.is_alive()

        # The connection must have been closed by run()'s finally block.
        assert thread.db is None
        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
    finally:
        hm.close()
        hm = None
        gc.collect()


def test_history_manager_context_manager(hmmax2, tmp_path):
    """Using a HistoryManager as a context manager stops the saving thread and
    closes both connections on exit."""
    with HistoryManager(
        shell=get_ipython(), hist_file=tmp_path / "history.sqlite"
    ) as hm:
        thread = hm.save_thread
        assert thread is not None
        thread_conn = _wait_for_thread_db(thread)
        hm.store_inputs(1, "a = 1")

    # On exit the thread is stopped and both connections are closed.
    assert hm.save_thread is None
    assert not thread.is_alive()
    with pytest.raises(sqlite3.ProgrammingError):
        thread_conn.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError):
        hm.db.execute("SELECT 1")
    hm = None
    gc.collect()


def test_history_accessor_context_manager(hmmax2, tmp_path):
    """HistoryAccessor closes its connection when used as a context manager."""
    hist_file = tmp_path / "history.sqlite"
    # Create the database file first.
    with HistoryManager(shell=get_ipython(), hist_file=hist_file):
        pass

    with HistoryAccessor(hist_file=hist_file) as ha:
        assert ha.db.execute("SELECT 1").fetchone() == (1,)
        db = ha.db

    with pytest.raises(sqlite3.ProgrammingError):
        db.execute("SELECT 1")
    ha = None
    gc.collect()


def test_histmanager_disabled(hmmax2):
    """Ensure that disabling the history manager doesn't create a database."""
    cfg = Config()
    cfg.HistoryAccessor.enabled = False

    ip = get_ipython()
    with TemporaryDirectory() as tmpdir:
        hist_manager_ori = ip.history_manager
        hist_file = Path(tmpdir) / "history.sqlite"
        cfg.HistoryManager.hist_file = hist_file
        with HistoryManager(shell=ip, config=cfg) as hm:
            ip.history_manager = hm
            try:
                hist = ["a=1", "def f():\n    test = 1\n    return test", "b='€Æ¾÷ß'"]
                for i, h in enumerate(hist, start=1):
                    ip.history_manager.store_inputs(i, h)
                assert ip.history_manager.input_hist_raw == [""] + hist
                ip.history_manager.reset()
                ip.history_manager.end_session()
            finally:
                ip.history_manager = hist_manager_ori

    # hist_file should not be created
    assert hist_file.exists() is False


def test_get_tail_session_awareness(hmmax3):
    """Test .get_tail() is:
        - session specific in HistoryManager
        - session agnostic in HistoryAccessor
    same for .get_last_session_id()
    """
    with TemporaryDirectory() as tmpdir:
        ip = get_ipython()
        tmp_path = Path(tmpdir)
        hist_file = tmp_path / "history.sqlite"
        get_source = lambda x: x[2]
        with ExitStack() as stack:
            # hm1 creates a new session and adds history entries,
            # ha catches up
            hm1 = stack.enter_context(HistoryManager(shell=ip, hist_file=hist_file))
            hm1_last_sid = hm1.get_last_session_id
            ha = stack.enter_context(HistoryAccessor(hist_file=hist_file))
            ha_last_sid = ha.get_last_session_id

            hist1 = ["a=1", "b=1", "c=1"]
            for i, h in enumerate(hist1 + [""], start=1):
                hm1.store_inputs(i, h)
            assert list(map(get_source, hm1.get_tail())) == hist1
            assert list(map(get_source, ha.get_tail())) == hist1
            sid1 = hm1_last_sid()
            assert sid1 is not None
            assert ha_last_sid() == sid1

            # hm2 creates a new session and adds entries,
            # ha catches up
            hm2 = stack.enter_context(HistoryManager(shell=ip, hist_file=hist_file))
            hm2_last_sid = hm2.get_last_session_id

            hist2 = ["a=2", "b=2", "c=2"]
            for i, h in enumerate(hist2 + [""], start=1):
                hm2.store_inputs(i, h)
            tail = hm2.get_tail(n=3)
            assert list(map(get_source, tail)) == hist2
            tail = ha.get_tail(n=3)
            assert list(map(get_source, tail)) == hist2
            sid2 = hm2_last_sid()
            assert sid2 is not None
            assert ha_last_sid() == sid2
            assert sid2 != sid1

            # but hm1 still maintains its point of reference
            # and adding more entries to it doesn't change others
            # immediate perspective
            assert hm1_last_sid() == sid1
            tail = hm1.get_tail(n=3)
            assert list(map(get_source, tail)) == hist1

            hist3 = ["a=3", "b=3", "c=3"]
            for i, h in enumerate(hist3 + [""], start=5):
                hm1.store_inputs(i, h)
            tail = hm1.get_tail(n=7)
            assert list(map(get_source, tail)) == hist1 + [""] + hist3
            tail = hm2.get_tail(n=3)
            assert list(map(get_source, tail)) == hist2
            tail = ha.get_tail(n=3)
            assert list(map(get_source, tail)) == hist2
            assert hm1_last_sid() == sid1
            assert hm2_last_sid() == sid2
            assert ha_last_sid() == sid2


def test_get_tail_without_count_keeps_history_file(hmmax3, tmp_path):
    """A kernel ``history_request`` without ``n`` calls ``get_tail(None,
    include_latest=True)``; it gets the default tail instead of a ``LIMIT NULL``
    error that moves the history file aside as corrupt."""
    ip = get_ipython()
    hist_file = tmp_path / "history.sqlite"
    get_source = lambda x: x[2]
    hist = [f"x={i}" for i in range(12)]
    with ExitStack() as stack:
        hm = stack.enter_context(HistoryManager(shell=ip, hist_file=hist_file))
        for i, h in enumerate(hist, start=1):
            hm.store_inputs(i, h)
        ha = stack.enter_context(HistoryAccessor(hist_file=hist_file))

        hm_tail = list(map(get_source, hm.get_tail(None, include_latest=True)))
        ha_tail = list(map(get_source, ha.get_tail(None, include_latest=True)))

        assert hm_tail == hist[-10:]
        assert ha_tail == hist[-10:]
        assert hm.hist_file == hist_file
        assert ha.hist_file == hist_file
        assert sorted(p.name for p in tmp_path.iterdir()) == ["history.sqlite"]


def test_calling_run_cell(hmmax2):
    ip = get_ipython()
    with TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        hist_manager_ori = ip.history_manager
        hist_file = tmp_path / "history_test_history1.sqlite"
        with HistoryManager(shell=ip, hist_file=hist_file) as hm:
            ip.history_manager = hm
            try:
                session_number = ip.history_manager.session_number
                ip.run_cell(raw_cell="get_ipython().run_cell(raw_cell='1', store_history=True)", store_history=True)
                while ip.history_manager.db_input_cache:
                    time.sleep(0)
                new_session_number = ip.history_manager.session_number
            finally:
                # End the session; the with-block closes the connection and stops
                # the saving thread deterministically on exit.
                hm.end_session()
                ip.history_manager = hist_manager_ori
    assert session_number == new_session_number, ValueError(f"{session_number} != {new_session_number}")


@pytest.fixture
def hist_magic_shell(hmmax2, tmp_path):
    """Shell with a fresh HistoryManager, for testing history-related magics."""
    ip = get_ipython()
    hist_manager_ori = ip.history_manager
    with HistoryManager(
        shell=ip, hist_file=tmp_path / "history_magics.sqlite"
    ) as hm:
        ip.history_manager = hm
        try:
            yield ip
        finally:
            hm.end_session()
            ip.history_manager = hist_manager_ori


def test_history_magic_output_and_prompts(hist_magic_shell, capsys):
    ip = hist_magic_shell
    hm = ip.history_manager
    hm.db_log_output = True
    hm.store_inputs(1, "1+1")
    hm.output_hist_reprs[1] = "2"
    hm.store_output(1)
    hm.store_inputs(2, "for i in range(2):\n\tpass")
    capsys.readouterr()

    # -o shows outputs alongside inputs
    ip.run_line_magic("history", "-o")
    out = capsys.readouterr().out
    assert "1+1" in out
    assert "\n2\n" in out

    # -p prints classic python prompts, with continuation prompts for
    # multiline input; tabs are expanded to 4 spaces
    ip.run_line_magic("history", "-p")
    out = capsys.readouterr().out
    assert ">>> 1+1" in out
    assert ">>> for i in range(2):" in out
    assert "...     pass" in out

    # -n prints line numbers
    ip.run_line_magic("history", "-n 1")
    out = capsys.readouterr().out
    assert out.splitlines()[0].strip() == "1: 1+1"


def test_history_magic_grep(hist_magic_shell, capsys):
    ip = hist_magic_shell
    hm = ip.history_manager
    hm.store_inputs(1, "grepable_alpha = 1")
    hm.store_inputs(2, "other_line = 2")
    hm.writeout_cache()
    hm.reset(new_session=True)
    hm.store_inputs(1, "grepable_alpha = 1")
    hm.writeout_cache()
    capsys.readouterr()

    # -g searches all sessions and prints session/line numbers
    ip.run_line_magic("history", "-g grepable")
    out = capsys.readouterr().out
    assert "1/1:" in out
    assert out.count("grepable_alpha") == 2
    assert "other_line" not in out

    # bare -g shows the full history
    ip.run_line_magic("history", "-g")
    out = capsys.readouterr().out
    assert "grepable_alpha" in out
    assert "other_line" in out

    # -u shows only unique matches
    ip.run_line_magic("history", "-u -g grepable")
    out = capsys.readouterr().out
    assert out.count("grepable_alpha") == 1


def test_history_magic_limit(hist_magic_shell, capsys):
    ip = hist_magic_shell
    hm = ip.history_manager
    hm.store_inputs(1, "limited_a = 1")
    hm.store_inputs(2, "limited_b = 2")
    hm.store_inputs(3, "limited_c = 3")
    capsys.readouterr()

    # -l n : last n lines, not including the latest
    ip.run_line_magic("history", "-l 1")
    out = capsys.readouterr().out
    assert out == "limited_b = 2\n"

    # bare -l defaults to the last 10 lines
    ip.run_line_magic("history", "-l")
    out = capsys.readouterr().out
    assert "limited_a" in out
    assert "limited_b" in out


def test_history_magic_range_with_pattern(hist_magic_shell, capsys):
    ip = hist_magic_shell
    hm = ip.history_manager
    hm.store_inputs(1, "alpha_match = 1")
    hm.store_inputs(2, "beta_nomatch = 2")
    capsys.readouterr()

    ip.run_line_magic("history", "1-2 -g alpha")
    out = capsys.readouterr().out
    assert "alpha_match" in out
    assert "beta_nomatch" not in out


class _FakeTTYStdin:
    def isatty(self):
        return True


def test_history_magic_to_file(hist_magic_shell, tmp_path, capsys, monkeypatch):
    from IPython.core.error import StdinNotImplementedError

    ip = hist_magic_shell
    hm = ip.history_manager
    hm.store_inputs(1, "filed_line = 1")
    outfname = tmp_path / "histout.txt"

    ip.run_line_magic("history", "-f %s" % outfname)
    assert "filed_line = 1" in outfname.read_text(encoding="utf-8")

    # File exists now; without a tty, StdinNotImplementedError means assume yes
    def raiser(*a, **k):
        raise StdinNotImplementedError()

    monkeypatch.setattr("IPython.utils.io.ask_yes_no", raiser)
    capsys.readouterr()
    ip.run_line_magic("history", "-f %s" % outfname)
    assert "Overwriting file." in capsys.readouterr().out

    # With a tty, the user is asked; answering no aborts
    monkeypatch.setattr("sys.stdin", _FakeTTYStdin())
    monkeypatch.setattr("IPython.utils.io.ask_yes_no", lambda *a, **k: False)
    ip.run_line_magic("history", "-f %s" % outfname)
    assert "Aborting." in capsys.readouterr().out

    # answering yes overwrites
    monkeypatch.setattr("IPython.utils.io.ask_yes_no", lambda *a, **k: True)
    ip.run_line_magic("history", "-f %s" % outfname)
    assert "Overwriting file." in capsys.readouterr().out

    # -y skips the prompt entirely
    monkeypatch.setattr("IPython.utils.io.ask_yes_no", raiser)
    ip.run_line_magic("history", "-y -f %s" % outfname)
    out = capsys.readouterr().out
    assert "Overwriting file." not in out
    assert "filed_line = 1" in outfname.read_text(encoding="utf-8")


def test_recall_magic(hist_magic_shell, capsys, monkeypatch):
    ip = hist_magic_shell
    hm = ip.history_manager
    captured = []
    monkeypatch.setattr(
        ip, "set_next_input", lambda s, replace=False: captured.append(s)
    )

    # no argument: recall last output, read straight from user_ns["_"].
    # Set it via monkeypatch rather than by running a cell: earlier tests
    # (e.g. test_displayhook) may have assigned '_' manually, which stops
    # the displayhook from tracking it for the rest of the session.
    monkeypatch.setitem(ip.user_ns, "_", "last_out_value")
    ip.run_line_magic("recall", "")
    assert captured[-1] == "last_out_value"

    # history line number
    hm.store_inputs(1, "rc_line_one = 1")
    ip.run_line_magic("recall", "1")
    assert captured[-1] == "rc_line_one = 1"

    # expression evaluated in the user namespace
    ip.run_line_magic("recall", "40+2")
    assert captured[-1] == "42"

    # search in history for a substring; more recent matches mentioning
    # recall/rep are skipped
    hm.store_inputs(2, "special_srch_token = 5")
    hm.store_inputs(3, "special_srch_token  # rep")
    hm.writeout_cache()
    ip.run_line_magic("recall", "special_srch_token")
    assert captured[-1] == "special_srch_token = 5"

    # nothing found
    capsys.readouterr()
    n_captured = len(captured)
    ip.run_line_magic("recall", "zqxvw_none")
    assert "Couldn't evaluate or find in history: zqxvw_none" in capsys.readouterr().out
    assert len(captured) == n_captured


def test_rerun_magic_bad_options(hist_magic_shell, capsys):
    ip = hist_magic_shell

    ip.run_line_magic("rerun", "-l notanint")
    assert "Number of lines must be an integer" in capsys.readouterr().out

    ip.run_line_magic("rerun", "-l 0")
    assert "Requested 0 last lines - nothing to run" in capsys.readouterr().out

    ip.run_line_magic("rerun", "-l -2")
    assert "Number of lines to rerun cannot be negative" in capsys.readouterr().out

    ip.run_line_magic("rerun", "-g zzz_nothing_matches")
    assert "No lines in history match specification" in capsys.readouterr().out


def test_rerun_magic_executes(hist_magic_shell, capsys):
    ip = hist_magic_shell
    hm = ip.history_manager
    ip.user_ns["rr_acc"] = 0
    hm.store_inputs(1, "rr_acc += 1")
    hm.store_inputs(2, "rr_acc += 10")
    hm.store_inputs(3, "pass")
    capsys.readouterr()

    # -l n reruns the last n lines, not including the latest
    ip.run_line_magic("rerun", "-l 1")
    out = capsys.readouterr().out
    assert "=== Executing: ===" in out
    assert "rr_acc += 10" in out
    assert ip.user_ns["rr_acc"] == 10

    # explicit history range
    ip.run_line_magic("rerun", "1")
    assert ip.user_ns["rr_acc"] == 11

    # -g reruns the most recent matching line
    hm.writeout_cache()
    ip.run_line_magic("rerun", "-g rr_acc")
    assert ip.user_ns["rr_acc"] == 21


def _make_history_db(hist_file: Path, n_entries: int) -> None:
    """Create a history database with the standard schema and some entries."""
    with closing(sqlite3.connect(hist_file)) as con:
        con.execute(
            """CREATE TABLE sessions (session integer
                primary key autoincrement, start timestamp,
                end timestamp, num_cmds integer, remark text)"""
        )
        con.execute(
            """CREATE TABLE history
                (session integer, line integer, source text, source_raw text,
                PRIMARY KEY (session, line))"""
        )
        con.execute(
            """CREATE TABLE output_history
                (session integer, line integer, output text,
                PRIMARY KEY (session, line))"""
        )
        now = datetime.now().isoformat(sep=" ")
        con.execute(
            "INSERT INTO sessions VALUES (1, ?, ?, ?, '')", (now, now, n_entries)
        )
        con.executemany(
            "INSERT INTO history VALUES (1, ?, ?, ?)",
            [(i, "code %d" % i, "code %d" % i) for i in range(n_entries)],
        )
        con.commit()


@pytest.mark.parametrize(
    "subcommand, kept",
    [
        (["trim", "--keep=2"], 2),
        (["clear", "-f"], 0),
    ],
)
def test_history_trim_cli(tmp_path, subcommand, kept):
    """`ipython history trim/clear` must replace the database file.

    All sqlite connections to the old database have to be closed before it is
    unlinked, otherwise this fails on Windows and leaves a stray
    ``history.sqlite.new`` file behind (gh-15241).
    """
    profile_dir = tmp_path / "profile_default"
    profile_dir.mkdir()
    hist_file = profile_dir / "history.sqlite"
    _make_history_db(hist_file, 5)

    env = os.environ.copy()
    env["IPYTHONDIR"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-m", "IPython", "history"] + subcommand,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert list(profile_dir.glob("history.sqlite.new*")) == []
    with closing(sqlite3.connect(hist_file)) as con:
        rows = list(con.execute("SELECT source FROM history"))
    assert len(rows) == kept


def test_saving_thread_flushes_cache_on_stop(hmmax2, tmp_path):
    """Pending history cache must be flushed when the saving thread stops (#15495)."""
    hist_file = tmp_path / "history.sqlite"
    hm = HistoryManager(shell=get_ipython(), hist_file=hist_file)
    try:
        assert hm.save_thread is not None
        _wait_for_thread_db(hm.save_thread)
        hm.save_thread.save_flag.clear()
        with hm.db_input_cache_lock:
            hm.db_input_cache.append((1, "a = 1", "a = 1"))
        hm.save_thread.save_flag.set()
        HistoryManager._stop_thread()

        assert hm.db_input_cache == []
        with closing(sqlite3.connect(hist_file)) as con:
            rows = con.execute("SELECT line, source FROM history").fetchall()
        assert rows == [(1, "a = 1")]
    finally:
        hm.end_session()
