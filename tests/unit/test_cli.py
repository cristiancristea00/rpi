# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable
from pathlib import Path
from typing import Final

import logging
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


@pytest.fixture(name='configure')
def fixture_configure(
    switch_on: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> Callable[..., Settings]:
    """Lets the commands read settings in which only the named hosts are switched on."""

    def configure(*names: str) -> Settings:
        settings: Final[Settings] = switch_on(*names)
        monkeypatch.setattr(cli, 'load_settings', lambda _path: settings)

        return settings

    # It would take the lines away from pytest.
    monkeypatch.setattr(cli, 'configure_logging', lambda: None)
    caplog.set_level(logging.INFO, logger='rpi')

    return configure


@pytest.fixture(name='_both')
def fixture_both(configure: Callable[..., Settings]) -> None:
    configure('rpi5', 'rpi4')


@pytest.fixture(name='used')
def fixture_used(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Returns the names of the hosts for which a command does something."""
    used: Final[list[str]] = []

    def use(_settings: Settings, hosts: HostSettings | tuple[HostSettings, ...], *_values: object, **_: object) -> str:
        used.extend(host.name for host in (hosts if isinstance(hosts, tuple) else (hosts,)))

        return ''

    for name in ('apply', 'check', 'enter_secrets', 'install', 'measure', 'prepare_medium'):
        monkeypatch.setattr(cli, name, use)

    monkeypatch.setattr(cli, 'read_secret', lambda _item: 'correct horse')

    return used


@pytest.mark.parametrize('command', ['secrets', 'apply', 'check', 'measure'])
@pytest.mark.parametrize('names', [['rpi5'], ['rpi4'], ['rpi5', 'rpi4']])
def test_a_command_without_a_name_uses_the_hosts_that_are_switched_on(
    configure: Callable[..., Settings],
    used: list[str],
    caplog: pytest.LogCaptureFixture,
    command: str,
    names: list[str],
) -> None:
    settings: Final[Settings] = configure(*names)

    assert cli.main([command]) == 0
    assert used == names
    assert [record.getMessage() for record in caplog.records] == [
        f'Leaving out {host.label}, because hosts.toml has enabled = false for it'
        for host in settings.hosts
        if host.name not in names
    ]


@pytest.mark.parametrize('command', ['secrets', 'apply', 'check', 'measure'])
@pytest.mark.usefixtures('_both')
def test_a_name_limits_a_command_to_that_host(used: list[str], monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    monkeypatch.setattr(cli, 'has_secret', lambda _item: False)

    assert cli.main([command, 'rpi4']) == 0
    assert used == ['rpi4']


@pytest.mark.parametrize(
    'arguments',
    [
        ['secrets', 'rpi4'],
        ['prepare', 'rpi4', '/Volumes/PIBOOT'],
        ['install', 'rpi4'],
        ['apply', 'rpi4'],
        ['apply', 'rpi5', 'rpi4'],
        ['check', 'rpi4'],
        ['measure', 'rpi4'],
    ],
)
def test_nothing_is_done_with_a_named_host_that_is_switched_off(
    configure: Callable[..., Settings], used: list[str], caplog: pytest.LogCaptureFixture, arguments: list[str]
) -> None:
    configure('rpi5')

    assert cli.main(arguments) == 1
    assert not used
    assert 'Raspberry Pi 4 (rpi4) is switched off; set enabled = true for it in hosts.toml' in caplog.text


@pytest.fixture(name='wifi_questions')
def fixture_wifi_questions(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Returns whether each run of `rpi secrets` asks for the passphrase."""
    questions: Final[list[bool]] = []
    monkeypatch.setattr(cli, 'enter_secrets', lambda _settings, _hosts, *, with_wifi: questions.append(with_wifi))

    return questions


# In the example, only the Raspberry Pi 5 uses Wi-Fi.
@pytest.mark.parametrize(('names', 'is_asked'), [(['rpi5'], True), (['rpi4'], False), (['rpi5', 'rpi4'], True)])
def test_the_passphrase_is_asked_for_only_if_a_host_uses_wifi(
    configure: Callable[..., Settings], wifi_questions: list[bool], names: list[str], *, is_asked: bool
) -> None:
    configure(*names)

    assert cli.main(['secrets']) == 0
    assert wifi_questions == [is_asked]


@pytest.mark.parametrize(
    ('name', 'is_stored', 'is_asked'), [('rpi5', True, False), ('rpi5', False, True), ('rpi4', False, False)]
)
@pytest.mark.usefixtures('_both')
def test_a_named_host_needs_the_passphrase_only_once(
    wifi_questions: list[bool], monkeypatch: pytest.MonkeyPatch, name: str, *, is_stored: bool, is_asked: bool
) -> None:
    monkeypatch.setattr(cli, 'has_secret', lambda _item: is_stored)

    assert cli.main(['secrets', name]) == 0
    assert wifi_questions == [is_asked]


def test_every_lazy_name_exists() -> None:
    # A misspelt one would fail only when a command uses it.
    for name, value in dict(vars(cli)).items():
        if isinstance(value, types.LazyImportType):
            assert getattr(cli, name) is not None
