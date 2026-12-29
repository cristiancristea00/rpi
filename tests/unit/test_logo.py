# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import re

import pytest

from rpi.logo import render_logo
from rpi.settings import Board


@pytest.mark.parametrize('board', Board)
def test_every_drawing_has_the_same_size(board: Board) -> None:
    lines: Final[list[str]] = re.sub(r'\$[123]', '', render_logo(board)).splitlines()

    assert len(lines) == 12
    assert {len(line) for line in lines} == {21}
    # fastfetch would take any other one for a colour too.
    assert '$' not in ''.join(lines)


def test_the_models_differ_only_in_the_number() -> None:
    logos: Final[list[str]] = [render_logo(board) for board in (Board.Rpi4, Board.Rpi5)]
    fruits: Final[set[str]] = {re.sub(r'\$3.{5}', '', logo) for logo in logos}

    assert logos[0] != logos[1]
    assert len(fruits) == 1


def test_a_virtual_machine_has_no_number() -> None:
    assert '$3' not in render_logo(Board.Virtual)
