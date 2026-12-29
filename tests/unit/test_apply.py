# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import subprocess

import pytest

from rpi import apply as apply_module
from rpi.apply import ApplyError, apply
from rpi.installer import user_connection
from rpi.remote import Connection, RemoteError
from rpi.settings import HostSettings, Settings


@pytest.fixture(name='commands')
def fixture_commands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[list[str]]:
    commands: list[list[str]] = []

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
        commands.append(arguments)

        return subprocess.CompletedProcess(arguments, returncode=1 if len(commands) > 1 else 0)

    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setattr('rpi.installer.host_state_directory', lambda name: tmp_path / name)
    monkeypatch.setattr(apply_module, 'SSH_CONFIGURATION_FILE', tmp_path / 'ssh_config')
    monkeypatch.setattr(Connection, 'options', lambda connection: {'HostName': connection.address})

    return commands


def test_a_dry_run_looks_for_changes(settings: Settings, commands: list[list[str]]) -> None:
    apply(settings, settings.hosts, dry_run=True)

    # pyinfra skips that with --yes.
    assert '--dry' in commands[0]
    assert '--yes' not in commands[0]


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
    ('note', 'is_reported'), [('newer\n', True), ('unreadable\n', True), ('written\n', False), ('', False)]
)
def test_a_boot_order_that_stays_is_reported(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    note: str,
    is_reported: bool,
) -> None:
    monkeypatch.setattr(Connection, 'run', lambda _connection, _script: note)
    host: Final[HostSettings] = settings.host('rpi5')
    apply_module._report_bootloader(user_connection(settings, host), host)

    assert ('rpi5 (Raspberry Pi 5) keeps its boot order' in caplog.text) is is_reported
