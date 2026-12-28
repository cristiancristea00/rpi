# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The firewall of the host."""

from collections.abc import Iterable
from typing import Final

from pyinfra.api import deploy

from rpi.deploy.common import install_file, install_text, run_after_change, run_service
from rpi.settings import HostSettings


__all__ = ['configure_firewall', 'render_ports']

_SERVICE: Final[str] = 'host-firewall'
_SCRIPT: Final[str] = f'/etc/init.d/{_SERVICE}'
_RULES: Final[str] = '/etc/rpi/firewall.nft'
_PORTS: Final[str] = '/etc/rpi/container-ports.nft'


@deploy('Firewall')
def configure_firewall(settings: HostSettings) -> None:
    """Let the home network and Tailscale reach SSH and the listed container ports, and nobody anything else."""
    install_file(_RULES)
    install_text(_PORTS, render_ports(settings.container_ports))
    install_file(_SCRIPT, mode='755')
    # Without the files, because a restart of the firewall would restart Docker and every container with it.
    run_service(_SERVICE, runlevel='boot')
    # A mistake in the rules stops the run here, while the old rules still let the user in.
    run_after_change(
        'Check and load the rules',
        f'rc-service {_SERVICE} checkconfig && rc-service {_SERVICE} reload',
        *(_RULES, _PORTS, _SCRIPT),
    )


def render_ports(ports: Iterable[int]) -> str:
    """Return the nftables definition of the container ports that may be reached."""
    elements: Final[str] = ', '.join(str(port) for port in sorted(set(ports)))

    # nftables has no notation for an empty set, and port 0 cannot be connected to.
    return f'define container_ports = {{ {elements or 0} }}\n'
