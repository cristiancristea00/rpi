# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import ipaddress
import re

import pytest

from rpi.clock import TIME_SERVERS
from rpi.deploy.common import FILES
from rpi.resolver import CONTAINER_RESOLVER, render_corefile


def test_the_providers_are_asked_in_order_and_over_ipv6_first() -> None:
    general: Final[str] = render_corefile().partition('\n. {\n')[2].partition('\n}\n')[0]
    servers: Final[list[tuple[str, str]]] = re.findall(r'tls://([^% ]+)%(\S+)', general)
    expected: Final[list[str]] = [
        name for name in ('security.cloudflare-dns.com', 'dns.quad9.net', 'dns.google') for _address in range(4)
    ]

    assert [name for _address, name in servers] == expected
    # Two of each for every provider.
    assert [ipaddress.ip_address(address).version for address, _name in servers] == [6, 4] * 6


def test_only_the_time_servers_may_be_asked_for_in_the_clear() -> None:
    unencrypted: Final[dict[str, list[str]]] = {
        zones: [server for server in servers.split() if not server.startswith('tls://')]
        for zones, servers in re.findall(
            r'^(\S.*) \{\n(?:    .*\n)*?    forward \. ([^{\n]+)', render_corefile(), re.MULTILINE
        )
    }

    assert unencrypted.pop('ts.net') == ['100.100.100.100']
    assert unencrypted.pop('.') == []
    assert unencrypted == {' '.join(TIME_SERVERS): ['1.1.1.2', '9.9.9.9', '2606:4700:4700::1112']}


def test_no_list_is_too_long_for_coredns() -> None:
    lists: Final[list[str]] = re.findall(r'forward \. ([^{\n]+)', render_corefile())

    assert max(len(servers.split()) for servers in lists) <= 15


@pytest.mark.parametrize('name', ['etc/docker/daemon.json', 'etc/rpi/firewall.nft', 'usr/local/bin/ports'])
def test_containers_find_the_resolver(name: str) -> None:
    assert CONTAINER_RESOLVER in (FILES / name).read_text()
