# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Iterator
from pathlib import Path

import copy
import subprocess

import pytest

from rpi import algorithms
from rpi.algorithms import HostKeyType, preferred_key_exchange, supported_host_key_types
from rpi.remote import Connection, RemoteError, render_ssh_configuration


@pytest.fixture(name='connection')
def fixture_connection(tmp_path: Path) -> Connection:
    return Connection(
        host_name='rpi5',
        user='alice',
        address='127.0.0.1',
        port=1,
        known_hosts=tmp_path / 'known hosts',
        identity_file=None,
    )


@pytest.fixture(name='supported')
def fixture_supported(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    names: list[str] = []
    algorithms._query.cache_clear()
    monkeypatch.setattr(
        subprocess, 'run', lambda arguments, **_options: subprocess.CompletedProcess(arguments, 0, '\n'.join(names))
    )
    yield names
    algorithms._query.cache_clear()


def test_post_quantum_algorithms_come_first(supported: list[str]) -> None:
    supported += ['ecdh-sha2-nistp256', 'mlkem768x25519-sha256', 'ssh-ed25519', 'ssh-mldsa44-ed25519']

    assert preferred_key_exchange() == 'mlkem768x25519-sha256'
    assert supported_host_key_types() == (HostKeyType.MlDsa44Ed25519, HostKeyType.Ed25519)


def test_the_strongest_host_key_is_used_once_ssh_supports_it(supported: list[str]) -> None:
    supported += ['ssh-ed25519', 'ssh-mldsa44-ed25519', 'ssh-mldsa87-p384']

    assert supported_host_key_types()[0].file_name == 'ssh_host_mldsa87_p384_key'


def test_an_old_ssh_gets_the_backups(supported: list[str]) -> None:
    supported += ['ecdh-sha2-nistp256', 'ssh-ed25519']

    assert preferred_key_exchange() is None
    assert supported_host_key_types() == (HostKeyType.Ed25519,)


def test_only_recorded_host_keys_are_asked_for(connection: Connection, supported: list[str]) -> None:
    supported += ['ssh-ed25519', 'ssh-mldsa44-ed25519', 'ssh-mldsa87-p384']

    # Before anything is recorded, ssh itself refuses the connection.
    assert connection.options()['HostKeyAlgorithms'] == 'ssh-mldsa87-p384,ssh-mldsa44-ed25519,ssh-ed25519'

    # The Mac and the Raspberry Pi may both support a stronger type before its key is recorded.
    connection.known_hosts.write_text('rpi5 ssh-mldsa44-ed25519 AAAA\nrpi5 ssh-ed25519 AAAA\n')

    assert connection.options()['HostKeyAlgorithms'] == 'ssh-mldsa44-ed25519,ssh-ed25519'


def test_the_address_of_the_tool_wins_over_the_configuration_of_the_user(
    connection: Connection, tmp_path: Path
) -> None:
    file = tmp_path / 'ssh_config'
    file.write_text(render_ssh_configuration({'rpi5': connection}))
    moved = copy.replace(connection, address='rpi5')
    ssh, *arguments = moved.command('true')
    result = subprocess.run([ssh, '-G', '-F', str(file), *arguments], capture_output=True, check=True, text=True)

    assert 'hostname rpi5\n' in result.stdout


def test_a_path_may_have_any_character(connection: Connection, tmp_path: Path) -> None:
    strange = copy.replace(connection, known_hosts=tmp_path / "100% it's")
    ssh, *arguments = strange.command('true', control_path=tmp_path / 'a%b')
    result = subprocess.run([ssh, '-G', *arguments], capture_output=True, check=True, text=True)

    # -G shows some of the percent signs as they were written, which is twice.
    lines = result.stdout.replace('%%', '%').splitlines()

    assert f"userknownhostsfile {tmp_path}/100% it's" in lines
    assert f'controlpath {tmp_path}/a%b' in lines


def test_the_ssh_configuration_is_one_that_ssh_understands(connection: Connection, tmp_path: Path) -> None:
    connection.known_hosts.write_text('rpi5 ssh-ed25519 AAAA\n')
    file = tmp_path / 'ssh_config'
    file.write_text(render_ssh_configuration({'rpi5': connection}))
    result = subprocess.run(['ssh', '-G', '-F', str(file), 'rpi5'], capture_output=True, check=True, text=True)
    settings = dict(line.split(' ', maxsplit=1) for line in result.stdout.splitlines() if ' ' in line)

    assert settings['hostname'] == '127.0.0.1'
    assert settings['hostkeyalias'] == 'rpi5'
    assert settings['hostkeyalgorithms'] == 'ssh-ed25519'
    assert settings['userknownhostsfile'] == str(connection.known_hosts)


def test_a_pi_that_does_not_answer_is_an_error(connection: Connection) -> None:
    assert 'Connection refused' in (connection.find_problem() or '')

    with pytest.raises(RemoteError, match=r'Connecting to alice@127\.0\.0\.1 failed'):
        connection.run('true')


def test_wrong_host_keys_are_explained_without_the_advice_of_ssh(connection: Connection) -> None:
    error = (
        '@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n'
        'Add correct host key in /state/rpi5/known_hosts to get rid of this message.\n'
        'Host key verification failed.\n'
    )

    assert connection.explain(error) == f'The file {connection.known_hosts} has no host keys of rpi5'
    connection.known_hosts.touch()
    assert connection.explain(error) == f'The file {connection.known_hosts} has no host keys of rpi5'
    connection.known_hosts.write_text('rpi5 ssh-ed25519 AAAA\n')
    assert connection.explain(error) == 'What answers at 127.0.0.1 does not have the recorded host keys of rpi5'
    assert connection.explain('Connection refused\n') == 'Connection refused'


def test_variables_are_quoted_and_travel_with_the_script(
    connection: Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    def run(arguments: list[str], **options: str) -> subprocess.CompletedProcess[str]:
        if arguments[:2] == ['ssh', '-Q']:
            return subprocess.CompletedProcess(arguments, 0, 'ssh-ed25519')

        sent.append(options['input'])
        assert "it's" not in ' '.join(arguments)

        return subprocess.CompletedProcess(arguments, 0, 'output')

    monkeypatch.setattr(subprocess, 'run', run)

    assert connection.run('echo "$password"\n', {'password': "it's $HOME"}) == 'output'
    assert sent == ["password='it'\"'\"'s $HOME'\necho \"$password\"\n"]


def test_a_variable_name_cannot_be_a_command(connection: Connection) -> None:
    with pytest.raises(ValueError, match='not a name'):
        connection.run('', {'x; reboot #': '1'})
