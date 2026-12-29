# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import time

from rpi.network import render_interfaces
from rpi.settings import load_settings
from tests.system import require_no_change
from tests.vm.conftest import CABLE, SERVICES, Installation


def test_another_interface_takes_over_from_an_unplugged_cable(configured: Installation) -> None:
    # The second network card plays the wireless one. The machine cannot be reached while the cable is unplugged, so it
    # says on its console whether the internet can.
    interfaces = render_interfaces(
        load_settings(Path(configured.environment['RPI_HOSTS_FILE'])).hosts[0], with_wifi=True
    )
    configured.connection.run('cat > /tmp/interfaces <<END\n' + interfaces + 'END\n')
    configured.root_shell("""
        ip link set eth1 down
        ip link set eth1 name wlan0
        ifdown eth0; ifup -i /tmp/interfaces eth0
        ifup -i /tmp/interfaces wlan0
        (
            until [ "$(cat /sys/class/net/eth0/carrier)" = 0 ]; do sleep 1; done
            nc -w 20 1.1.1.1 443 < /dev/null && echo 'The internet answers' > /dev/console
        ) > /dev/null 2>&1 &
    """)
    configured.machine.connect_cable(CABLE, connected=False)
    deadline = time.monotonic() + 60

    while 'The internet answers' not in configured.machine.console.read_text(errors='replace'):
        assert time.monotonic() < deadline, 'the second interface did not take over'
        time.sleep(1)

    configured.machine.connect_cable(CABLE, connected=True)


def test_everything_comes_back_after_a_restart(configured: Installation) -> None:
    # Without the line that would collect the values for the banner every five minutes, the one for a start has to work.
    configured.root_shell("""
        cp -p /etc/crontabs/root /root/crontab
        sed -i '/^[*].5 .*collect-status$/d' /etc/crontabs/root
    """)

    try:
        configured.restart()
        configured.root_shell("timeout 90 sh -c 'until [ -e /run/rpi-status ]; do sleep 1; done'")
    finally:
        configured.root_shell('cp -p /root/crontab /etc/crontabs/root')

    configured.root_shell('chronyc waitsync 60 0 0 1')

    for service in SERVICES:
        configured.root_shell(f'rc-service {service} status')

    assert 'chain from_outside' in configured.root_shell('nft list table inet host')
    require_no_change(configured.rpi('apply'))
