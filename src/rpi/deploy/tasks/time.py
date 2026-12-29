# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The clock."""

from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.files import Link
from pyinfra.operations import server

from rpi.clock import render_chrony_configuration
from rpi.deploy.common import install_text, run_service
from rpi.quoting import shell
from rpi.settings import HostSettings


__all__ = ['configure_time']

_CONFIGURATION: Final[str] = '/etc/chrony/chrony.conf'


@deploy('Time')
def configure_time(settings: HostSettings) -> None:
    """Get the time from servers that prove who they are, and remember it while the power is off."""
    install_text(_CONFIGURATION, render_chrony_configuration())
    run_service('chronyd', _CONFIGURATION)

    # Both services set the clock when they start, from what was saved before, so the right time is saved first. Without
    # a battery, the clock of a Raspberry Pi 5 starts in 1970, and a Raspberry Pi 4 has none; there, the time of the
    # last shutdown is better.
    if settings.clock_battery:
        save_time: Final[str] = 'chronyc waitsync 60 1 0 1 > /dev/null && hwclock --utc --systohc'
        _replace_service('swclock', 'hwclock', save_time=save_time)
    else:
        _replace_service('hwclock', 'swclock', save_time='touch /var/lib/misc/openrc-shutdowntime')


def _replace_service(old: str, new: str, *, save_time: str) -> None:
    if not host.get_fact(Link, path=f'/etc/runlevels/boot/{new}'):
        server.shell(name='Save the time', commands=[save_time])

    run_service(new, runlevel='boot')

    # Only for the next start. Stopping it now would also stop what needs a clock: syslog, and with it crond.
    if host.get_fact(Link, path=f'/etc/runlevels/boot/{old}'):
        server.shell(name=f'Do not start {old} any more', commands=[shell(t'rc-update del {old} boot')])
