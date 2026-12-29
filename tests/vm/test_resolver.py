# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Iterator
from typing import Final

import json
import time

import pytest

from rpi.resolver import CONTAINER_RESOLVER
from tests.vm.conftest import Installation


# The name with which Cloudflare tests its filter.
_MALWARE: Final[str] = 'malware.testcategory.com'
_NO_ADDRESS: Final[str] = 'Address: 0.0.0.0'
_CLOUDFLARE: Final[str] = '1.1.1.2, 1.0.0.2'
_CLOUDFLARE_IPV6: Final[str] = '2606:4700:4700::1112, 2606:4700:4700::1002'
_QUAD9: Final[str] = '9.9.9.9, 149.112.112.112'
_QUAD9_IPV6: Final[str] = '2620:fe::fe, 2620:fe::9'


@pytest.fixture(name='observed')
def fixture_observed(configured: Installation) -> Iterator[Installation]:
    """Counts the questions that leave the machine, in the clear and encrypted, and can lose those to some servers."""
    # chrony may ask for its servers in the clear.
    configured.root_shell("""
        rc-service chronyd stop
        nft -f - <<END
        table inet observed {
            set lost_ipv4 { type ipv4_addr; }
            set lost_ipv6 { type ipv6_addr; }
            counter clear {}
            counter encrypted {}
            chain output {
                type filter hook output priority 10;
                oifname "lo" accept
                meta l4proto { tcp, udp } th dport 53 counter name clear
                tcp dport 853 counter name encrypted
                ip daddr @lost_ipv4 drop
                ip6 daddr @lost_ipv6 drop
            }
        }
END
    """)
    yield configured
    configured.root_shell('nft delete table inet observed; rc-service coredns restart; rc-service chronyd start')


def _count(machine: Installation, counter: str) -> int:
    listing = json.loads(machine.root_shell(f'nft --json list counter inet observed {counter}'))

    return next(entry['counter']['packets'] for entry in listing['nftables'] if 'counter' in entry)


def _look_up(machine: Installation, name: str) -> str:
    # The program asks again after a while, like every one does.
    return machine.shell(f'nslookup -type=a {name} 127.0.0.1 || nslookup -type=a {name} 127.0.0.1 || true')


def _servers(machine: Installation) -> str:
    return machine.root_shell("ss -H -t -n state established '( dport = 853 )' | awk '{ print $4 }'")


def test_every_question_is_encrypted(observed: Installation) -> None:
    assert observed.shell('cat /etc/resolv.conf') == 'nameserver 127.0.0.1\n'

    # A name that is not in the cache.
    observed.shell(f'getent hosts example-{time.time_ns()}.com || true; getent hosts alpinelinux.org')
    observed.root_shell(f'docker run --rm busybox nslookup example-{time.time_ns()}.com || true')

    # Tailscale does not run here, so nobody may be asked for the names in it.
    assert 'Name:' not in _look_up(observed, 'laptop.example.ts.net')
    assert _count(observed, 'clear') == 0
    assert _count(observed, 'encrypted') > 0


def test_the_next_provider_is_asked_only_if_the_first_does_not_answer(observed: Installation) -> None:
    assert _NO_ADDRESS in _look_up(observed, _MALWARE)
    assert '9.9.9.9' not in _servers(observed)

    observed.root_shell(f"""
        nft add element inet observed lost_ipv4 '{{ {_CLOUDFLARE} }}'
        nft add element inet observed lost_ipv6 '{{ {_CLOUDFLARE_IPV6} }}'
        rc-service coredns restart
    """)
    began = time.monotonic()

    while 'Name:' not in (answer := _look_up(observed, 'alpinelinux.org')):
        assert time.monotonic() - began < 60, answer

    print(f'Quad9 answered after {time.monotonic() - began:.1f} s')
    assert any(address in _servers(observed) for address in ('9.9.9.9', '149.112.112.112', '2620:fe::'))

    observed.root_shell(f"""
        nft add element inet observed lost_ipv4 '{{ {_QUAD9} }}'
        nft add element inet observed lost_ipv6 '{{ {_QUAD9_IPV6} }}'
        rc-service coredns restart
    """)
    began = time.monotonic()

    while 'Name:' not in (answer := _look_up(observed, 'alpinelinux.org')):
        assert time.monotonic() - began < 60, answer

    print(f'Google answered after {time.monotonic() - began:.1f} s')

    # It goes back to the first one by itself.
    observed.root_shell('nft flush set inet observed lost_ipv4; nft flush set inet observed lost_ipv6')
    began = time.monotonic()

    while not any(address in _servers(observed) for address in ('1.1.1.2', '1.0.0.2', '2606:4700:')):
        assert time.monotonic() - began < 60
        # A name that is not in the cache.
        _look_up(observed, f'example-{time.time_ns()}.com')


def test_a_run_repairs_a_broken_resolver(configured: Installation) -> None:
    # As after an upgrade to a version that does not know an option any more. The old index makes apk ask for names.
    configured.root_shell("""
        sed -i 's/policy sequential/policy unknown/' /etc/coredns/Corefile
        rc-service coredns restart
        rm -f /var/cache/apk/APKINDEX.*
    """)
    assert 'Name:' not in _look_up(configured, 'alpinelinux.org')

    configured.rpi('apply')

    assert configured.shell('cat /etc/resolv.conf') == 'nameserver 127.0.0.1\n'
    assert 'Name:' in _look_up(configured, 'alpinelinux.org')


def test_containers_use_the_resolver_and_have_ipv6(configured: Installation) -> None:
    configured.root_shell('docker network create names')

    for network in ('bridge', 'names'):
        run = f'docker run --rm --network {network} busybox'

        assert 'Name:' in configured.root_shell(f'{run} nslookup alpinelinux.org')
        assert _NO_ADDRESS in configured.root_shell(f'{run} nslookup -type=a {_MALWARE}')
        assert 'scope global' in configured.root_shell(f'{run} ip -6 address show dev eth0')
        assert 'default' in configured.root_shell(f'{run} ip -6 route')

    assert CONTAINER_RESOLVER in configured.root_shell('docker run --rm busybox cat /etc/resolv.conf')
    configured.root_shell('docker network rm names')


def test_the_resolver_needs_little_memory(configured: Installation) -> None:
    kilobytes = int(configured.root_shell('awk \'/^VmRSS/ { print $2 }\' "/proc/$(pidof coredns)/status"'))
    print(f'CoreDNS uses {kilobytes // 1024} MB')

    assert kilobytes < 100 * 1024
    assert configured.shell('stat -c %U "/proc/$(pidof coredns)"').strip() == 'coredns'


def test_the_cable_comes_first_for_ipv6_too(configured: Installation) -> None:
    configured.restart()

    assert configured.shell('cat /proc/sys/net/ipv6/conf/eth0/ra_defrtr_metric').strip() == '100'
    assert 'metric 100' in configured.shell('ip -6 route show default dev eth0')
    # Also after the start, when the address for containers comes from the configuration of the interfaces.
    assert 'Name:' in configured.root_shell('docker run --rm busybox nslookup alpinelinux.org')
