# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the network configuration files that the installer and the installed system share."""

from collections.abc import Sequence
from typing import Final, final

import re

from rpi.errors import RpiError
from rpi.resolver import CONTAINER_RESOLVER
from rpi.settings import HostSettings, WifiSettings


__all__ = [
    'ETHERNET',
    'INTERFACES_FILE',
    'WIRELESS',
    'PassphraseError',
    'render_interfaces',
    'render_wpa_supplicant',
    'render_wpa_supplicant_service',
    'require_passphrase',
]

INTERFACES_FILE: Final[str] = '/etc/network/interfaces'

# Alpine keeps the kernel's own names, because it does not install eudev's renaming rules.
ETHERNET: Final[str] = 'eth0'
WIRELESS: Final[str] = 'wlan0'

# The route with the lower metric wins, so the cable is preferred while both are connected.
_ETHERNET_METRIC: Final[int] = 100
_WIRELESS_METRIC: Final[int] = 600

# The driver loads its firmware in the background, so the interface may appear only after the start has come this far.
_WAIT_FOR_WIRELESS: Final[str] = f"timeout 20 sh -c 'until [ -e /sys/class/net/{WIRELESS} ]; do sleep 1; done'"

# IEEE 802.11 limits a WPA2 passphrase to these, and the fallback needs the same passphrase to work with WPA2.
_PASSPHRASE: Final[re.Pattern[str]] = re.compile(r'[\x20-\x7e]{8,63}')


@final
class PassphraseError(RpiError):
    """The wireless passphrase cannot be used with WPA2 and WPA3."""


def render_interfaces(host: HostSettings, *, with_wifi: bool) -> str:
    """Return `/etc/network/interfaces` for `host`, which gets its addresses from the router."""
    stanzas: Final[list[str]] = [
        f'auto lo\niface lo inet loopback\n    address {CONTAINER_RESOLVER}/32\n',
        _render_dhcp(host, ETHERNET, _ETHERNET_METRIC),
    ]

    if with_wifi:
        stanzas.append(_render_dhcp(host, WIRELESS, _WIRELESS_METRIC, before=(_WAIT_FOR_WIRELESS,)))

    return '\n'.join(stanzas)


def require_passphrase(passphrase: str) -> None:
    """Check that WPA2, WPA3, and wpa_supplicant can all use `passphrase`.

    Raises:
        PassphraseError: It is not 8 to 63 printable ASCII characters, or has a combination of them that cannot be
            written.
    """
    if _PASSPHRASE.fullmatch(passphrase) is None:
        message = 'The Wi-Fi passphrase must be 8 to 63 printable ASCII characters'
        raise PassphraseError(message)

    # wpa_supplicant takes a # for the start of a comment unless the quotes before it are paired.
    if '"' in passphrase and '#' in passphrase:
        message = 'The Wi-Fi passphrase must not have both a " and a #, which wpa_supplicant cannot read'
        raise PassphraseError(message)


def render_wpa_supplicant(wifi: WifiSettings, *, passphrase: str) -> str:
    """Return a wpa_supplicant configuration that tries WPA3, then WPA3 or WPA2, then WPA2, or only WPA3.

    Raises:
        PassphraseError: The passphrase cannot be used.
    """
    require_passphrase(passphrase)
    header: Final[str] = (
        # The service has no right to give its socket to a group that it is not in itself.
        'ctrl_interface=DIR=/run/wpa_supplicant GROUP=wpa_supplicant\n'
        'update_config=0\n'
        f'country={wifi.country}\n'
        'p2p_disabled=1\n'
        '# Accept both ways of deriving the WPA3 key; the default refuses routers that require the newer one.\n'
        'sae_pwe=2\n'
    )
    # The value of ieee80211w is 2 where management frames must be protected, as WPA3 demands, and 1 where they may be.
    networks: Final[list[str]] = [
        _render_network(wifi, passphrase, priority=3, key_management='SAE', frame_protection=2)
    ]

    # With these, a fake access point can ask for WPA2 and guess the passphrase from the answer.
    if not wifi.wpa3_only:
        networks.extend(
            (
                _render_network(wifi, passphrase, priority=2, key_management='SAE WPA-PSK', frame_protection=1),
                _render_network(wifi, passphrase, priority=1, key_management='WPA-PSK', frame_protection=1),
            )
        )

    return '\n'.join((header, *networks))


def render_wpa_supplicant_service(*, user: str) -> str:
    """Return `/etc/conf.d/wpa_supplicant`, which runs the service as the account `user`."""
    return (
        f'command_user="{user}:{user}"\n'
        '# Named here, because the service would otherwise give up if it starts before the interface exists.\n'
        f'wpa_supplicant_if="{WIRELESS}"\n'
        'respawn_delay=2\n'
        'respawn_max=0\n'
        '# Into the system log. Without this, nothing tells why a connection fails.\n'
        'wpa_supplicant_args="-s"\n'
    )


def _render_dhcp(host: HostSettings, interface: str, metric: int, *, before: Sequence[str] = ()) -> str:
    # The router learns the host name from the request, so the Raspberry Pi can be reached by name.
    parameters: Final[Sequence[str]] = (
        # Docker can turn on forwarding. After that, Linux listens to the router over IPv6 only with the value 2.
        f'net.ipv6.conf.{interface}.accept_ra=2',
        # `metric` counts for IPv4 only.
        f'net.ipv6.conf.{interface}.ra_defrtr_metric={metric}',
        # The other interface takes over when a cable is unplugged. Linux would go on sending into the unplugged one.
        f'net.ipv4.conf.{interface}.ignore_routes_with_linkdown=1',
        f'net.ipv6.conf.{interface}.ignore_routes_with_linkdown=1',
        # Accept packets that arrive on another interface than answers would leave from. Alpine's strict check still
        # finds the route of the unplugged cable, and drops everything that arrives over the other interface.
        f'net.ipv4.conf.{interface}.rp_filter=2',
    )
    commands: Final[Sequence[str]] = (*before, f'sysctl -q -w {" ".join(parameters)}')

    return (
        f'auto {interface}\niface {interface} inet dhcp\n    dhcp-hostname {host.name}\n    metric {metric}\n'
        # Into the system log, which then tells why an interface has no address.
        '    udhcpc-opts -S\n'
    ) + ''.join(f'    pre-up {command}\n' for command in commands)


def _render_network(
    wifi: WifiSettings, passphrase: str, *, priority: int, key_management: str, frame_protection: int
) -> str:
    # The name is written as hexadecimal, because wpa_supplicant has no escapes for quotes in a quoted string. The
    # passphrase needs none: it ends at the last quote on the line.
    return (
        'network={\n'
        f'    ssid={wifi.ssid.encode().hex()}\n'
        f'    psk="{passphrase}"\n'
        f'    key_mgmt={key_management}\n'
        f'    ieee80211w={frame_protection}\n'
        f'    priority={priority}\n'
        '}\n'
    )
