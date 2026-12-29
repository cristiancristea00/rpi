# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The resolver, which looks up names for the Raspberry Pi and its containers."""

from typing import Final

from pyinfra.api import deploy
from pyinfra.operations import server

from rpi.deploy.common import install_file, install_text, read, run_after_change, run_service
from rpi.network import INTERFACES_FILE
from rpi.quoting import shell
from rpi.resolver import CONTAINER_RESOLVER, HOST_RESOLVER, render_corefile


__all__ = ['configure_resolver']

_SERVICE_CONFIGURATION: Final[str] = '/etc/conf.d/coredns'
_CONFIGURATION: Final[str] = '/etc/coredns/Corefile'
_SYSTEM_CONFIGURATION: Final[str] = '/etc/resolv.conf'


@deploy('Names')
def configure_resolver() -> None:
    """Look up names with encrypted questions to servers that block malware."""
    install_file('/etc/hosts')
    # The interfaces have it from the next start on.
    run_after_change(
        'Give the resolver an address for containers',
        t'ip address replace {CONTAINER_RESOLVER}/32 dev lo',
        INTERFACES_FILE,
    )
    install_file(_SERVICE_CONFIGURATION)
    install_text(_CONFIGURATION, render_corefile())
    run_service('coredns', _SERVICE_CONFIGURATION, _CONFIGURATION)

    # Only once it works, because without a resolver, the next run could not even install a package.
    system_configuration: Final[str] = f'nameserver {HOST_RESOLVER}\n'

    if f'{read(shell(t"cat {_SYSTEM_CONFIGURATION}"))}\n' != system_configuration:
        server.shell(
            name='Wait until the resolver answers',
            commands=[
                shell(t'timeout 60 sh -c \'until nslookup alpinelinux.org "$1"; do sleep 1; done\' - {HOST_RESOLVER}')
            ],
        )
        install_text(_SYSTEM_CONFIGURATION, system_configuration)
