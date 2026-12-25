"""
The IPython lexers are now a separate package, ipython-pygments-lexers.

Importing from here is deprecated and may break in the future.
"""
# -----------------------------------------------------------------------------
# Copyright (c) 2013, the IPython Development Team.
#
# Distributed under the terms of the Modified BSD License.
#
# The full license is in the file COPYING.txt, distributed with this software.
# -----------------------------------------------------------------------------

from ipython_pygments_lexers import (
    IPythonLexer,
    IPython3Lexer,
    IPythonPartialTracebackLexer as _IPythonPartialTracebackLexer,
    IPythonTracebackLexer as _IPythonTracebackLexer,
    IPythonConsoleLexer as _IPythonConsoleLexer,
    IPyLexer as _IPyLexer,
)
from typing import Any

from pygments.lexer import DelegatingLexer, Lexer, bygroups
from pygments.token import Name, Other, Text


class IPythonPartialTracebackLexer(_IPythonPartialTracebackLexer):
    """Partial traceback lexer that keeps exception messages as text.

    The upstream lexer tags every line that is not part of a traceback frame
    as ``Other``, which ``IPythonTracebackLexer`` re-lexes as Python.  The
    continuation lines of a multi-line exception message are prose, not
    Python, so characters such as backticks became ``Error`` tokens (see
    :ghissue:`14142`).  They are kept as text until the next traceback section
    starts.
    """

    tokens: dict[str, list[Any]] = {
        **_IPythonPartialTracebackLexer.tokens,
        # Replace the upstream exception-message rule (second to last) and
        # catch-all (last).  The other rules are left untouched.
        "root": [
            *_IPythonPartialTracebackLexer.tokens["root"][:-2],
            # (Exception Identifier)(Message), then continuation lines
            (
                r"(?u)(^[^\d\W][\w.]*)(:.*?\n)",
                bygroups(Name.Exception, Text),
                "message",
            ),
            # Outside a message, indented lines are traceback code.
            (r"^([ \t]+.*\n)", Other),
            # Everything else (headers, chained-exception notes, ...) is prose.
            (r".*\n", Text),
        ],
        "message": [
            # A new traceback section or frame ends the message.
            (r"(?=(\^C)?-+\n)", Text, "#pop"),
            (r"(?=  File )", Text, "#pop"),
            (r"(?=Traceback \(most recent call last\):)", Text, "#pop"),
            (r"(?=During handling of the above exception)", Text, "#pop"),
            (r"(?=The above exception was the direct cause)", Text, "#pop"),
            (r".*\n", Text),
            (r".+", Text),
        ],
    }


class IPythonTracebackLexer(_IPythonTracebackLexer):
    """IPython traceback lexer using the message-aware partial lexer above."""

    def __init__(self, **options: Any) -> None:
        DelegatingLexer.__init__(
            self, IPython3Lexer, IPythonPartialTracebackLexer, **options
        )


class IPythonConsoleLexer(_IPythonConsoleLexer):
    """IPython console lexer using the message-aware traceback lexer above."""

    def __init__(self, **options: Any) -> None:
        super().__init__(**options)
        self.tblexer = IPythonTracebackLexer(**options)


class IPyLexer(_IPyLexer):
    """IPython session lexer using the fixed console lexer above."""

    def __init__(self, **options: Any) -> None:
        Lexer.__init__(self, **options)
        self.IPythonLexer = IPythonLexer(**options)
        self.IPythonConsoleLexer = IPythonConsoleLexer(**options)


__all__ = [
    "IPython3Lexer",
    "IPythonLexer",
    "IPythonPartialTracebackLexer",
    "IPythonTracebackLexer",
    "IPythonConsoleLexer",
    "IPyLexer",
]
