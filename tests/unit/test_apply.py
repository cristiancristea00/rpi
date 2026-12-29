# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable
from pathlib import Path
from typing import Final

import copy
import itertools
import json
import logging
import subprocess

import pytest

from rpi import apply as apply_module, cli
from rpi.apply import ApplyError, apply
from rpi.installer import user_connection
from rpi.remote import Connection, RemoteError
from rpi.settings import HostSettings, KernelNights, Settings


@pytest.fixture(name='commands')
def fixture_commands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    commands: list[list[str]] = []

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(arguments)

        return subprocess.CompletedProcess(arguments, returncode=1 if len(commands) > 1 else 0)

    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setattr('rpi.installer.host_state_directory', lambda name: tmp_path / name)
    monkeypatch.setattr('rpi.installer.SSH_CONFIGURATION_FILE', tmp_path / 'ssh_config')
    monkeypatch.setattr(Connection, 'options', lambda connection: {'HostName': connection.address})

    return commands


def test_a_dry_run_looks_for_changes(settings: Settings, commands: list[list[str]]) -> None:
    apply(settings, settings.hosts, dry_run=True)

    # pyinfra skips that with --yes.
    assert '--dry' in commands[0]
    assert '--yes' not in commands[0]


@pytest.mark.parametrize('names', [['rpi5'], ['rpi4'], ['rpi5', 'rpi4']])
def test_pyinfra_configures_only_the_hosts_that_are_switched_on(
    switch_on: Callable[..., Settings], commands: list[list[str]], monkeypatch: pytest.MonkeyPatch, names: list[str]
) -> None:
    monkeypatch.setattr(cli, 'load_settings', lambda _path: switch_on(*names))

    assert cli.main(['apply', '--dry-run']) == 0
    assert [value for option, value in itertools.pairwise(commands[0]) if option == '--limit'] == names


@pytest.mark.parametrize(
    ('rpi5', 'rpi4', 'is_reported'),
    [
        (None, None, False),
        (None, 'even', False),
        ('even', 'odd', False),
        ('even', 'even', True),
        ('every', None, True),
        ('odd', 'every', True),
    ],
)
@pytest.mark.usefixtures('commands')
def test_kernels_in_the_same_night_are_reported(
    settings: Settings, caplog: pytest.LogCaptureFixture, rpi5: str | None, rpi4: str | None, *, is_reported: bool
) -> None:
    hosts: Final[tuple[HostSettings, ...]] = tuple(
        copy.replace(host, kernel_nights=None if nights is None else KernelNights(nights))
        for host, nights in zip(settings.hosts, (rpi5, rpi4), strict=True)
    )
    # Also if only one of them is configured.
    apply(copy.replace(settings, hosts=hosts), hosts[:1], dry_run=True)

    assert (
        'Raspberry Pi 5 (rpi5) and Raspberry Pi 4 (rpi4) may upgrade their kernels in the same night' in caplog.text
    ) is is_reported


def test_one_failure_does_not_keep_the_others_from_being_recorded(
    settings: Settings, commands: list[list[str]], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def run(connection: Connection, script: str) -> str:
        if connection.host_name == 'rpi5':
            message = 'rpi5 is turned off'
            raise RemoteError(message)

        return 'ssh-ed25519 AAAA rpi4\n' if 'ssh_host' in script else ''

    monkeypatch.setattr(Connection, 'run', run)
    monkeypatch.setattr(
        Connection,
        'find_problem',
        lambda connection: 'Operation timed out' if connection.host_name == 'rpi5' else None,
    )
    (tmp_path / 'rpi4').mkdir()
    commands.append([])

    with pytest.raises(ApplyError):
        apply(settings, settings.hosts)

    assert (tmp_path / 'rpi4/known_hosts').read_text() == 'rpi4 ssh-ed25519 AAAA\n'
    assert 'Host rpi5' in (tmp_path / 'ssh_config').read_text()


@pytest.mark.parametrize(
    ('status', 'warnings'),
    [
        ({'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.5', 'fd7a::5'], 'Tags': ['tag:rpi5']}}, []),
        (
            {'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.98.1.2', 'fd7a::5'], 'Tags': ['tag:server']}},
            ['joined without tag:rpi5', 'should have the address 100.64.0.5'],
        ),
        ({'BackendState': 'Running', 'Self': {'TailscaleIPs': ['100.64.0.5']}}, ['joined without tag:rpi5']),
        (
            {'BackendState': 'NeedsMachineAuth', 'Self': {'TailscaleIPs': ['100.98.1.2']}},
            ['has joined Tailscale and waits for your approval: https://console.tailscale.com/admin/machines'],
        ),
        ({'BackendState': 'NeedsLogin'}, ['is not connected to Tailscale']),
        (None, ['is not connected to Tailscale']),
    ],
)
def test_a_wrong_place_in_tailscale_is_reported(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    status: dict[str, object] | None,
    warnings: list[str],
) -> None:
    monkeypatch.setattr(Connection, 'run', lambda _connection, _script: '' if status is None else json.dumps(status))
    host: Final[HostSettings] = settings.host('rpi5')
    apply_module._report_tailscale(user_connection(settings, host), host)
    messages: Final[list[str]] = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]

    assert len(messages) == len(warnings)
    assert all(warning in message for warning, message in zip(warnings, messages, strict=True))


@pytest.mark.parametrize(
    ('note', 'is_reported'), [('newer\n', True), ('unreadable\n', True), ('written\n', False), ('', False)]
)
def test_a_bootloader_that_stays_is_reported(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    note: str,
    is_reported: bool,
) -> None:
    monkeypatch.setattr(Connection, 'run', lambda _connection, _script: note)
    host: Final[HostSettings] = settings.host('rpi5')
    apply_module._report_bootloader(user_connection(settings, host), host)

    assert ('Raspberry Pi 5 (rpi5) keeps the settings of its bootloader' in caplog.text) is is_reported
