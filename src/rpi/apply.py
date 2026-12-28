# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs pyinfra with this project's inventory and tasks."""

from collections.abc import Sequence
from importlib import resources
from typing import Final, final

import logging
import subprocess
import sys

from rpi.errors import RpiError
from rpi.installer import record_host_keys, user_connection
from rpi.paths import SSH_CONFIGURATION_FILE
from rpi.quoting import shell
from rpi.remote import Connection, RemoteError, render_ssh_configuration
from rpi.settings import HostSettings, Settings


__all__ = ['RESTART_MARKER', 'ApplyError', 'apply']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# Exists from a change that needs a restart until that restart, because /run is in memory.
RESTART_MARKER: Final[str] = '/run/rpi-restart-required'


@final
class ApplyError(RpiError):
    """pyinfra could not configure every host."""


def apply(settings: Settings, hosts: Sequence[HostSettings], *, dry_run: bool = False) -> None:
    """Configure `hosts`.

    Args:
        settings: The project's settings.
        hosts: The installed Raspberry Pis to configure.
        dry_run: Show what would change instead of changing it.

    Raises:
        ApplyError: Something failed on at least one host. pyinfra has printed what.
    """
    limit: Final[list[str]] = [argument for host in hosts for argument in ('--limit', host.name)]

    with resources.as_file(resources.files('rpi') / 'deploy') as directory:
        # In a process of its own, because pyinfra replaces parts of Python's standard library when it starts.
        result: Final[subprocess.CompletedProcess[bytes]] = subprocess.run(
            [
                # With --yes, pyinfra does not look for changes in advance, and a dry run would show nothing.
                *(sys.executable, '-m', 'pyinfra', '--dry' if dry_run else '--yes', *limit),
                *(str(directory / 'inventory.py'), str(directory / 'configure.py')),
            ],
            check=False,
            # pyinfra runs a config.py that it finds in the current directory.
            cwd=directory,
        )

    if not dry_run:
        for host in hosts:
            _finish(user_connection(settings, host), host)

        SSH_CONFIGURATION_FILE.write_text(
            render_ssh_configuration(user_connection(settings, host) for host in settings.hosts), encoding='utf-8'
        )

    if result.returncode != 0:
        message: Final[str] = f'pyinfra failed with exit code {result.returncode}'
        raise ApplyError(message)


def _finish(connection: Connection, host: HostSettings) -> None:
    try:
        # The run may have created a key of a stronger type.
        record_host_keys(host, connection.run('cat /etc/ssh/ssh_host_*_key.pub\n'))
        _report_restart(connection)
    except RemoteError:
        # pyinfra has failed for this one too, and has said why.
        _LOGGER.warning('The host keys of %s were not updated', host.name)


def _report_restart(connection: Connection) -> None:
    if connection.run(shell(t'[ ! -e {RESTART_MARKER} ] || echo yes\n')):
        _LOGGER.warning('%s uses its new boot settings only after a restart: sudo reboot', connection.host_name)
