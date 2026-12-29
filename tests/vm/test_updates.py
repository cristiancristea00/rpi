# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
import re

from tests.vm.conftest import Installation


def test_a_restarted_service_does_not_end_the_updates(configured: Installation) -> None:
    before = {program: configured.root_shell(f'pidof {program}') for program in ('coredns', 'dockerd')}

    # Running programs whose files were replaced, as after an upgrade.
    for program in before:
        configured.root_shell(f'cp -p /usr/bin/{program} /tmp/{program} && mv /tmp/{program} /usr/bin/{program}')

    for _night in range(2):
        configured.root_shell('nightly-update || true')

    for program, process in before.items():
        assert configured.root_shell(f'pidof {program}') != process

    log = configured.shell('cat /var/log/rpi/update.log')

    assert configured.shell('cat /var/lib/rpi/last-update').endswith(': ok\n'), log
    assert 'Another update is running' not in log


def test_the_kernel_waits_for_its_night(configured: Installation) -> None:
    log = configured.root_shell("""
        for nights in every even odd evne; do
            echo "kernel_nights=$nights" > /etc/rpi/updates.conf
            echo "Nights: $nights $(date +%-d)"
            system-update 2>&1 || echo 'It failed'
        done

        echo 'kernel_nights=every' > /etc/rpi/updates.conf
    """)
    runs = re.findall(r'^Nights: (\w+) (\d+)\n(.*?)(?=^Nights: |\Z)', log, re.DOTALL | re.MULTILINE)

    assert [nights for nights, _day, _lines in runs] == ['every', 'even', 'odd', 'evne']

    for nights, day, lines in runs:
        is_upgraded = nights == 'every' or nights == ('odd' if int(day) % 2 else 'even')

        assert ('The kernel may be upgraded tonight' in lines) is is_upgraded, log
        assert bool(re.search(r'Upgrading all packages but these: .*linux-virt', lines)) is not is_upgraded, log
        # A value that nobody wrote on purpose holds the kernel back, and does not go unnoticed.
        assert ('It failed' in lines) is ('unknown nights for the kernel: evne' in lines) is (nights == 'evne'), log


def test_the_server_of_rex_cannot_hold_back_the_updates(configured: Installation) -> None:
    configured.root_shell("""
        echo '127.0.0.1 pkgs.superlogical.com' >> /etc/hosts
        ! system-update 2> /tmp/update.log
        sed -i '/superlogical/d' /etc/hosts
    """)

    log = configured.shell('cat /tmp/update.log')

    assert 'Upgrading without the repositories that are out of reach' in log
    # What apk says at the end of an upgrade that worked.
    assert re.search(r'\] OK: .* packages$', log, re.MULTILINE), log


def test_the_power_button_wins_over_a_restart(configured: Installation) -> None:
    # With another name for the running kernel, it seems to have been replaced. The script of the button holds the lock.
    log = configured.root_shell(r"""
        mkdir /tmp/bin
        printf '#!/bin/sh\necho 0.0.0-virt\n' > /tmp/bin/uname
        chmod 755 /tmp/bin/uname
        PATH="/tmp/bin:$PATH" flock /run/rpi-shutdown.lock nightly-update || true
        rm -r /tmp/bin
        tail -n 1 /var/log/rpi/update.log
    """)

    assert 'The power button was pressed, so the system shuts down instead of restarting' in log
