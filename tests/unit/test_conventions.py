# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks conventions of the repository that no other tool knows."""

from pathlib import Path
from typing import Final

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
