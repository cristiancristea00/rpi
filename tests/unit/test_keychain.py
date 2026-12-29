# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final, final

import subprocess

import pytest

from rpi.keychain import (
    WIFI_PASSPHRASE,
    KeychainError,
    KeychainItem,
    has_secret,
    read_secret,
    store_secret,
    tailscale_key,
    user_password,
)
from rpi.settings import HostSettings, Settings


@pytest.fixture(name='security')
def fixture_security(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    answer: dict[str, object] = {'returncode': 0, 'stderr': ''}

    def run(arguments: list[str], **_options: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            arguments, int(str(answer['returncode'])), stdout='', stderr=str(answer['stderr'])
        )

    monkeypatch.setattr(subprocess, 'run', run)

    return answer


@pytest.mark.parametrize(
    ('output', 'secret'),
    [
        ('password: "correct horse"\n', 'correct horse'),
        ('password: "0x12"\n', '0x12'),
        # What macOS prints for a"b\c and for cé.
        ('password: 0x6122625C63  "a"b\\134c"\n', 'a"b\\c'),
        ('password: 0x63C3A9  "c\\303\\251"\n', 'cé'),
    ],
)
def test_every_form_of_output_is_understood(security: dict[str, object], output: str, secret: str) -> None:
    security['stderr'] = output

    assert read_secret(WIFI_PASSPHRASE) == secret


def test_a_missing_secret_says_how_to_store_it(security: dict[str, object], host: HostSettings) -> None:
    security['returncode'] = 44

    with pytest.raises(KeychainError, match=r'uv run rpi secrets$'):
        read_secret(WIFI_PASSPHRASE)

    with pytest.raises(KeychainError, match=r'uv run rpi secrets rpi5$'):
        read_secret(user_password(host))


def test_the_environment_replaces_the_keychain(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    def run(*_arguments: object, **_options: object) -> None:
        pytest.fail('a machine without a Keychain has no command for it')

    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setenv('RPI_SECRET_USER_PASSWORD_RPI5', 'correct horse')
    monkeypatch.setenv('RPI_SECRET_USER_PASSWORD_RPI4', 'battery staple')
    monkeypatch.setenv('RPI_SECRET_TAILSCALE_KEY_RPI5', '')

    assert has_secret(user_password(settings.host('rpi5')))
    assert read_secret(user_password(settings.host('rpi5'))) == 'correct horse'
    assert read_secret(user_password(settings.host('rpi4'))) == 'battery staple'
    assert not has_secret(tailscale_key(settings.host('rpi5')))


def test_an_error_does_not_repeat_the_output(security: dict[str, object]) -> None:
    security.update(returncode=51, stderr='password: "hunter2"')

    with pytest.raises(KeychainError) as error:
        read_secret(WIFI_PASSPHRASE)

    assert 'hunter2' not in str(error.value)


@final
class _Security:
    """Stands in for the command `security`: keeps what it is told to store, unless it is `broken`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.commands: Final[list[tuple[str, ...]]] = []
        self.lines: Final[list[str]] = []
        self.is_broken = False
        monkeypatch.setattr(subprocess, 'run', self._run)

    def _run(self, arguments: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        self.commands.append(tuple(arguments))

        if arguments[1] == '-i':
            self.lines.append(str(options['input']))

            return subprocess.CompletedProcess(arguments, returncode=0, stdout='', stderr='')

        stored = '' if self.is_broken or not self.lines else self.lines[-1].split()[-1].upper()

        return subprocess.CompletedProcess(
            arguments, returncode=0 if stored else 44, stdout='', stderr=f'password: 0x{stored}  "…"\n'
        )


def test_a_secret_is_stored_without_appearing_in_a_command(monkeypatch: pytest.MonkeyPatch) -> None:
    security: Final[_Security] = _Security(monkeypatch)
    typed: Final[str] = r"""it's "a" \ pässword"""
    store_secret(WIFI_PASSPHRASE, typed)

    assert security.lines == [
        f'add-generic-password -U -s rpi -a wifi-passphrase -X {typed.encode().hex()}\n',
    ]
    assert not any(
        typed in argument or typed.encode().hex() in argument for command in security.commands for argument in command
    )


def test_a_secret_counts_as_stored_only_if_it_can_be_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    _Security(monkeypatch).is_broken = True

    with pytest.raises(KeychainError, match='did not store') as error:
        store_secret(WIFI_PASSPHRASE, 'hunter2')

    assert 'hunter2' not in str(error.value)


def test_a_line_that_security_would_split_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    security: Final[_Security] = _Security(monkeypatch)

    with pytest.raises(KeychainError, match='too long'):
        store_secret(KeychainItem(account='test', description='the test'), 'x' * 2030)

    assert not security.lines
