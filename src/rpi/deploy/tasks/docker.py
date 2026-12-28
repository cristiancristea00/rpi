# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Docker."""

from typing import Final

from pyinfra.api import deploy
from pyinfra.operations import files

from rpi.deploy.common import install_file, run_service


__all__ = ['configure_docker']

_CONFIGURATION: Final[str] = '/etc/docker/daemon.json'
_SERVICE_CONFIGURATION: Final[str] = '/etc/conf.d/docker'


@deploy('Docker')
def configure_docker() -> None:
    """Run Docker as root, with restricted containers and small logs."""
    install_file(_CONFIGURATION)
    install_file(_SERVICE_CONFIGURATION)
    # A container that may write below this directory can leave a program there that runs as root. The accounts of the
    # services must not reach it.
    files.directory(
        name='Create the directory for Compose projects', path='/srv/compose', user='root', group='wheel', mode='750'
    )
    run_service('docker', _CONFIGURATION, _SERVICE_CONFIGURATION)
