# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The SSH server."""

from collections.abc import Mapping
from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.files import File
from pyinfra.facts.server import Command
from pyinfra.operations import server

from rpi.algorithms import HostKeyType
from rpi.deploy.common import install_text, run_service
from rpi.quoting import shell
from rpi.settings import UserSettings
from rpi.ssh_server import SSHD_CONFIGURATION_FILE, render_installed_configuration


__all__ = ['configure_ssh']

_SERVICE_CONFIGURATION: Final[str] = '/etc/conf.d/sshd'


@deploy('SSH')
def configure_ssh(user: UserSettings) -> None:
    """Let only the user in, only with a key, and add the host keys that a newer OpenSSH supports."""
    server.user_authorized_keys(
        name='Allow the keys of the user',
        user=user.name,
        public_keys=list(user.authorized_keys),
        delete_keys=True,
        # Not as root, whom a link in the user's own directory could lead to any other file.
        _sudo_user=user.name,
    )
    install_text(_SERVICE_CONFIGURATION, 'sshd_disable_keygen="yes"\n')
    supported: Final[str | None] = host.get_fact(Command, 'ssh -Q HostKeyAlgorithms')

    key_files: Final[Mapping[HostKeyType, str]] = {
        key_type: f'/etc/ssh/{key_type.file_name}' for key_type in HostKeyType
    }

    for key_type, path in key_files.items():
        if key_type in (supported or '').split() and not host.get_fact(File, path=path):
            server.shell(
                name=f'Create the {key_type} host key',
                commands=[shell(t"ssh-keygen -q -t {key_type.generator_name} -N '' -f {path}")],
            )

    install_text(SSHD_CONFIGURATION_FILE, render_installed_configuration(user.name))
    run_service('sshd', _SERVICE_CONFIGURATION, SSHD_CONFIGURATION_FILE, *key_files.values())
