# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Looks at running Raspberry Pis without changing them."""

from typing import Final, final

import logging

from rpi.boot import kernel_options
from rpi.bootloader import cuts_power, describe_order, has_wanted_order
from rpi.errors import RpiError
from rpi.installer import user_connection
from rpi.remote import Connection, RemoteError, load_script, log_variables
from rpi.settings import Board, HostSettings, Settings
from rpi.tailscale import MACHINES_PAGE


__all__ = ['CheckError', 'check', 'measure']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


@final
class CheckError(RpiError):
    """A Raspberry Pi is not in the wanted state."""


def check(settings: Settings, host: HostSettings, *, sudo_password: str) -> None:
    """Check on the running system what the configuration should have achieved.

    Raises:
        CheckError: At least one check failed. The script has printed which.
        RemoteError: Logging in failed.
    """
    _LOGGER.info('Checking %s at %s', host.label, host.address)
    connection: Final[Connection] = _connect(settings, host)
    _LOGGER.info('%s is connected with %s', host.label, connection.key_exchange())

    # A virtual machine has no such bootloader.
    bootloader: Final[str] = (
        ''
        if host.board is Board.Virtual
        else connection.run_as_root(
            f'{load_script("bootloader.sh")}bootloader_configuration\n',
            log_variables('check'),
            sudo_password=sudo_password,
        )
    )

    try:
        connection.run_as_root(
            load_script('check.sh'),
            {
                **log_variables('check'),
                'board': host.board,
                'boot_order': describe_order(bootloader),
                'cuts_power': 'yes' if cuts_power(bootloader, host.board) else 'no',
                'has_boot_order': (
                    'yes' if host.board is Board.Virtual or has_wanted_order(bootloader, host.board) else 'no'
                ),
                'has_fan': 'no' if host.fan is None else 'yes',
                'has_power_button': 'yes' if host.board.has_power_button else 'no',
                'kernel_nights': settings.kernel_nights_of(host),
                'kernel_options': ' '.join(kernel_options(host.board)),
                'tailscale_address': host.tailscale_address or '',
                'tailscale_page': MACHINES_PAGE,
                'tailscale_tag': host.tailscale_tag,
                'uses_wifi': 'yes' if host.wifi else 'no',
                'wifi_address': host.wifi_address or '',
            },
            sudo_password=sudo_password,
        )
    except RemoteError as error:
        message: Final[str] = f'{host.label} is not in the wanted state'
        raise CheckError(message) from error

    _LOGGER.info('%s is in the wanted state', host.label)


def measure(settings: Settings, host: HostSettings, *, sudo_password: str) -> str:
    """Return a report of the memory that `host` uses.

    Raises:
        RemoteError: Logging in or the report failed.
    """
    _LOGGER.info('Measuring the memory of %s at %s', host.label, host.address)

    return _connect(settings, host).run_as_root('mem', sudo_password=sudo_password)


def _connect(settings: Settings, host: HostSettings) -> Connection:
    connection: Final[Connection] = user_connection(settings, host)

    # Asked first, because a script that cannot start lets ssh write its own advice to the terminal.
    if (problem := connection.find_problem()) is not None:
        message: Final[str] = f'{host.label} does not let {connection.user} in: {problem}'
        raise RemoteError(message)

    return connection
