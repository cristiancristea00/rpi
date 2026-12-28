# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds shell commands in which no value can become a part of the command."""

from pathlib import PurePath
from string.templatelib import Interpolation, Template
from typing import Final

import shlex


__all__ = ['shell']


def shell(template: Template) -> str:
    """Return the shell command that `template` describes, with every value in it quoted.

    A string, a whole number, or a path becomes one word, and a list or tuple of them one word each. A template inside
    the template is a part of the command, so an optional part is `t''` when it is absent.

    Raises:
        TypeError: The command is not a template, or a value has a type for which no text is certain to be right.
        ValueError: A value has a conversion or a format, such as `!r` or `:03d`, which would be ignored, or it stands
            inside quotes, which its own quotes would end.
    """
    # An f-string has its values in it already, without quotes. Its characters would pass for the parts of a template.
    if not isinstance(template, Template):
        message: Final[str] = 'a shell command must be a template string'
        raise TypeError(message)

    command = ''

    for part in template:
        command += part if isinstance(part, str) else _render(part, before=command)

    return command


def _render(interpolation: Interpolation, *, before: str) -> str:
    if interpolation.conversion is not None or interpolation.format_spec:
        message = f'{{{interpolation.expression}}} must have no conversion and no format'
        raise ValueError(message)

    if _has_open_quote(before):
        message = f'{{{interpolation.expression}}} must not stand inside quotes'
        raise ValueError(message)

    match interpolation.value:
        case Template() as template:
            return shell(template)
        case list() | tuple() as values:
            return ' '.join(_quote(value) for value in values)
        case value:
            return _quote(value)


def _has_open_quote(command: str) -> bool:
    try:
        shlex.split(command)
    except ValueError:
        return True

    return False


def _quote(value: object) -> str:
    match value:
        case str():
            return shlex.quote(value)
        # Python counts True and False as whole numbers, but the shell has no word for them.
        case int() if not isinstance(value, bool):
            # Without `int`, the text of an enum member could be its name.
            return str(int(value))
        case PurePath():
            return shlex.quote(str(value))
        case _:
            message: Final[str] = f'a shell command cannot hold a value of the type {type(value).__name__}'
            raise TypeError(message)
