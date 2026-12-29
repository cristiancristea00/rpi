# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from typing import Final, final

from pyinfra.api import StringCommand
from pyinfra.api.config import Config
from pyinfra.api.inventory import Inventory
from pyinfra.api.state import State

import pytest

from rpi import algorithms
from rpi.deploy import connector as connector_module
from rpi.deploy.connector import OpenSshConnector
from rpi.remote import Connection


# Keeps the command for the Raspberry Pi and its input instead of sending them. The output is what `cat` would print.
_SSH: Final[tuple[str, ...]] = (
    '#!/bin/sh',
    '[ "$1" != -Q ] || exec echo ssh-ed25519',
    'for command; do :; done',
    'printf %s "$command" > "$SENT/command"',
    'cat > "$SENT/input"',
    'echo content',
)


@final
class _Sent:
    def __init__(self, directory: Path) -> None:
        self.directory: Final[Path] = directory

    @property
    def command(self) -> str:
        return (self.directory / 'command').read_text()

    @property
    def content(self) -> bytes:
        return (self.directory / 'input').read_bytes()


@pytest.fixture(name='sent')
def fixture_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Sent]:
    ssh = tmp_path / 'ssh'
    ssh.write_text(''.join(f'{line}\n' for line in _SSH))
    ssh.chmod(0o755)
    monkeypatch.setenv('PATH', str(tmp_path), prepend=':')
    monkeypatch.setenv('SENT', str(tmp_path))
    algorithms._query.cache_clear()
    yield _Sent(tmp_path)
    algorithms._query.cache_clear()


@pytest.fixture(name='connector')
def fixture_connector(sent: _Sent) -> Iterator[OpenSshConnector]:
    connection = Connection(
        host_name='rpi5',
        user='alice',
        address='127.0.0.1',
        port=1,
        known_hosts=sent.directory / 'known_hosts',
        identity_file=None,
    )
    inventory = Inventory(([('@openssh/rpi5', {'connection': connection, 'read_sudo_password': lambda: 'secret'})], {}))
    state = State(inventory, Config())

    connector = OpenSshConnector(state, inventory.get_host('rpi5'))
    connector.connect()
    yield connector
    connector.disconnect()


def test_a_command_runs_as_the_user(connector: OpenSshConnector, sent: _Sent) -> None:
    connector.run_shell_command(StringCommand("echo 'a b'"), _stdin='input')

    assert sent.command == """sh -c 'echo '"'"'a b'"'"''"""
    assert sent.content == b'input\n'


def test_a_command_of_root_gets_the_password_through_its_input(connector: OpenSshConnector, sent: _Sent) -> None:
    connector.run_shell_command(StringCommand('id'), _stdin='input', _sudo=True)

    assert sent.command == """sudo -k -S -p '' -u root sh -c 'sh -c id'"""
    assert sent.content == b'secret\ninput\n'


def test_sudo_is_not_used_for_the_user_itself(connector: OpenSshConnector, sent: _Sent) -> None:
    connector.run_shell_command(StringCommand('id'), _sudo=True, _sudo_user='alice')

    assert sent.command == 'sh -c id'
    assert sent.content == b''


def test_a_file_is_written_with_its_size(connector: OpenSshConnector, sent: _Sent) -> None:
    connector.put_file(BytesIO(b'two\nlines'), "/etc/it's $HOME")

    assert sent.command == f"""target='/etc/it'"'"'s $HOME'\nsize=9\n{connector_module._WRITE_FILE}"""
    assert sent.content == b'two\nlines'


def test_a_file_of_another_user_is_written_by_that_user(connector: OpenSshConnector, sent: _Sent) -> None:
    connector.put_file(BytesIO(b'text'), '/etc/motd', _sudo=True, _sudo_user='bob')

    assert sent.command.startswith("sudo -k -S -p '' -u bob sh -c 'target=/etc/motd\nsize=4\nset -eu\n")
    assert sent.content == b'secret\ntext'


def test_a_file_is_read(connector: OpenSshConnector, sent: _Sent) -> None:
    received = BytesIO()
    connector.get_file("/etc/it's", received)

    assert sent.command == """cat '/etc/it'"'"'s'"""
    assert received.getvalue() == b'content\n'

    connector.get_file('/etc/motd', received, _sudo=True)

    assert sent.command == "sudo -k -S -p '' -u root sh -c 'cat /etc/motd'"
    assert sent.content == b'secret\n'
