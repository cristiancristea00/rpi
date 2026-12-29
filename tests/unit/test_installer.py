# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Final, final

import copy
import logging
import subprocess

import pytest

from rpi import cli, installer
from rpi.installer import InstallationError, Target, TargetHandler, install
from rpi.remote import Connection
from rpi.settings import Board, HostSettings, Settings


# What describe.sh prints on a Raspberry Pi 5 that was started from an SD card.
_FACTS: Final[frozendict[str, str]] = frozendict(
    {
        'model': 'Raspberry Pi 5 Model B Rev 1.0',
        'root': 'tmpfs',
        'medium': '/dev/mmcblk0',
        'disk_sectors': '1000215216',
        'disk_sector_bytes': '512',
        'disk_model': 'Example SSD',
        'disk_serial': 'S1',
        'bootloader_built': '1765152000',
        'bootloader_capabilities': '127',
        'bootloader_configuration': 'BOOT_ORDER=0xf461|PCIE_PROBE=1|',
        'supply_milliamperes': '5000',
    }
)


_HOST_KEY: Final[str] = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFB9lb3W+FyecjxSl0y7KpUOEQLLWdxvMFaK84nGTdOm'


class _DriveErasedError(Exception):
    """The script that erases the drive was started."""


@pytest.fixture(name='start')
def fixture_start(settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Target]:
    monkeypatch.setattr(installer, 'host_state_directory', lambda _name: tmp_path)
    (tmp_path / 'installer_known_hosts').write_text('')
    monkeypatch.setattr('rpi.installer.SSH_CONFIGURATION_FILE', tmp_path / 'ssh_config')
    monkeypatch.setattr('rpi.installer.installer_known_hosts', lambda _host: tmp_path / 'installer_known_hosts')
    monkeypatch.setattr(Connection, 'find_problem', lambda _connection: None)

    def start(host: HostSettings, **changes: str) -> Target:
        def run(_connection: Connection, _script: str, variables: Mapping[str, str]) -> str:
            if 'user_password' in variables:
                raise _DriveErasedError

            return ''.join(f'{name}={value}\n' for name, value in {**_FACTS, **changes}.items())

        monkeypatch.setattr(Connection, 'run', run)
        seen: list[Target] = []

        with pytest.raises(_DriveErasedError):
            install(settings, host, user_password='', confirm=seen.append, before_restart=lambda _target: None)

        return seen[0]

    return start


# Also those of a host that is switched off, which does no harm and keeps its name in use.
@pytest.mark.parametrize('names', [['rpi5'], ['rpi4'], ['rpi5', 'rpi4']])
def test_a_plain_ssh_knows_every_address(
    switch_on: Callable[..., Settings], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, names: list[str]
) -> None:
    file: Final[Path] = tmp_path / 'ssh_config'
    monkeypatch.setattr(installer, 'host_state_directory', lambda name: tmp_path / name)
    monkeypatch.setattr(installer, 'SSH_CONFIGURATION_FILE', file)
    installer.write_ssh_configuration(switch_on(*names))

    for typed, address, name in (
        ('rpi5', '192.168.1.50', 'rpi5'),
        ('192.168.1.50', '192.168.1.50', 'rpi5'),
        ('192.168.1.51', '192.168.1.51', 'rpi5'),
        ('rpi5-ethernet', '192.168.1.50', 'rpi5'),
        ('rpi5-wifi', '192.168.1.51', 'rpi5'),
        ('100.64.0.5', '100.64.0.5', 'rpi5'),
        ('192.168.1.40', '192.168.1.40', 'rpi4'),
    ):
        result = subprocess.run(['ssh', '-G', '-F', str(file), typed], capture_output=True, check=True, text=True)

        for line in (f'hostname {address}', f'hostkeyalias {name}', 'user alice', 'stricthostkeychecking true'):
            assert line in result.stdout.splitlines(), typed


@final
class _Restart:
    """A Raspberry Pi that is installed without a problem, and answers as a test wants while it restarts."""

    def __init__(self, settings: Settings, host: HostSettings) -> None:
        self._settings: Final[Settings] = settings
        self._host: Final[HostSettings] = host
        # Why each login fails, in turn, or None for one that works. The last one stays.
        self.installer: list[str | None] = [None, None, 'Connection refused']
        self.system: list[str | None] = ['Operation timed out', None]
        self.logins: Final[list[str]] = []
        self.before_login: Callable[[], None] = lambda: None

    def install(self) -> None:
        install(
            self._settings,
            self._host,
            user_password='',
            confirm=lambda _target: None,
            before_restart=lambda _target: None,
        )

    def log_in(self, user: str) -> str | None:
        self.before_login()
        self.logins.append(user)
        problems: Final[list[str | None]] = self.installer if user == 'root' else self.system

        return problems.pop(0) if len(problems) > 1 else problems[0]


@pytest.fixture(name='restart')
def fixture_restart(
    settings: Settings,
    host: HostSettings,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> _Restart:
    restart: Final[_Restart] = _Restart(settings, host)

    def run(_connection: Connection, _script: str, variables: Mapping[str, str] | None = None) -> str:
        if variables is not None and 'user_password' in variables:
            return f'{_HOST_KEY}\n'

        return ''.join(f'{name}={value}\n' for name, value in _FACTS.items())

    def find_problem(connection: Connection) -> str | None:
        return restart.log_in(connection.user)

    monkeypatch.setattr(installer, 'host_state_directory', lambda _name: tmp_path)
    monkeypatch.setattr(installer, 'installer_known_hosts', lambda _host: tmp_path / 'installer_known_hosts')
    monkeypatch.setattr(installer, 'SSH_CONFIGURATION_FILE', tmp_path / 'ssh_config')
    monkeypatch.setattr(installer, '_RETRY_SECONDS', 0.0)
    monkeypatch.setattr(Connection, 'run', run)
    monkeypatch.setattr(Connection, 'find_problem', find_problem)
    (tmp_path / 'installer_known_hosts').touch()
    caplog.set_level(logging.INFO, logger='rpi')

    return restart


def test_the_new_system_is_not_asked_while_the_installer_runs(
    restart: _Restart, caplog: pytest.LogCaptureFixture
) -> None:
    restart.install()

    # Once before the installation.
    assert restart.logins == ['root', 'root', 'root', 'alice', 'alice']
    assert 'The installer on Raspberry Pi 5 (rpi5) stopped after' in caplog.text


def test_an_installer_that_does_not_stop_is_reported(
    restart: _Restart, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(installer, '_STOP_TIMEOUT_SECONDS', -1.0)
    restart.installer = [None]
    restart.install()

    assert 'still runs after' in caplog.text
    # The new system is waited for anyway.
    assert restart.logins[-1] == 'alice'


def test_waiting_ends_if_the_host_keys_are_deleted(restart: _Restart, tmp_path: Path) -> None:
    def delete() -> None:
        if restart.logins[-1:] == ['alice']:
            (tmp_path / 'known_hosts').unlink()

    restart.system = ['Operation timed out']
    restart.before_login = delete

    with pytest.raises(InstallationError, match=r'known_hosts with the host keys of Raspberry Pi 5 \(rpi5\) does not'):
        restart.install()

    assert restart.logins.count('alice') == 2


def test_an_image_has_to_be_prepared_first(restart: _Restart, tmp_path: Path) -> None:
    (tmp_path / 'installer_known_hosts').unlink()

    with pytest.raises(InstallationError, match='start with: uv run rpi prepare rpi5 <volume>'):
        restart.install()

    assert not restart.logins


def test_the_user_sees_what_will_be_erased(start: Callable[..., Target], host: HostSettings) -> None:
    target = start(host)

    assert (target.disk, target.disk_model, target.disk_serial) == ('/dev/nvme0n1', 'Example SSD', 'S1')
    assert not target.is_medium
    assert start(host, medium='/dev/nvme0n1').is_medium


@pytest.mark.parametrize(
    ('changes', 'message'),
    [
        ({'root': 'ext4'}, 'runs from a drive'),
        (
            {'model': 'Raspberry Pi 4 Model B Rev 1.4'},
            r'is a .Raspberry Pi 4 .*, but hosts\.toml says that rpi5 is a Raspberry Pi 5',
        ),
        ({'disk_sectors': ''}, 'has no drive'),
        ({'disk_sectors': '2000000'}, 'at least 4 GB'),
        ({'bootloader_configuration': 'BOOT_ORDER=0xf41|'}, 'could not start from /dev/nvme0n1'),
    ],
)
def test_nothing_is_erased_on_the_wrong_machine(
    start: Callable[..., Target], host: HostSettings, changes: dict[str, str], message: str
) -> None:
    with pytest.raises(InstallationError, match=message):
        start(host, **changes)


def test_a_real_board_is_not_a_virtual_machine(start: Callable[..., Target], host: HostSettings) -> None:
    virtual = copy.replace(host, board=Board.Virtual)

    with pytest.raises(InstallationError, match=r'is a .Raspberry Pi 5 .*, but hosts\.toml says'):
        start(virtual)

    assert not start(virtual, model='').board_model


@pytest.mark.parametrize('answer', ['', 'y', '/dev/sda', '/dev/nvme0n1 '])
def test_only_the_name_of_the_drive_confirms(
    start: Callable[..., Target], host: HostSettings, monkeypatch: pytest.MonkeyPatch, answer: str, settings: Settings
) -> None:
    target = start(host)

    def fake_install(*_arguments: object, confirm: TargetHandler, **_options: object) -> None:
        confirm(target)

    monkeypatch.setattr(cli, 'load_settings', lambda _path: settings)
    monkeypatch.setattr(cli, 'read_secret', lambda _item: '')
    monkeypatch.setattr(cli, 'install', fake_install)
    monkeypatch.setattr('builtins.input', lambda _question: answer)

    assert cli.main(['install', host.name]) == 1

    monkeypatch.setattr('builtins.input', lambda _question: '/dev/nvme0n1')

    assert cli.main(['install', host.name]) == 0
