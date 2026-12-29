# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
import re

from tests.vm.conftest import Installation


def test_a_restarted_service_does_not_end_the_updates(configured: Installation) -> None:
    before = configured.root_shell('pidof dockerd')
    # A running program whose file was replaced, as after an upgrade.
    configured.root_shell('cp -p /usr/bin/dockerd /tmp/dockerd && mv /tmp/dockerd /usr/bin/dockerd')

    for _night in range(2):
        configured.root_shell('nightly-update || true')

    assert configured.root_shell('pidof dockerd') != before
    log = configured.shell('cat /var/log/rpi/update.log')

    assert configured.shell('cat /var/lib/rpi/last-update').endswith(': ok\n'), log
    assert 'Another update is running' not in log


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
