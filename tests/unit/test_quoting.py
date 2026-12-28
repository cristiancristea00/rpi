# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import PurePosixPath
from string.templatelib import Template
from typing import cast

import enum
import subprocess

import pytest

from rpi.quoting import shell


def test_a_value_cannot_become_a_command() -> None:
    text = """it's; reboot; $(reboot) `reboot` "$HOME" \\ \n*"""
    result = subprocess.run(['sh', '-c', shell(t'printf %s {text}')], capture_output=True, check=True, text=True)

    assert result.stdout == text


def test_a_simple_value_stays_as_it_is() -> None:
    path = PurePosixPath('/etc/motd')

    assert shell(t'head -n {3} {path} > {path}.new') == 'head -n 3 /etc/motd > /etc/motd.new'
    assert shell(t'echo {""}') == "echo ''"


def test_a_list_becomes_several_words() -> None:
    assert shell(t'rm {["a", "b c"]} {(1, PurePosixPath("d"))}') == "rm a 'b c' 1 d"
    assert shell(t'rm {()}') == 'rm '


def test_a_template_in_a_template_stays_a_command() -> None:
    name = 'a b'

    assert shell(t'{{ true; {t"rm {name}; "}{t""}}}') == "{ true; rm 'a b'; }"


@pytest.mark.parametrize('value', [None, True, 1.5, b'text', {'a': 1}, [['a']], [t'a'], {'a'}])
def test_a_value_without_a_certain_text_is_refused(value: object) -> None:
    with pytest.raises(TypeError, match='cannot hold a value of the type'):
        shell(t'echo {value}')


def test_a_format_is_refused() -> None:
    number = 7

    with pytest.raises(ValueError, match=r'\{number\} must have no conversion'):
        shell(t'echo {number:03d}')

    with pytest.raises(ValueError, match=r'\{number\} must have no conversion'):
        shell(t'echo {number!r}')


def test_an_f_string_is_refused() -> None:
    with pytest.raises(TypeError, match='must be a template string'):
        shell(cast('Template', f'echo {"a; reboot"}'))


@pytest.mark.parametrize(
    'template',
    [
        t"echo '{'a'}'",
        t'echo "{"a"}"',
        t"""echo "it's {'a'}" """,
        t"sh -c '{t'echo {1}'}'",
        t"echo {'b c'} '{'a'}'",
    ],
)
def test_a_value_inside_quotes_is_refused(template: Template) -> None:
    with pytest.raises(ValueError, match='must not stand inside quotes'):
        shell(template)


def test_quotes_that_are_closed_do_no_harm() -> None:
    name = "it's"

    assert shell(t"""echo "it's" 'a "b' {name} "$(date "+%H %M")" {name}""") == (
        """echo "it's" 'a "b' 'it'"'"'s' "$(date "+%H %M")" 'it'"'"'s'"""
    )


def test_an_enum_gives_its_value_and_not_its_name() -> None:
    class Name(str, enum.Enum):  # ruff: ignore[manual-str-enum] (its text is the name of the member)
        Spaced = 'a b'

    class Number(int, enum.Enum):
        One = 1

    assert shell(t'echo {Name.Spaced} {Number.One} {-1}') == "echo 'a b' 1 -1"
