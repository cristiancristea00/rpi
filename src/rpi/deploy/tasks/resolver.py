# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The resolver, which looks up names for the Raspberry Pi and its containers."""

from collections.abc import Generator
from typing import Final, final

import enum

from pyinfra import host
from pyinfra.api import deploy, operation

from rpi.deploy.common import install_file, install_text, read, run_after_change, run_service
from rpi.network import INTERFACES_FILE
from rpi.quoting import shell
from rpi.resolver import (
    CONTAINER_RESOLVER,
    HOST_RESOLVER,
    REPLACEMENTS,
    SYSTEM_CONFIGURATION,
    USES_RESOLVER,
    render_corefile,
    render_replacement,
)


__all__ = ['configure_resolver', 'replace_broken_resolver']

_SERVICE_CONFIGURATION: Final[str] = '/etc/conf.d/coredns'
_CONFIGURATION: Final[str] = '/etc/coredns/Corefile'
# Any name that exists.
_NAME: Final[str] = 'alpinelinux.org'


@final
class _State(enum.StrEnum):
    """Whether names can be looked up."""

    Works = 'works'
    # The resolver does not find a name that others find.
    Broken = 'broken'
    # Nobody finds it, so the resolver may be right.
    Offline = 'offline'


@deploy('Names')
def replace_broken_resolver() -> None:
    """If the resolver is broken, look names up in the clear until `configure_resolver` has repaired it.

    This belongs at the start of a run, because the packages come from servers with names.
    """
    if _uses_resolver() and _find_state() is _State.Broken:
        install_text(SYSTEM_CONFIGURATION, render_replacement())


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
    # A mistake in its configuration does not show before, because OpenRC starts it again and again. If it is broken,
    # the run ends here, and the system keeps the servers that it uses.
    _wait_for_resolver(name='Wait until the resolver answers')
    install_text(SYSTEM_CONFIGURATION, USES_RESOLVER)


@operation()
def _wait_for_resolver() -> Generator[str]:
    match _find_state():
        case _State.Works:
            host.noop('the resolver answers')
        case _State.Offline if _uses_resolver():
            host.noop('no server can be reached')
        case _:
            yield shell(t'timeout 60 sh -c \'until nslookup "$1" "$2"; do sleep 1; done\' - {_NAME} {HOST_RESOLVER}')


def _uses_resolver() -> bool:
    return f'{read(shell(t"cat {SYSTEM_CONFIGURATION}"))}\n' == USES_RESOLVER


def _find_state() -> _State:
    # A single question may be lost, or come just after the resolver was started.
    return _State(
        read(
            shell(
                t'found() {{ nslookup {_NAME} "$1" > /dev/null 2>&1; }}; '
                t'if found {HOST_RESOLVER} || {{ sleep 3; found {HOST_RESOLVER}; }}; then echo {_State.Works}; '
                t'elif found {REPLACEMENTS[0]} || found {REPLACEMENTS[1]}; then echo {_State.Broken}; '
                t'else echo {_State.Offline}; fi'
            )
        )
    )
