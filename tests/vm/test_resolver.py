# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Iterator
from typing import Final

import json
import subprocess
import time

import pytest

from rpi.resolver import CONTAINER_RESOLVER, USES_RESOLVER, render_replacement
from tests.system import require_no_change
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
    assert observed.shell('cat /etc/resolv.conf') == USES_RESOLVER

    # A name that is not in the cache.
    observed.shell(f'getent hosts example-{time.time_ns()}.com || true; getent hosts alpinelinux.org')
    observed.root_shell(f'docker run --rm busybox nslookup example-{time.time_ns()}.com || true')

    # Tailscale is not connected here, so the question for a name in it must not leave the machine either.
    _look_up(observed, 'laptop.example.ts.net')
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

    assert configured.shell('cat /etc/resolv.conf') == USES_RESOLVER
    assert 'Name:' in _look_up(configured, 'alpinelinux.org')


@pytest.fixture(name='_broken')
def fixture_broken(configured: Installation) -> Iterator[None]:
    """Replaces CoreDNS as by a version that does not accept the configuration."""
    configured.root_shell(r"""
        cp -p /usr/bin/coredns /root/coredns
        printf '#!/bin/sh\nexit 1\n' > /root/broken
        chmod 755 /root/broken
        mv /root/broken /usr/bin/coredns
        rc-service coredns restart
    """)
    yield
    configured.root_shell('cp -p /root/coredns /root/repaired; mv /root/repaired /usr/bin/coredns')
    configured.rpi('apply')

    assert configured.shell('cat /etc/resolv.conf') == USES_RESOLVER


@pytest.mark.usefixtures('_broken')
def test_a_run_waits_for_a_resolver_that_is_slow(configured: Installation) -> None:
    # Later than the run comes to the resolver, and before it gives up.
    configured.root_shell("""
        (sleep 45; cp -p /root/coredns /root/late; mv /root/late /usr/bin/coredns) > /dev/null 2>&1 &
    """)
    output = configured.rpi('apply')

    assert 'Changed    Names: Wait until the resolver answers' in output
    assert 'without encryption' not in output
    assert configured.shell('cat /etc/resolv.conf') == USES_RESOLVER


@pytest.mark.usefixtures('_broken')
def test_a_resolver_that_stays_broken_is_reported(configured: Installation) -> None:
    with pytest.raises(subprocess.CalledProcessError) as error:
        configured.rpi('apply')

    # Because of the resolver, and not because of a mistake in the step itself.
    assert 'Traceback' not in error.value.stdout
    assert 'Failed: Names: Wait until the resolver answers' in error.value.stdout
    assert '[WARNING] [apply] Virtual machine (vm) looks names up without encryption' in error.value.stdout
    # So the next run can still install packages.
    assert configured.shell('cat /etc/resolv.conf') == render_replacement()
    assert configured.shell('getent hosts alpinelinux.org')


def test_a_run_without_the_internet_changes_nothing(configured: Installation) -> None:
    configured.root_shell("""
        nft 'add table inet offline; add chain inet offline output { type filter hook output priority 10; }'
        nft add rule inet offline output oifname != lo meta l4proto '{ tcp, udp }' th dport '{ 53, 853 }' drop
        rc-service coredns restart
    """)

    try:
        require_no_change(configured.rpi('apply'))
        assert configured.shell('cat /etc/resolv.conf') == USES_RESOLVER
    finally:
        configured.root_shell('nft delete table inet offline; rc-service coredns restart')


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
