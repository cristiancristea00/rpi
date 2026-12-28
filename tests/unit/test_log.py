# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import override

import io
import logging
import re
import sys

import pytest

from rpi.log import LineFormatter, wants_colour


class _Terminal(io.StringIO):
    @override
    def isatty(self) -> bool:
        return True


def _record(level: int, *, name: str = 'rpi.image') -> logging.LogRecord:
    return logging.LogRecord(name, level, __file__, 1, 'Verified %s', ('the image',), None)


def test_a_line_has_a_stamp_a_level_and_a_tag() -> None:
    line = LineFormatter(colour=False).format(_record(logging.INFO))

    assert re.fullmatch(r'\[\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d\.\d{3} \S+\] \[INFO\] \[image\] Verified the image', line)


@pytest.mark.parametrize(
    ('level', 'colour'),
    [
        (logging.DEBUG, '\033[34m[DEBUG]'),
        (logging.INFO, '\033[32m[INFO]'),
        (logging.WARNING, '\033[33m[WARNING]'),
        (logging.ERROR, '\033[1m\033[31m[ERROR]'),
    ],
)
def test_colour_marks_the_brackets_and_not_the_message(level: int, colour: str) -> None:
    line = LineFormatter(colour=True).format(_record(level))

    assert line.startswith('\033[2m[')
    assert line.endswith(f'{colour}\033[0m \033[36m[image]\033[0m Verified the image')


def test_an_exception_follows_its_line() -> None:
    try:
        raise ValueError
    except ValueError:
        record = _record(logging.ERROR)
        record.exc_info = sys.exc_info()

    assert LineFormatter(colour=False).format(record).splitlines()[-1] == 'ValueError'


@pytest.mark.parametrize(
    ('environment', 'expected'),
    [
        ({'TERM': 'xterm-256color'}, True),
        ({'TERM': 'dumb'}, False),
        ({}, False),
        ({'TERM': 'xterm-256color', 'NO_COLOR': '1'}, False),
        ({'NO_COLOR': '1', 'FORCE_COLOR': '1'}, False),
        ({'CLICOLOR_FORCE': '1'}, True),
    ],
)
def test_the_environment_decides_about_colour(environment: dict[str, str], *, expected: bool) -> None:
    assert wants_colour(_Terminal(), environment) is expected


def test_a_file_is_not_coloured() -> None:
    assert not wants_colour(io.StringIO(), {'TERM': 'xterm-256color'})
