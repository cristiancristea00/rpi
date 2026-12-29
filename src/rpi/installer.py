# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Installs Alpine onto a drive of a Raspberry Pi that was started from a prepared image."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import copy
import logging
import time

from rpi.algorithms import HostKeyType
from rpi.boot import boot_files, kernel_options, render_firmware_settings
from rpi.bootloader import Bootloader, Judgement, Verdict, judge_drive
from rpi.errors import RpiError
from rpi.host_keys import fingerprint, render_known_hosts
from rpi.medium import installer_known_hosts
from rpi.paths import SSH_CONFIGURATION_FILE, host_state_directory
from rpi.remote import Connection, load_script, log_variables, render_ssh_configuration
from rpi.settings import Board, HostSettings, Settings
from rpi.ssh_server import render_installed_configuration


__all__ = [
    'InstallationError',
    'Target',
    'TargetHandler',
    'install',
    'record_host_keys',
    'user_connection',
    'write_ssh_configuration',
]

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

_SECTOR_BYTES: Final[int] = 512
_SMALLEST_DISK_BYTES: Final[int] = 4_000_000_000
_STOP_TIMEOUT_SECONDS: Final[float] = 60.0
_START_TIMEOUT_SECONDS: Final[float] = 300.0
_RETRY_SECONDS: Final[float] = 3.0

# The start of the name each board reports for itself. A virtual machine has no name, or one of these.
_VIRTUAL_MODELS: Final[frozenset[str]] = frozenset({'', 'linux,dummy-virt'})
_MODELS: Final[frozendict[Board, tuple[str, ...]]] = frozendict(
    {
        Board.Rpi4: (Board.Rpi4.model, 'Raspberry Pi Compute Module 4'),
        Board.Rpi5: (Board.Rpi5.model, 'Raspberry Pi Compute Module 5'),
    }
)


@final
class InstallationError(RpiError):
    """The Raspberry Pi is not in a state in which it can be installed, or the installation failed."""


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Target:
    """What the Raspberry Pi reports about the drive that is about to be erased."""

    label: Final[str]
    board_model: Final[str]
    disk: Final[str]
    disk_model: Final[str]
    disk_serial: Final[str]
    disk_sectors: Final[int]
    medium: Final[str]
    judgement: Final[Judgement]

    @property
    def disk_bytes(self) -> int:
        """The size of the drive."""
        return self.disk_sectors * _SECTOR_BYTES

    @property
    def is_medium(self) -> bool:
        """Whether the drive is also the one the Raspberry Pi was started from."""
        return self.disk == self.medium


type TargetHandler = Callable[[Target], None]


def user_connection(settings: Settings, host: HostSettings) -> Connection:
    """Return how the user logs in to the installed system of `host`."""
    return Connection(
        host_name=host.name,
        user=settings.user.name,
        address=host.address,
        port=host.port,
        known_hosts=_known_hosts(host),
        identity_file=settings.user.identity_file,
    )


def record_host_keys(host: HostSettings, public_keys: str) -> None:
    """Trust only `public_keys`, one on each line, for the installed system of `host`.

    They must come from a connection that is already verified.
    """
    file: Final[Path] = _known_hosts(host)
    new: Final[Path] = file.with_suffix('.new')
    # In one step, because without the file, nothing could connect to the Raspberry Pi any more.
    new.write_text(render_known_hosts(host.name, public_keys.splitlines()), encoding='ascii')
    new.replace(file)

    for key in public_keys.splitlines():
        _LOGGER.info('%s identifies itself with %s', host.label, fingerprint(key))


def write_ssh_configuration(settings: Settings) -> None:
    """Write the file with which a plain `ssh` to any name or address of a host connects like this project does."""
    connections: Final[dict[str, Connection]] = {}

    for host in settings.hosts:
        connection = user_connection(settings, host)
        # The names of the router are among them, because the Mac does not ask it for them while Tailscale is on.
        connections.update(
            (' '.join(destination.names), copy.replace(connection, address=destination.address))
            for destination in host.destinations
        )

    SSH_CONFIGURATION_FILE.write_text(render_ssh_configuration(connections))


def install(
    settings: Settings,
    host: HostSettings,
    *,
    user_password: str,
    confirm: TargetHandler,
    before_restart: TargetHandler,
) -> None:
    """Erase the drive of `host`, install Alpine onto it, restart the Raspberry Pi, and check that the user can log in.

    Args:
        settings: The project's settings.
        host: The Raspberry Pi, started from a prepared image.
        user_password: The password for `sudo` on the installed system.
        confirm: Called before anything is changed. Must raise an exception unless the user agrees to erase the drive.
        before_restart: Called when the Raspberry Pi is ready to restart, for example to have the image's drive removed.

    Raises:
        InstallationError: The Raspberry Pi or its drive is not the expected one, or the new system did not start.
        RemoteError: The Raspberry Pi could not be reached, or a step of the installation failed.
    """
    installer: Final[Connection] = Connection(
        host_name=host.name,
        user='root',
        address=host.address,
        port=host.port,
        known_hosts=installer_known_hosts(host),
        identity_file=settings.user.identity_file,
    )
    _LOGGER.info('Waiting for the installer on %s at %s', host.label, host.address)
    _wait_until_reachable(installer, host)
    target: Final[Target] = _describe(installer, host)

    if target.judgement.verdict is Verdict.Impossible:
        message: Final[str] = f'{host.label} could not start from {host.disk}: {target.judgement.explanation}'
        raise InstallationError(message)

    confirm(target)

    _LOGGER.info('Installing onto %s with the kernel options: %s', host.disk, ' '.join(kernel_options(host.board)))
    public_keys: Final[str] = installer.run(
        load_script('drive.sh', 'install.sh'),
        {
            **log_variables('install'),
            'disk': host.disk,
            'disk_sectors': str(target.disk_sectors),
            'disk_serial': target.disk_serial,
            'kernel_options': ' '.join(kernel_options(host.board)),
            'host_name': host.name,
            'user_name': settings.user.name,
            'full_name': settings.user.full_name,
            'user_password': user_password,
            'authorized_keys': '\n'.join(settings.user.authorized_keys),
            'sshd_configuration': render_installed_configuration(settings.user.name).rstrip('\n'),
            'host_key_types': ' '.join(key_type.generator_name for key_type in HostKeyType),
            'boot_directory': '/boot/efi' if host.board is Board.Virtual else '/boot',
            'boot_files': ' '.join(boot_files(host.board)),
            'firmware_settings': '' if host.board is Board.Virtual else render_firmware_settings(host).rstrip('\n'),
        },
    )

    # The first login to the new system is verified too, because its keys arrive from the installer.
    record_host_keys(host, public_keys)
    write_ssh_configuration(settings)
    before_restart(target)
    _LOGGER.info('Restarting %s, and waiting until %s can log in', host.label, settings.user.name)
    # In the background, so that the connection ends normally before the network goes away.
    installer.run('(sleep 1; reboot) > /dev/null 2>&1 &\n')
    _wait_until_stopped(installer, host)
    connection: Final[Connection] = user_connection(settings, host)

    # The installer has other host keys and does not let the user in, so an answer can only come from the new system.
    _wait_until_reachable(connection, host)
    _LOGGER.info('%s runs from %s, and %s can log in', host.label, host.disk, connection.user)


def _known_hosts(host: HostSettings) -> Path:
    return host_state_directory(host.name) / 'known_hosts'


def _describe(installer: Connection, host: HostSettings) -> Target:
    lines: Final[list[str]] = installer.run(
        load_script('bootloader.sh', 'drive.sh', 'describe.sh'), {**log_variables('describe'), 'disk': host.disk}
    ).splitlines()
    facts: Final[frozendict[str, str]] = frozendict(
        (name, value) for name, _, value in (line.partition('=') for line in lines)
    )

    if facts['root'] != 'tmpfs':
        message = f'{host.label} runs from a drive, not from a prepared image; installing it again would erase it'
        raise InstallationError(message)

    if not _is_board(facts['model'], host.board):
        message = (
            f'The machine at {host.address} is a {facts["model"] or "virtual machine"!r}, but hosts.toml says that '
            f'{host.name} is a {host.board.model}'
        )
        raise InstallationError(message)

    disk_sectors: Final[int] = int(facts['disk_sectors'] or 0)

    if disk_sectors * _SECTOR_BYTES < _SMALLEST_DISK_BYTES:
        message = f'{host.label} has no drive {host.disk} of at least {_SMALLEST_DISK_BYTES // 10**9} GB'
        raise InstallationError(message)

    bootloader: Final[Bootloader] = Bootloader.from_facts(facts)
    _LOGGER.info(
        '%s: model %s, started from %s, bootloader from %s with the boot order %s, power supply of %s mA',
        *(host.label, facts['model'] or 'unknown', facts['medium'] or 'an unknown drive'),
        *(bootloader.built or 'an unknown date', bootloader.setting('BOOT_ORDER') or 'unknown'),
        bootloader.supply_milliamperes or 'an unknown number of',
    )

    return Target(
        label=host.label,
        board_model=facts['model'],
        disk=host.disk,
        disk_model=facts['disk_model'],
        disk_serial=facts['disk_serial'],
        disk_sectors=disk_sectors,
        medium=facts['medium'],
        judgement=judge_drive(
            host.disk,
            board=host.board,
            bootloader=bootloader,
            sector_bytes=int(facts['disk_sector_bytes']),
            started_from_it=host.disk == facts['medium'],
        ),
    )


def _is_board(model: str, board: Board) -> bool:
    return model in _VIRTUAL_MODELS if board is Board.Virtual else model.startswith(_MODELS[board])


def _wait_until_stopped(installer: Connection, host: HostSettings) -> None:
    # Until then, its answers would look like those of a machine that pretends to be the new system.
    began: Final[float] = time.monotonic()

    while installer.find_problem() is None:
        if time.monotonic() - began > _STOP_TIMEOUT_SECONDS:
            _LOGGER.warning(
                'The installer on %s still runs after %.0f s; turn the power off and on',
                *(host.label, _STOP_TIMEOUT_SECONDS),
            )
            return

        time.sleep(_RETRY_SECONDS)

    _LOGGER.info('The installer on %s stopped after %.0f s', host.label, time.monotonic() - began)


def _wait_until_reachable(connection: Connection, host: HostSettings) -> None:
    began: Final[float] = time.monotonic()
    known_problem: str | None = None

    while True:
        # Each time, because without the file, waiting is of no use, and it may be deleted meanwhile.
        if not connection.known_hosts.exists():
            message = (
                f'The file {connection.known_hosts} with the host keys of {host.label} does not exist; restore it, or '
                f'start with: uv run rpi prepare {host.name} <volume>'
            )
            raise InstallationError(message)

        problem = connection.find_problem()

        if problem is None:
            break

        # Every new reason once, because it shows how far the start is.
        if problem != known_problem:
            _LOGGER.info('No login after %.0f s: %s', time.monotonic() - began, problem)
            known_problem = problem

        if time.monotonic() - began > _START_TIMEOUT_SECONDS:
            minutes = f'{_START_TIMEOUT_SECONDS / 60:.0f}'
            message = f'{host.label} did not let {connection.user} in within {minutes} minutes: {problem}'
            raise InstallationError(message)

        time.sleep(_RETRY_SECONDS)

    _LOGGER.info('%s accepts the login of %s after %.0f s', host.label, connection.user, time.monotonic() - began)
