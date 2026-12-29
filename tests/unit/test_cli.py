# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import types

import pytest

from rpi import cli
from rpi.errors import RpiError
from rpi.settings import HostSettings, Settings


def test_an_interruption_is_not_a_traceback(monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(_path: Path) -> Settings:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, 'load_settings', interrupt)

    assert cli.main(['check']) == 130


def test_one_failure_does_not_hide_the_other_hosts(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    checked: list[str] = []

    def check(_settings: Settings, host: HostSettings, *, sudo_password: str) -> None:
        checked.append(host.name)
        raise RpiError(sudo_password)

    monkeypatch.setattr(cli, 'load_settings', lambda _path: settings)
    monkeypatch.setattr(cli, 'read_secret', lambda _item: 'an error')
    monkeypatch.setattr(cli, 'check', check)

    assert cli.main(['check']) == 1
    assert checked == ['rpi5', 'rpi4']


@pytest.mark.parametrize(
    ('arguments', 'names', 'with_wifi'), [([], ['rpi5', 'rpi4'], True), (['rpi4'], ['rpi4'], False)]
)
def test_names_limit_the_secrets(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, arguments: list[str], names: list[str], *, with_wifi: bool
) -> None:
    calls: Final[list[tuple[list[str], bool]]] = []
    monkeypatch.setattr(cli, 'load_settings', lambda _path: settings)
    monkeypatch.setattr(
        cli,
        'enter_secrets',
        lambda _settings, hosts, *, with_wifi: calls.append(([host.name for host in hosts], with_wifi)),
    )

    assert cli.main(['secrets', *arguments]) == 0
    assert calls == [(names, with_wifi)]


def test_every_lazy_name_exists() -> None:
    # A misspelt one would fail only when a command uses it.
    for name, value in dict(vars(cli)).items():
        if isinstance(value, types.LazyImportType):
            assert getattr(cli, name) is not None
