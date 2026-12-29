# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The resolver, which looks up names for the Raspberry Pi and its containers."""

from collections.abc import Generator
from typing import Final

from pyinfra import host
from pyinfra.api import deploy, operation

from rpi.deploy.common import install_file, install_text, read, run_after_change, run_service
from rpi.network import INTERFACES_FILE
from rpi.quoting import shell
from rpi.resolver import CONTAINER_RESOLVER, HOST_RESOLVER, render_corefile, render_replacement


__all__ = ['configure_resolver', 'replace_broken_resolver']

_SERVICE_CONFIGURATION: Final[str] = '/etc/conf.d/coredns'
_CONFIGURATION: Final[str] = '/etc/coredns/Corefile'
_SYSTEM_CONFIGURATION: Final[str] = '/etc/resolv.conf'
_USES_RESOLVER: Final[str] = f'nameserver {HOST_RESOLVER}\n'


@deploy('Names')
def replace_broken_resolver() -> None:
    """If the resolver does not answer, look names up without it until `configure_resolver` has repaired it.

    This belongs at the start of a run, because the packages come from servers with names.
    """
    if f'{read(shell(t"cat {_SYSTEM_CONFIGURATION}"))}\n' == _USES_RESOLVER and not _answers():
        install_text(_SYSTEM_CONFIGURATION, render_replacement())


@deploy('Names')
def configure_resolver() -> None:
    """Look up names with encrypted questions to servers that block malware."""
    # The interfaces have it from the next start on.
    run_after_change(
        'Give the resolver an address for containers',
        t'ip address replace {CONTAINER_RESOLVER}/32 dev lo',
        INTERFACES_FILE,
    )
    install_file(_SERVICE_CONFIGURATION)
    install_text(_CONFIGURATION, render_corefile())
    run_service('coredns', _SERVICE_CONFIGURATION, _CONFIGURATION)
    # A mistake in its configuration does not show before, because OpenRC starts it again and again. If it does not
    # answer, the run ends here, and the system keeps what it uses.
    _wait_for_resolver(name='Wait until the resolver answers')
    install_text(_SYSTEM_CONFIGURATION, _USES_RESOLVER)


@operation()
def _wait_for_resolver() -> Generator[str]:
    if _answers():
        host.noop('the resolver answers')
    else:
        yield shell(t'timeout 60 sh -c \'until nslookup alpinelinux.org "$1"; do sleep 1; done\' - {HOST_RESOLVER}')


def _answers() -> bool:
    return read(shell(t'if nslookup alpinelinux.org {HOST_RESOLVER} > /dev/null 2>&1; then echo yes; fi')) == 'yes'
