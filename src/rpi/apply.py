# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs pyinfra with this project's inventory and tasks."""

from collections.abc import Collection, Mapping, Sequence
from importlib import resources
from typing import Final, NotRequired, ReadOnly, TypedDict, cast, final

import itertools
import json
import logging
import subprocess
import sys

from rpi.bootloader import Attempt
from rpi.errors import RpiError
from rpi.installer import record_host_keys, user_connection, write_ssh_configuration
from rpi.paths import SSH_CONFIGURATION_FILE
from rpi.quoting import shell
from rpi.remote import Connection, RemoteError
from rpi.resolver import SYSTEM_CONFIGURATION, USES_RESOLVER
from rpi.settings import HostSettings, KernelNights, Settings
from rpi.tailscale import MACHINES_PAGE, JoinedState


__all__ = ['BOOTLOADER_NOTE', 'RESTART_MARKER', 'ApplyError', 'apply']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# Exists from a change that needs a restart until that restart, because /run is in memory.
RESTART_MARKER: Final[str] = '/run/rpi-restart-required'
# Holds an `Attempt` from an attempt to write the bootloader until the restart.
BOOTLOADER_NOTE: Final[str] = '/run/rpi-bootloader'


@final
class ApplyError(RpiError):
    """pyinfra could not configure every host."""


@final
class _TailscaleNode(TypedDict):
    """What Tailscale says about its own machine, as far as it is used here."""

    TailscaleIPs: ReadOnly[Sequence[str]]
    Tags: NotRequired[ReadOnly[Sequence[str] | None]]


def apply(settings: Settings, hosts: Sequence[HostSettings], *, dry_run: bool = False) -> None:
    """Configure `hosts`.

    Args:
        settings: The project's settings.
        hosts: The installed Raspberry Pis to configure.
        dry_run: Show what would change instead of changing it.

    Raises:
        ApplyError: Something failed on at least one host. The log says what.
    """
    _report_shared_nights(settings.enabled_hosts)
    limit: Final[list[str]] = [*('--limit', host.name) for host in hosts]
    _LOGGER.info('%s %s', 'Looking for differences on' if dry_run else 'Configuring', _list_labels(hosts))

    with resources.as_file(resources.files('rpi') / 'deploy') as directory:
        # In a process of its own, because pyinfra replaces parts of Python's standard library when it starts.
        result: Final[subprocess.CompletedProcess[bytes]] = subprocess.run(
            [
                # With --json, pyinfra leaves out its own tables and results. With --yes, it does not look for changes
                # in advance, and a dry run would show nothing.
                *(sys.executable, '-m', 'rpi.deploy', '--json', '--dry' if dry_run else '--yes', *limit),
                *(str(directory / 'inventory.py'), str(directory / 'configure.py')),
            ],
            check=False,
            # pyinfra runs a config.py that it finds in the current directory.
            cwd=directory,
            # The JSON, which has nothing that the log does not say.
            stdout=subprocess.DEVNULL,
        )

    if not dry_run:
        for host in hosts:
            _finish(user_connection(settings, host), host)

        write_ssh_configuration(settings)
        _LOGGER.info('Wrote %s for a plain ssh', SSH_CONFIGURATION_FILE)

    if result.returncode != 0:
        message: Final[str] = 'The configuration did not work on every host; the log above says why'
        raise ApplyError(message)


def _list_labels(hosts: Collection[HostSettings]) -> str:
    return ', '.join(host.label for host in hosts)


def _report_shared_nights(hosts: Sequence[HostSettings]) -> None:
    # Only what hosts.toml says counts, because three hosts for which it says nothing have to share.
    for first, second in itertools.combinations(hosts, 2):
        nights = {first.kernel_nights, second.kernel_nights}

        if KernelNights.Every in nights or (len(nights) == 1 and None not in nights):
            _LOGGER.warning(
                '%s and %s may upgrade their kernels in the same night; leave out kernel_nights in hosts.toml to let '
                'them take turns',
                *(first.label, second.label),
            )


def _finish(connection: Connection, host: HostSettings) -> None:
    # The run has already reported a host that cannot be reached, and `run` would let ssh write to the terminal again.
    if (problem := connection.find_problem()) is not None:
        _LOGGER.warning('The host keys of %s were not updated: %s', host.label, problem)
        return

    try:
        # The run may have created a key of a stronger type.
        record_host_keys(host, connection.run('cat /etc/ssh/ssh_host_*_key.pub\n'))
        _report_names(connection, host)
        _report_tailscale(connection, host)
        _report_bootloader(connection, host)
        _report_restart(connection, host)
    except RemoteError:
        # The connection was lost in the meantime, or the installation has no keys.
        _LOGGER.warning('The host keys of %s were not updated', host.label)


def _report_names(connection: Connection, host: HostSettings) -> None:
    # Also after a run that failed, because nothing else tells that the questions are not encrypted.
    if connection.run(shell(t'cat {SYSTEM_CONFIGURATION}\n')) != USES_RESOLVER:
        _LOGGER.warning(
            '%s looks names up without encryption until "rpi apply" ends without an error, because its resolver is not '
            'in use',
            host.label,
        )


def _report_tailscale(connection: Connection, host: HostSettings) -> None:
    status: Final[Mapping[str, object]] = json.loads(
        connection.run('tailscale status --json --peers=false 2> /dev/null || true\n') or '{}'
    )

    match status.get('BackendState'):
        case JoinedState.Running:
            pass
        case JoinedState.NeedsApproval:
            _LOGGER.warning('%s has joined Tailscale and waits for your approval: %s', host.label, MACHINES_PAGE)
            return
        case _:
            _LOGGER.warning('%s is not connected to Tailscale', host.label)
            return

    own: Final[_TailscaleNode] = cast('_TailscaleNode', status['Self'])
    tags: Final[Sequence[str]] = own.get('Tags') or ()
    addresses: Final[Sequence[str]] = own['TailscaleIPs']
    _LOGGER.info(
        '%s is in Tailscale as %s, with %s', host.label, ' and '.join(addresses), ' and '.join(tags) or 'no tag'
    )

    # Neither stops the run, because only the owner can change them, outside of the machine.
    if host.tailscale_tag not in tags:
        _LOGGER.warning(
            'The access rules do not know %s, because it joined without %s; edit its tags in the admin console of '
            'Tailscale, or let it join again with a key that has this tag',
            *(host.label, host.tailscale_tag),
        )

    if host.tailscale_address is not None and host.tailscale_address not in addresses:
        _LOGGER.warning(
            '%s should have the address %s; set it in the admin console of Tailscale under "Edit machine IPv4"',
            *(host.label, host.tailscale_address),
        )


def _report_bootloader(connection: Connection, host: HostSettings) -> None:
    # Not an error of the run, because the Raspberry Pi works with the settings it has.
    match connection.run(shell(t'cat {BOOTLOADER_NOTE} 2> /dev/null || true\n')).strip():
        case Attempt.Newer:
            _LOGGER.warning(
                '%s keeps the settings of its bootloader until Alpine has a newer one, because its own is newer; '
                '"sudo rpi-eeprom-config --edit" in Raspberry Pi OS can change them sooner',
                host.label,
            )
        case Attempt.Unreadable:
            _LOGGER.warning(
                '%s keeps the settings of its bootloader, because they cannot be read; if that is still so after a '
                'restart, install a new one with the image "SD Card Boot" of Raspberry Pi Imager',
                host.label,
            )
        case _:
            pass


def _report_restart(connection: Connection, host: HostSettings) -> None:
    if connection.run(shell(t'[ ! -e {RESTART_MARKER} ] || echo yes\n')):
        _LOGGER.warning('%s uses its new boot settings only after a restart: sudo reboot', host.label)
