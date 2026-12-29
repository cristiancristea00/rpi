# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess

import pytest

from rpi.keychain import USER_PASSWORD, KeychainError, has_secret, read_secret, tailscale_key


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

    assert read_secret(USER_PASSWORD) == secret


def test_a_missing_secret_says_how_to_store_it(security: dict[str, object]) -> None:
    security['returncode'] = 44

    with pytest.raises(KeychainError, match='uv run rpi secrets'):
        read_secret(USER_PASSWORD)


def test_the_environment_replaces_the_keychain(monkeypatch: pytest.MonkeyPatch) -> None:
    def run(*_arguments: object, **_options: object) -> None:
        pytest.fail('a machine without a Keychain has no command for it')

    monkeypatch.setattr(subprocess, 'run', run)
    monkeypatch.setenv('RPI_SECRET_USER_PASSWORD', 'correct horse')
    monkeypatch.setenv('RPI_SECRET_TAILSCALE_KEY_RPI5', '')

    assert has_secret(USER_PASSWORD)
    assert read_secret(USER_PASSWORD) == 'correct horse'
    assert not has_secret(tailscale_key('rpi5'))


def test_an_error_does_not_repeat_the_output(security: dict[str, object]) -> None:
    security.update(returncode=51, stderr='password: "hunter2"')

    with pytest.raises(KeychainError) as error:
        read_secret(USER_PASSWORD)

    assert 'hunter2' not in str(error.value)
