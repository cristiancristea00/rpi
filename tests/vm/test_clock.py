# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import UTC, datetime

from tests.vm.conftest import Installation


def _wait_for_the_time(machine: Installation) -> None:
    machine.root_shell('chronyc waitsync 90 0 0 1')
    now = int(machine.shell('date +%s'))

    assert abs(now - datetime.now(tz=UTC).timestamp()) < 5


def _decides(machine: Installation) -> str:
    """Return the name of the server that sets the clock."""
    return machine.root_shell('chronyc -c -N sources | awk -F , \'$2 == "*" { print $3 }\'').strip()


def test_a_start_with_a_wrong_date_ends_with_the_right_one(configured: Installation) -> None:
    now = int(datetime.now(tz=UTC).timestamp())
    # No certificate of a server for names or for the time is valid then.
    configured.root_shell("""
        rc-service chronyd stop
        rc-service coredns stop
        rm -f /var/lib/chrony/*
        date -s '2020-01-01 00:00:00'
        rc-service coredns start
        rc-service chronyd start
    """)

    try:
        _wait_for_the_time(configured)
    except BaseException:
        # For the next test.
        configured.root_shell(f'date -s @{now}')
        raise

    # Those with which it has exchanged keys. Two have to agree, and one of others may be out of reach.
    signed = configured.root_shell('chronyc -c -N authdata | awk -F , \'$2 == "NTS" && $3 > 0 { print $1 }\'').split()
    assert len(signed) >= 2
    assert _decides(configured) in signed


def test_other_servers_decide_only_while_none_signs_the_time(configured: Installation) -> None:
    # Without the exchange of keys, no server can sign anything. The IPv6 of the virtual machine leads nowhere, and
    # chrony would need many minutes to find that out for servers that it asks once a minute.
    configured.root_shell("""
        sysctl -q -w net.ipv6.conf.eth0.disable_ipv6=1
        nft 'add table inet unsigned; add chain inet unsigned output { type filter hook output priority 10; }'
        nft add rule inet unsigned output tcp dport 4460 drop
        rc-service chronyd stop
        rm -f /var/lib/chrony/*.nts
        rc-service chronyd start
    """)

    try:
        # They are asked slowly on purpose, once a minute, and several answers are needed.
        configured.root_shell('chronyc waitsync 60 0 0 10')
        assert _decides(configured) in {'2.pool.ntp.org', 'time.nist.gov'}
    finally:
        configured.root_shell("""
            nft delete table inet unsigned
            sysctl -q -w net.ipv6.conf.eth0.disable_ipv6=0
            rc-service chronyd restart
        """)

    _wait_for_the_time(configured)
