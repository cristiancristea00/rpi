# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import dataclasses

import pytest

from rpi.remote import RemoteError
from tests.vm.conftest import Installation
from tests.vm.machine import NVME


# Its partitions have other names than those of an SD card or a USB drive.
DISK: Final[str] = NVME


def test_the_system_runs_from_the_drive(installation: Installation) -> None:
    assert installation.shell('awk \'$2 == "/" { print $3 }\' /proc/mounts').strip() == 'ext4'


def test_sudo_asks_for_the_password(installation: Installation) -> None:
    assert installation.root_shell('id -u').strip() == '0'

    with pytest.raises(RemoteError):
        installation.shell('sudo -n true')


def test_root_cannot_log_in(installation: Installation) -> None:
    root = dataclasses.replace(installation.connection, user='root')

    assert 'Permission denied' in (root.find_problem() or '')
    assert installation.root_shell('grep ^root: /etc/shadow').startswith('root:!')


def test_only_keys_are_accepted(installation: Installation) -> None:
    settings = installation.root_shell('sshd -T').lower().splitlines()

    assert 'passwordauthentication no' in settings
    assert 'kbdinteractiveauthentication no' in settings
    assert 'permitrootlogin no' in settings
    assert 'authenticationmethods publickey' in settings


def test_nothing_of_the_installer_is_left(installation: Installation) -> None:
    listing = installation.root_shell('ls -A /root /root/.ssh /etc/apk/protected_paths.d 2>/dev/null || true')

    assert 'authorized_keys' not in listing
    assert 'lbu.list' not in listing
