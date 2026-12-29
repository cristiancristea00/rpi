# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import copy
import re

import pytest

from rpi.network import PassphraseError, render_interfaces, render_wpa_supplicant
from rpi.settings import HostSettings, WifiSettings


_WIFI: Final[WifiSettings] = WifiSettings(ssid='Café "5G"', country='RO', wpa3_only=False)


def test_the_cable_is_preferred_over_wifi(host: HostSettings) -> None:
    interfaces = render_interfaces(host, with_wifi=True)
    metrics = dict(re.findall(r'iface (\w+) inet dhcp\n    dhcp-hostname rpi5\n    metric (\d+)\n', interfaces))

    assert int(metrics['eth0']) < int(metrics['wlan0'])
    # The metric of an interface does not count for IPv6.
    assert dict(re.findall(r'net\.ipv6\.conf\.(\w+)\.ra_defrtr_metric=(\d+)', interfaces)) == metrics


def test_wifi_is_left_out_when_not_wanted(host: HostSettings) -> None:
    assert 'wlan0' not in render_interfaces(host, with_wifi=False)


def test_the_networks_fall_back_from_wpa3_to_wpa2() -> None:
    configuration = render_wpa_supplicant(_WIFI, passphrase='correct horse')
    networks = re.findall(r'key_mgmt=(.+)\n    ieee80211w=(\d)\n    priority=(\d)\n', configuration)

    assert networks == [('SAE', '2', '3'), ('SAE WPA-PSK', '1', '2'), ('WPA-PSK', '1', '1')]


def test_the_fallback_can_be_turned_off() -> None:
    configuration = render_wpa_supplicant(copy.replace(_WIFI, wpa3_only=True), passphrase='correct horse')

    assert re.findall(r'key_mgmt=(.+)', configuration) == ['SAE']


def test_special_characters_survive() -> None:
    configuration = render_wpa_supplicant(_WIFI, passphrase='a "quoted" word')

    assert configuration.count(f'ssid={'Café "5G"'.encode().hex()}\n') == 3
    assert configuration.count('psk="a "quoted" word"\n') == 3
    assert 'psk="number #1"' in render_wpa_supplicant(_WIFI, passphrase='number #1')


@pytest.mark.parametrize('passphrase', ['short', 'x' * 64, 'pässword', 'line\nbreak', 'password1"#x'])
def test_a_passphrase_wpa2_cannot_use_is_refused(passphrase: str) -> None:
    with pytest.raises(PassphraseError) as error:
        render_wpa_supplicant(_WIFI, passphrase=passphrase)

    assert passphrase not in str(error.value)
