# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Interfaces, name servers, and Wi-Fi."""

from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.files import Link
from pyinfra.facts.server import Command
from pyinfra.operations import files, server

from rpi.deploy.common import install_file, install_text, request_restart, run_after_change, run_service
from rpi.network import WIRELESS, render_interfaces, render_wpa_supplicant, render_wpa_supplicant_service
from rpi.quoting import shell
from rpi.settings import HostSettings, SiteSettings, UserSettings, WifiSettings


__all__ = ['configure_network']

# musl, Alpine's C library, asks at most three servers, and all of them at once.
_NAME_SERVERS: Final[tuple[str, ...]] = ('1.1.1.1', '8.8.8.8', '2606:4700:4700::1111')

_INTERFACES: Final[str] = '/etc/network/interfaces'
# The service, its account, and the group that may ask it for the state of the connection.
_WIFI_SERVICE: Final[str] = 'wpa_supplicant'
_WIFI_SERVICE_CONFIGURATION: Final[str] = f'/etc/conf.d/{_WIFI_SERVICE}'
_WIFI_CONFIGURATION: Final[str] = '/etc/wpa_supplicant/wpa_supplicant.conf'


@deploy('Network')
def configure_network(
    settings: HostSettings, site: SiteSettings, user: UserSettings, *, wifi_passphrase: str | None
) -> None:
    """Configure the interfaces for the next start; the running connection is left alone.

    Args:
        settings: The Raspberry Pi.
        site: The network it is in.
        user: The user, who may see the state of the Wi-Fi.
        wifi_passphrase: The passphrase of `site.wifi`, or None if the Raspberry Pi does not use Wi-Fi.
    """
    install_text(_INTERFACES, render_interfaces(settings, with_wifi=wifi_passphrase is not None))
    request_restart('Use the new interfaces', _INTERFACES)
    install_file('/etc/udhcpc/udhcpc.conf')
    install_text('/etc/resolv.conf', ''.join(f'nameserver {address}\n' for address in _NAME_SERVERS))

    if site.wifi is None or wifi_passphrase is None:
        _disable_wifi()
    else:
        _enable_wifi(site.wifi, user, passphrase=wifi_passphrase)


def _enable_wifi(wifi: WifiSettings, user: UserSettings, *, passphrase: str) -> None:
    install_text('/etc/modprobe.d/cfg80211.conf', f'options cfg80211 ieee80211_regdom={wifi.country}\n')

    if _WIFI_SERVICE not in (host.get_fact(Command, shell(t'id -nG {user.name}')) or '').split():
        server.shell(
            name='Let the user see the state of the Wi-Fi', commands=[shell(t'addgroup {user.name} {_WIFI_SERVICE}')]
        )

    install_text(_WIFI_SERVICE_CONFIGURATION, render_wpa_supplicant_service(user=_WIFI_SERVICE))
    # Only for the account of the service, because the group has the user in it, whose programs need no passphrase.
    install_text(
        _WIFI_CONFIGURATION, render_wpa_supplicant(wifi, passphrase=passphrase), owner=_WIFI_SERVICE, mode='600'
    )
    run_service(_WIFI_SERVICE, _WIFI_SERVICE_CONFIGURATION, _WIFI_CONFIGURATION, runlevel='boot')
    run_after_change(
        'Ask the router for a wireless address',
        # It fails if the interface is up already, and then it needs no new address.
        t'{{ ifup {WIRELESS} || true; }}',
        *(_WIFI_SERVICE_CONFIGURATION, _WIFI_CONFIGURATION),
    )


def _disable_wifi() -> None:
    # The service goes on until the restart, because this run may depend on it.
    if host.get_fact(Link, path=f'/etc/runlevels/boot/{_WIFI_SERVICE}'):
        server.shell(name='Do not start the Wi-Fi any more', commands=[shell(t'rc-update del {_WIFI_SERVICE} boot')])

    files.file(name='Delete the wireless passphrase', path=_WIFI_CONFIGURATION, present=False)
