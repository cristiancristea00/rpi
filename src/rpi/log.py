# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The form and the colours of the log lines: `[2026.12.28 19:06:50.462 EET] [INFO] [image] Verified the image`."""

from collections.abc import Mapping
from datetime import datetime
from typing import Final, TextIO, final, override

import logging
import os
import sys


__all__ = ['LineFormatter', 'configure_logging', 'wants_colour']

_RESET: Final[str] = '\033[0m'
_STAMP_COLOUR: Final[str] = '\033[2m'
_TAG_COLOUR: Final[str] = '\033[36m'
_LEVEL_COLOURS: Final[frozendict[int, str]] = frozendict(
    {
        logging.DEBUG: '\033[34m',
        logging.INFO: '\033[32m',
        logging.WARNING: '\033[33m',
        logging.ERROR: '\033[1m\033[31m',
        logging.CRITICAL: '\033[1m\033[31m',
    }
)
_COLOURLESS_TERMINALS: Final[frozenset[str]] = frozenset({'', 'dumb'})


@final
class LineFormatter(logging.Formatter):
    """Formats a record as `[time] [LEVEL] [tag] message`, where the tag is the last part of the logger's name.

    Colour marks the brackets only. The level is always spelled out, so a line reads the same without colour.
    """

    def __init__(self, *, colour: bool) -> None:
        """Create a formatter that emits escape sequences if `colour` is true."""
        super().__init__()
        self._colour: Final[bool] = colour

    @override
    def format(self, record: logging.LogRecord) -> str:
        moment: Final[datetime] = datetime.fromtimestamp(record.created).astimezone()
        stamp: Final[str] = f'{moment:%Y.%m.%d %H:%M:%S}.{moment.microsecond // 1000:03d} {moment:%Z}'
        brackets: Final[tuple[str, ...]] = (
            self._paint(f'[{stamp}]', _STAMP_COLOUR),
            self._paint(f'[{record.levelname}]', _LEVEL_COLOURS.get(record.levelno, '')),
            self._paint(f'[{record.name.rpartition(".")[2]}]', _TAG_COLOUR),
        )
        line: Final[str] = f'{" ".join(brackets)} {record.getMessage()}'

        return f'{line}\n{self.formatException(record.exc_info)}' if record.exc_info else line

    def _paint(self, text: str, colour: str) -> str:
        return f'{colour}{text}{_RESET}' if self._colour and colour else text


def wants_colour(stream: TextIO, environment: Mapping[str, str]) -> bool:
    """Return whether to write escape sequences to `stream`.

    `NO_COLOR` turns colour off, else `FORCE_COLOR` or `CLICOLOR_FORCE` turns it on. Without them, colour is for
    terminals that support it.
    """
    if environment.get('NO_COLOR'):
        return False

    if environment.get('FORCE_COLOR') or environment.get('CLICOLOR_FORCE'):
        return True

    return stream.isatty() and environment.get('TERM', '') not in _COLOURLESS_TERMINALS


def configure_logging(level: int = logging.INFO) -> None:
    """Send this package's log lines of at least `level` to the standard error stream."""
    handler: Final[logging.Handler] = logging.StreamHandler(sys.stderr)
    handler.setFormatter(LineFormatter(colour=wants_colour(sys.stderr, os.environ)))

    # The package's own logger, not the root one, because pyinfra formats its output itself.
    logger: Final[logging.Logger] = logging.getLogger('rpi')
    logger.handlers = [handler]
    logger.setLevel(level)
    logger.propagate = False
