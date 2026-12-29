# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tailscale."""

from typing import Final

import json
import logging

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.server import Command
from pyinfra.operations import files, server

from rpi.deploy.common import install_file, run_service
from rpi.keychain import KeychainItem, has_secret, read_secret, tailscale_key
from rpi.quoting import shell
from rpi.settings import HostSettings


__all__ = ['configure_tailscale', 'join_tailscale']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
_KEY_FILE: Final[str] = '/run/rpi-tailscale-key'
_CONFIGURATION: Final[str] = '/etc/conf.d/tailscale'


@deploy('Tailscale')
def configure_tailscale() -> None:
    """Run Tailscale without root rights."""
    install_file(_CONFIGURATION)
    files.directory(
        name='Let Tailscale own its state', path='/var/lib/tailscale', user='tailscale', group='tailscale', mode='700'
    )
    run_service('tailscale', _CONFIGURATION)


@deploy('Tailscale network')
def join_tailscale(settings: HostSettings) -> None:
    """Join the Tailscale network if the Raspberry Pi is not in it yet.

    This belongs at the end of a run, because it fails with a key that was used before, for example after a new
    installation, and nothing after it would be configured.
    """
    if _is_joined():
        return

    item: Final[KeychainItem] = tailscale_key(settings)

    if not has_secret(item):
        _LOGGER.warning(
            '%s does not join Tailscale, because the Keychain does not have its key; run: %s',
            settings.label,
            item.command,
        )
        return

    server.shell(
        name='Join Tailscale',
        commands=[
            shell(
                t'umask 077; cat > {_KEY_FILE}; '
                t'tailscale up --auth-key=file:{_KEY_FILE} --accept-dns=false --hostname={settings.name} '
                t'--timeout=60s; status=$?; rm -f {_KEY_FILE}; exit $status'
            )
        ],
        _stdin=read_secret(item),
    )


def _is_joined() -> bool:
    # Empty before the first run has installed Tailscale.
    status: Final[str | None] = host.get_fact(Command, 'tailscale status --json --peers=false 2> /dev/null || true')

    return bool(status) and json.loads(status or '{}').get('BackendState') == 'Running'
