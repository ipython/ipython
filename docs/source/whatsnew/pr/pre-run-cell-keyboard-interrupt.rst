KeyboardInterrupt in ``pre_execute`` / ``pre_run_cell`` callbacks
-----------------------------------------------------------------

A ``KeyboardInterrupt`` raised by (or delivered to) a ``pre_execute`` or
``pre_run_cell`` callback is no longer swallowed: the cell body does not
run, and the execution result reports failure with the
``KeyboardInterrupt`` as ``error_before_exec``. Previously the interrupt
was printed as a callback error and the cell then executed to completion
with ``success=True``. The behaviour for ``post_execute`` and
``post_run_cell`` callbacks is unchanged.
