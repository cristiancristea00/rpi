# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import ipaddress
import re

import pytest

from rpi.deploy.common import FILES
from rpi.resolver import CONTAINER_RESOLVER, render_corefile


def test_the_providers_are_asked_in_order_and_over_ipv6_first() -> None:
    servers: Final[list[tuple[str, str]]] = re.findall(r'tls://([^% ]+)%(\S+)', render_corefile())
    expected: Final[list[str]] = [
        name for name in ('security.cloudflare-dns.com', 'dns.quad9.net', 'dns.google') for _address in range(4)
    ]

    assert [name for _address, name in servers] == expected
    # Two of each for every provider.
    assert [ipaddress.ip_address(address).version for address, _name in servers] == [6, 4] * 6
    # CoreDNS takes no more.
    assert len(servers) <= 15


def test_nothing_is_asked_in_the_clear() -> None:
    assert re.findall(r'^ +forward \S+ (?!tls://)(\S+)', render_corefile(), re.MULTILINE) == ['100.100.100.100']


@pytest.mark.parametrize('name', ['etc/docker/daemon.json', 'etc/rpi/firewall.nft', 'usr/local/bin/ports'])
def test_containers_find_the_resolver(name: str) -> None:
    assert CONTAINER_RESOLVER in (FILES / name).read_text()
