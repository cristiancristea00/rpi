# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import final

import pytest

from rpi.deploy import common


@final
class _Host:
    """Stands in for the Raspberry Pi: answers every question the same way and keeps the questions."""

    def __init__(self) -> None:
        self.answer = ''
        self.questions: list[str] = []

    def get_fact(self, _fact: object, command: str) -> str:
        self.questions.append(command)

        return self.answer

    def noop(self, _reason: str) -> None:
        pass


@pytest.fixture(name='host')
def fixture_host(monkeypatch: pytest.MonkeyPatch) -> _Host:
    host = _Host()
    monkeypatch.setattr(common, 'host', host)

    return host


def test_the_checksum_covers_the_content_and_the_time_of_the_files(host: _Host) -> None:
    host.answer = 'abc\nabc'
    stamp = common._read_stamp('sshd', ['/etc/conf.d/sshd', "/etc/it's"])

    assert host.questions == [
        """{ sha256sum /etc/conf.d/sshd '/etc/it'"'"'s'; stat -c %Y /etc/conf.d/sshd '/etc/it'"'"'s'; } 2>&1 """
        """| sha256sum | cut -d " " -f 1; cat /var/lib/rpi/applied/sshd 2> /dev/null || true"""
    ]
    assert stamp.is_current
    assert stamp.command == 'install -d -m 700 /var/lib/rpi/applied && echo abc > /var/lib/rpi/applied/sshd'


def test_the_times_on_the_boot_partition_do_not_count(host: _Host) -> None:
    host.answer = 'abc'
    stamp = common._read_stamp('boot', ['/boot/config.txt', '/boot/cmdline.txt'])

    assert host.questions == [
        '{ sha256sum /boot/config.txt /boot/cmdline.txt; } 2>&1 '
        '| sha256sum | cut -d " " -f 1; cat /var/lib/rpi/applied/boot 2> /dev/null || true'
    ]
    assert not stamp.is_current


def test_a_command_without_files_is_always_in_effect(host: _Host) -> None:
    assert common._read_stamp('sshd', ()) == common._Stamp(is_current=True, command='true')
    assert not host.questions
