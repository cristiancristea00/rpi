# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The base system: time zone, consoles, file systems, and scheduled jobs."""

from typing import Final

from pyinfra.api import deploy
from pyinfra.operations import files

from rpi.deploy.common import install_file, install_text, request_restart, run_service
from rpi.settings import SiteSettings


__all__ = ['configure_system']

_SYSLOG_CONFIGURATION: Final[str] = '/etc/conf.d/syslog'


@deploy('Base system')
def configure_system(site: SiteSettings) -> None:
    """Set up what belongs to no other task."""
    files.link(
        name='Set the time zone', path='/etc/localtime', target=f'/usr/share/zoneinfo/{site.time_zone}', force=True
    )
    # One login prompt is enough for a monitor in an emergency. The other five would only use memory.
    files.replace(
        name='Keep one console',
        path='/etc/inittab',
        text=r'^(tty[2-6]::respawn:.*)$',
        replace=r'#\1',
        extended_regex=True,
    )
    # Without this, every read of a file is followed by a write, which wears out SD cards.
    files.replace(
        name='Do not record when files are read',
        path='/etc/fstab',
        text=r'(\s/\s+ext4\s+)rw,relatime(\s)',
        replace=r'\1rw,noatime\2',
        extended_regex=True,
    )
    files.line(
        name='Forget the drives a computer might have',
        path='/etc/fstab',
        line=r'^/dev/(cdrom|usbdisk)\s.*$',
        present=False,
        extended_regex=True,
    )
    request_restart('Use the new consoles and file systems', '/etc/inittab', '/etc/fstab')
    install_text('/etc/motd', '')
    files.directory(name='Create the directory for logs', path='/var/log/rpi', mode='755')

    # What the scripts share.
    for library in ('hardware', 'log'):
        install_file(f'/usr/local/lib/rpi/{library}.sh')

    install_file('/etc/periodic/weekly/fstrim', mode='755')

    for command in ('health', 'mem', 'ports'):
        install_file(f'/usr/local/bin/{command}', mode='755')

    # Before crond, which it stops and starts together with itself.
    install_file(_SYSLOG_CONFIGURATION)
    run_service('syslog', _SYSLOG_CONFIGURATION, runlevel='boot')
    # Every program reads the time zone only once.
    run_service('crond', '/etc/localtime')
