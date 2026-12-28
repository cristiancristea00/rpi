# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the configuration of the SSH server, for the installer and for the installed system."""

from collections.abc import Iterable
from typing import Final

from rpi.algorithms import HostKeyType


__all__ = ['SSHD_CONFIGURATION_FILE', 'render_installed_configuration', 'render_installer_configuration']

# Alpine's own sshd_config reads this directory first, and the first value of a setting wins.
SSHD_CONFIGURATION_FILE: Final[str] = '/etc/ssh/sshd_config.d/10-rpi.conf'


def render_installer_configuration(host_key_types: Iterable[HostKeyType]) -> str:
    """Return the configuration under which the installation runs, as root."""
    return f'PermitRootLogin prohibit-password\nAuthenticationMethods publickey\n{_host_key_lines(host_key_types)}'


def render_installed_configuration(user_name: str) -> str:
    """Return the configuration of the installed system, which lets only `user_name` in, and only with a key.

    The algorithms are left to OpenSSH: it prefers post-quantum ones by itself, and a list here would age.
    """
    return (
        'PermitRootLogin no\n'
        f'AllowUsers {user_name}\n'
        'AuthenticationMethods publickey\n'
        'PasswordAuthentication no\n'
        'KbdInteractiveAuthentication no\n'
        'PrintMotd no\n'
        f'{_host_key_lines(HostKeyType)}'
    )


def _host_key_lines(host_key_types: Iterable[HostKeyType]) -> str:
    # The server skips a file that is missing or of a type it does not know, as long as one key remains.
    return ''.join(f'HostKey /etc/ssh/{key_type.file_name}\n' for key_type in host_key_types)
