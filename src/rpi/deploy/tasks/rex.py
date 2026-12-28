# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The Rex server."""

from typing import Final

from pyinfra.api import deploy

from rpi.deploy.common import install_file, install_text, run_service
from rpi.settings import UserSettings


__all__ = ['configure_rex']

_SERVICE: Final[str] = 'rex-personal'
_SCRIPT: Final[str] = f'/etc/init.d/{_SERVICE}'
_CONFIGURATION: Final[str] = f'/etc/conf.d/{_SERVICE}'


@deploy('Rex')
def configure_rex(user: UserSettings) -> None:
    """Keep a Rex server running as the user, for connections over SSH."""
    install_file(_SCRIPT, mode='755')
    install_text(_CONFIGURATION, f'rex_user="{user.name}"\n')
    run_service(_SERVICE, _SCRIPT, _CONFIGURATION)
