# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Nightly updates."""

from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.files import File
from pyinfra.operations import files, server

from rpi.deploy.common import install_file, install_text
from rpi.quoting import shell
from rpi.settings import HostSettings


__all__ = ['configure_updates']

# After the daily jobs of Alpine at 2:00 and its weekly ones at 3:00.
_SCHEDULE: Final[str] = '30 4 * * *'
# The banner and `rpi check` read the result of the last update here.
_LAST_UPDATE: Final[str] = '/var/lib/rpi/last-update'


@deploy('Updates')
def configure_updates(settings: HostSettings) -> None:
    """Update packages and containers every night, and the kernel every other night."""
    for script in ('compose-update', 'nightly-update', 'system-update'):
        install_file(f'/usr/local/sbin/{script}', mode='755')

    install_file('/etc/periodic/daily/trim-logs', mode='755')
    install_text('/etc/rpi/updates.conf', f'kernel_nights={settings.kernel_nights}\n')
    files.line(
        name='Schedule the updates',
        path='/etc/crontabs/root',
        line=r'^.*/usr/local/sbin/nightly-update.*$',
        replace=f'{_SCHEDULE} /usr/local/sbin/nightly-update',
        ensure_newline=True,
    )

    if not host.get_fact(File, path=_LAST_UPDATE):
        server.shell(
            name='Remember the time of the installation',
            commands=[
                shell(t'mkdir -p /var/lib/rpi && echo "$(date "+%Y.%m.%d %H:%M"): ok, no update yet" > {_LAST_UPDATE}')
            ],
        )
