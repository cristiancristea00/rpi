# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks conventions of the repository that no other tool knows."""

from pathlib import Path
from typing import Final

import re
import subprocess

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


@pytest.mark.parametrize('name', [name for name in _FILES if name not in {'LICENSE', 'uv.lock'}])
def test_a_board_has_its_full_name(name: str) -> None:
    text = (_ROOT / name).read_text(encoding='utf-8')
    # A line break may be in the middle of "Raspberry Pi 5".
    joined = re.sub(r'\n[#\s*>]*', ' ', _FOREIGN_NAMES.sub('', text))

    assert _SHORT_NAMES.findall(joined) == []
