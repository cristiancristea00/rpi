# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""What pyinfra runs for every Raspberry Pi: all tasks, in the order in which they depend on each other."""

from typing import Final

from pyinfra import config, host
from pyinfra.context import ctx_state

from rpi.deploy.progress import ProgressLog
from rpi.deploy.tasks.boot import configure_boot
from rpi.deploy.tasks.bootloader import configure_bootloader
from rpi.deploy.tasks.docker import configure_docker
from rpi.deploy.tasks.firewall import configure_firewall
from rpi.deploy.tasks.kernel import configure_kernel
from rpi.deploy.tasks.memory import configure_memory
from rpi.deploy.tasks.network import configure_network
from rpi.deploy.tasks.packages import configure_packages
from rpi.deploy.tasks.power import configure_power_button
from rpi.deploy.tasks.resolver import configure_resolver, replace_broken_resolver
from rpi.deploy.tasks.rex import configure_rex
from rpi.deploy.tasks.shell import configure_shell
from rpi.deploy.tasks.ssh import configure_ssh
from rpi.deploy.tasks.system import configure_system
from rpi.deploy.tasks.tailscale import configure_tailscale, join_tailscale
from rpi.deploy.tasks.time import configure_time
from rpi.deploy.tasks.updates import configure_updates
from rpi.keychain import WIFI_PASSPHRASE, read_secret
from rpi.settings import HostSettings, Settings


config.SUDO = True
ProgressLog.register(ctx_state.get())

_SETTINGS: Final[Settings] = host.data.settings
_HOST: Final[HostSettings] = host.data.host_settings

replace_broken_resolver()
configure_packages(_HOST)
configure_system(_SETTINGS.site)
configure_boot(_HOST)
configure_kernel()
configure_memory()
# Before Docker and Tailscale, so that nothing they open is ever reachable without it.
configure_firewall(_HOST)
configure_network(
    _HOST,
    _SETTINGS.site,
    _SETTINGS.user,
    wifi_passphrase=read_secret(WIFI_PASSPHRASE) if _HOST.wifi else None,
)
configure_resolver()
configure_ssh(_SETTINGS.user)
configure_time(_HOST)
configure_docker()
configure_tailscale()
configure_rex(_SETTINGS.user)
configure_updates(_SETTINGS.kernel_nights_of(_HOST))
configure_power_button(_HOST.board)
configure_shell(_HOST, _SETTINGS.user, _SETTINGS.dotfiles)
join_tailscale(_HOST)
# Last, because a failure ends the run, and the Raspberry Pi works without this change.
configure_bootloader(_HOST)
