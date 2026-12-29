# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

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


def test_every_lazy_name_exists() -> None:
    # A misspelt one would fail only when a command uses it.
    for name, value in dict(vars(cli)).items():
        if isinstance(value, types.LazyImportType):
            assert getattr(cli, name) is not None
