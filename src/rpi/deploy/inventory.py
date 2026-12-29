# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The inventory for pyinfra: the hosts of `hosts.toml`, with the secrets that their configuration needs."""

from typing import Final

import functools

from rpi.installer import user_connection
from rpi.keychain import read_secret, user_password
from rpi.log import configure_logging
from rpi.paths import HOSTS_FILE
from rpi.settings import HostSettings, Settings, load_settings


# This file runs in pyinfra's process, where the command line has not set up the log.
configure_logging()

_SETTINGS: Final[Settings] = load_settings(HOSTS_FILE)


def _host_data(host: HostSettings) -> dict[str, object]:
    return {
        'connection': user_connection(_SETTINGS, host),
        # Read only for a host that is connected, so that one without a password does not stop the others.
        'read_sudo_password': functools.partial(read_secret, user_password(host)),
        # What the lines about the operations start with.
        'label': _SETTINGS.short_label(host),
        'settings': _SETTINGS,
        'host_settings': host,
    }


# pyinfra takes every list in this file for a group of hosts.
raspberry_pis: list[tuple[str, dict[str, object]]] = [
    (f'@openssh/{host.name}', _host_data(host)) for host in _SETTINGS.hosts
]
