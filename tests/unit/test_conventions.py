# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks conventions of the repository that no other tool knows."""

from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Final

import ast
import re
import subprocess
import tokenize

import pytest


_ROOT: Final[Path] = Path(__file__).parents[2]
_FILES: Final[tuple[str, ...]] = tuple(
    name
    for name in subprocess.run(
        ['git', 'ls-files', '-z'], capture_output=True, check=True, cwd=_ROOT, text=True
    ).stdout.split('\0')
    # A link has the text of another file, and this file has the names it looks for.
    if name and not (_ROOT / name).is_symlink() and (_ROOT / name).is_file() and _ROOT / name != Path(__file__)
)

# The firmware's own filter in config.txt and Alpine's packages, whose names others have chosen.
_FOREIGN_NAMES: Final[re.Pattern[str]] = re.compile(r'\[pi4\]|raspberrypi-eeprom-pi[45]')
_SHORT_NAMES: Final[re.Pattern[str]] = re.compile(r'(?<!r)pi[45]\b|(?<!raspberry )\bpi [45]\b', re.IGNORECASE)

# Five or more digits in a row, or a separator in a number that is short enough to read without one.
_UNGROUPED: Final[re.Pattern[str]] = re.compile(
    r'[1-9]\d{4}|\d_\d{3}(?![\d_])|0x[\da-f_]*[\da-f]{5}|0b[01_]*[01]{5}', re.IGNORECASE
)

# The text of these is for programmers, or goes into the middle of another message.
_EMBEDDED_ERRORS: Final[frozenset[str]] = frozenset(
    {'ConnectionError', 'NotImplementedError', 'TypeError', 'ValueError'}
)
# The functions whose `SettingsError` is shown as it is.
_SHOWING_FUNCTIONS: Final[frozenset[str]] = frozenset({'host', 'load_settings'})
# A small letter, or a value that is no label, which starts with the model, and no text that has its own capital letter.
_SMALL_START: Final[re.Pattern[str]] = re.compile(
    r'[a-z]|\{(?!((\w+\.)?label|_label\(host\)|error|advice|stage|place|_render_place\(.*\)|_start_sentence\(.*\))\})'
)
# The same in a script, where these variables pass a whole text on.
_SMALL_SCRIPT_START: Final[re.Pattern[str]] = re.compile(r'[a-z]|\$(?!line"|1"|description\b)')
_SCRIPT_MESSAGE: Final[re.Pattern[str]] = re.compile(
    r"""\b(?:log (?:DEBUG|INFO|WARNING|ERROR)|fail|check|ebegin)[ \\\n]+["\'](.+)"""
)


@pytest.mark.parametrize('name', [name for name in _FILES if name not in {'LICENSE', 'uv.lock'}])
def test_a_board_has_its_full_name(name: str) -> None:
    text: Final[str] = (_ROOT / name).read_text(encoding='utf-8')
    # A line break may be in the middle of "Raspberry Pi 5".
    joined: Final[str] = re.sub(r'\n[#\s*>]*', ' ', _FOREIGN_NAMES.sub('', text))

    assert _SHORT_NAMES.findall(joined) == []


@pytest.mark.parametrize('name', [name for name in _FILES if name.endswith('.py')])
def test_the_digits_of_long_numbers_are_grouped(name: str) -> None:
    with (_ROOT / name).open('rb') as file:
        numbers: Final[list[str]] = [
            token.string for token in tokenize.tokenize(file.readline) if token.type == tokenize.NUMBER
        ]

    assert [number for number in numbers if _UNGROUPED.match(number)] == []


@pytest.mark.parametrize('name', [name for name in _FILES if name.startswith('src/') and name.endswith('.py')])
def test_every_message_of_python_starts_with_a_capital_letter(name: str) -> None:
    tree: Final[ast.Module] = ast.parse((_ROOT / name).read_text(encoding='utf-8'))

    assert [start for start in _messages(tree) if _SMALL_START.match(start)] == []


@pytest.mark.parametrize(
    'code',
    [
        "_LOGGER.info('small')",
        "_LOGGER.info('%s failed', host.name)",
        "_LOGGER.log(level, '%s: %d', *(name, 1))",
        "message = f'{path} is missing'\n    raise RpiError(message)",
        "if a: pass\n    else:\n        message = 'small'\n        raise RpiError(message)",
        "input('small?')",
    ],
)
def test_a_small_letter_would_be_found(code: str) -> None:
    starts: Final[list[str]] = list(_messages(ast.parse(f'def function():\n    {code}\n')))

    assert [start for start in starts if _SMALL_START.match(start)] != []


@pytest.mark.parametrize('name', [name for name in _FILES if name.startswith('src/') and not name.endswith('.py')])
def test_every_message_of_a_script_starts_with_a_capital_letter(name: str) -> None:
    text: Final[str] = (_ROOT / name).read_text(encoding='utf-8')

    assert [message for message in _SCRIPT_MESSAGE.findall(text) if _SMALL_SCRIPT_START.match(message)] == []


def _messages(tree: ast.Module) -> Iterator[str]:
    """Yield how everything starts that a module logs, asks, or shows as an error, with `{}` around a value."""
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef):
            continue

        for node in ast.walk(function):
            if isinstance(node, ast.Call):
                yield from _starts_of_call(node)

            for name in ('body', 'orelse', 'finalbody'):
                block = getattr(node, name, None)

                for before, after in pairwise(block if isinstance(block, list) else []):
                    if _raises_shown_error(after, function=function.name) and isinstance(
                        before, ast.Assign | ast.AnnAssign
                    ):
                        yield from _starts_of(before.value)


def _starts_of_call(call: ast.Call) -> Iterator[str]:
    match call:
        case ast.Call(func=ast.Name(id='input' | '_read_hidden'), args=[prompt, *_]):
            yield from _starts_of(prompt)
        case ast.Call(func=ast.Attribute(value=ast.Name(id='_LOGGER'), attr=name), args=arguments):
            # The level comes first in `log`.
            text, *values = arguments[1:] if name == 'log' else arguments
            starts: Final[list[str]] = list(_starts_of(text))

            if values and starts and starts[0].startswith('%'):
                # Several values may stand in one tuple.
                first: Final[ast.expr] = values[0].value if isinstance(values[0], ast.Starred) else values[0]
                value: Final[ast.expr] = first.elts[0] if isinstance(first, ast.Tuple) else first
                yield from tuple(_starts_of(value)) or (f'{{{ast.unparse(value)}}}',)
            else:
                yield from starts
        case _:
            pass


def _raises_shown_error(statement: ast.stmt, *, function: str) -> bool:
    match statement:
        case ast.Raise(exc=ast.Call(func=ast.Name(id='SettingsError'))):
            return function in _SHOWING_FUNCTIONS
        case ast.Raise(exc=ast.Call(func=ast.Name(id=name))):
            return name not in _EMBEDDED_ERRORS
        case _:
            return False


def _starts_of(text: ast.expr | None) -> Iterator[str]:
    match text:
        case ast.Constant(value=str(start)) | ast.JoinedStr(values=[ast.Constant(value=str(start)), *_]):
            yield start
        case ast.JoinedStr(values=[ast.FormattedValue(value=value), *_]):
            yield f'{{{ast.unparse(value)}}}'
        case ast.IfExp(body=body, orelse=orelse):
            yield from _starts_of(body)
            yield from _starts_of(orelse)
        case _:
            pass
