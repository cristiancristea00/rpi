# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Draws the image beside the banner: a raspberry with the number of the model in it.

It is no copy of the logo of Raspberry Pi, whose trademark rules do not allow one here.
"""

from typing import Final

from rpi.settings import Board


__all__ = ['render_logo']

# fastfetch replaces these by the colours in its configuration.
_FRUIT: Final[str] = '$1'
_LEAF: Final[str] = '$2'
_NUMBER: Final[str] = '$3'

_LEAVES: Final[tuple[str, ...]] = (
    '    ▄▄▄▄     ▄▄▄▄    ',
    '     ▀███▄ ▄███▀     ',
    '       ▀▀███▀▀       ',
)
_TOP: Final[str] = '    ▄▄█████████▄▄    '
# The number is in a hole, whose upper edge is in the first of these lines. Half a line looks as wide as one column, so
# there is the same space on all sides of the number.
_EDGE_WITH_HOLE: Final[str] = '  ▄████▀▀▀▀▀▀▀████▄  '
_EDGE: Final[str] = '  ▄███████████████▄  '
_SIDES: Final[tuple[str, ...]] = (' ██████', '███████', '███████', ' ██████')
_BOTTOM: Final[tuple[str, ...]] = (
    '  ▀███████████████▀  ',
    '    ▀███████████▀    ',
    '       ▀▀███▀▀       ',
)
_FILLING: Final[str] = '███████'


def render_logo(board: Board) -> str:
    """Return `/etc/rpi/logo.txt`. A virtual machine gets a raspberry without a number."""
    number: Final[tuple[str, ...] | None] = _draw_number(board)
    fruit: Final[tuple[str, ...]] = (
        _TOP,
        _EDGE if number is None else _EDGE_WITH_HOLE,
        *(
            f'{side}{_FILLING if number is None else f" {_NUMBER}{row}{_FRUIT} "}{side[::-1]}'
            for side, row in zip(_SIDES, number or _SIDES, strict=True)
        ),
        *_BOTTOM,
    )

    # The colour is set again in every line, because fastfetch resets it at the end of each.
    return ''.join(f'{colour}{line}\n' for colour, lines in ((_LEAF, _LEAVES), (_FRUIT, fruit)) for line in lines)


def _draw_number(board: Board) -> tuple[str, ...] | None:
    match board:
        case Board.Rpi4:
            return '█  █ ', '█▄▄█▄', '   █ ', '   ▀ '
        case Board.Rpi5:
            return '█▀▀▀▀', '▀▀▀▀▄', '▄   █', ' ▀▀▀ '
        case Board.Virtual:
            return None
