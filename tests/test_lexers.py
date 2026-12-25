"""Tests for the lexers re-exported by IPython.lib.lexers."""

import pytest
from pygments import highlight
from pygments.filters import RaiseOnErrorTokenFilter
from pygments.formatters import HtmlFormatter
from pygments.token import Error, Name, Text

from IPython.lib.lexers import (
    IPyLexer,
    IPythonConsoleLexer,
    IPythonTracebackLexer,
)

# Continuation lines of a multi-line exception message are prose, not Python.
MULTILINE_MESSAGE = "TypeError: `foo` is deprecated.\nUse `bar` instead.\n"


def _error_tokens(lexer, code):
    return [(ttype, value) for ttype, value in lexer.get_tokens(code) if ttype is Error]


def test_traceback_multiline_message_with_backticks():
    """Backticks in a multi-line exception message are not Error tokens."""
    assert _error_tokens(IPythonTracebackLexer(), MULTILINE_MESSAGE) == []
    # Raising on Error tokens is what breaks sphinx/myst-nb documentation builds.
    highlight(
        MULTILINE_MESSAGE,
        IPythonTracebackLexer(filters=[RaiseOnErrorTokenFilter()]),
        HtmlFormatter(),
    )


def test_traceback_message_continuation_lines_are_text():
    code = "ValueError: invalid value\n  expected `a` or `b`\n"
    tokens = list(IPythonTracebackLexer().get_tokens(code))
    assert not [t for t in tokens if t[0] is Error]
    exception_name, *rest = [t for t in tokens if t[1].strip()]
    assert exception_name[0] is Name.Exception
    assert all(ttype is Text for ttype, value in rest)


def test_traceback_code_lines_are_still_python_lexed():
    code = (
        "Traceback (most recent call last):\n"
        '  File "example.py", line 1, in <module>\n'
        "    answer = 42\n"
        "TypeError: `foo`\n"
    )
    tokens = list(IPythonTracebackLexer().get_tokens(code))
    assert not [t for t in tokens if t[0] is Error]
    assert "answer" in {value for ttype, value in tokens if ttype is Name}


@pytest.mark.parametrize("lexer_cls", [IPythonConsoleLexer, IPyLexer])
def test_console_traceback_message_with_backticks(lexer_cls):
    code = (
        "In [1]: 1/0\n"
        "---------------------------------------------------------------------------\n"
        "ZeroDivisionError                         Traceback (most recent call last)\n"
        "Cell In[1], line 1\n"
        "----> 1 1/0\n"
        "\n"
        "ZeroDivisionError: `boom`\n"
        "Use `bar` instead.\n"
    )
    assert _error_tokens(lexer_cls(), code) == []
