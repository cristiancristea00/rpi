# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable
from pathlib import Path
from typing import Final, final

import logging
import sys

import pytest

from rpi import secrets
from rpi.keychain import KeychainError, KeychainItem
from rpi.remote import Connection, RemoteError
from rpi.secrets import SecretError, enter_secrets
from rpi.settings import HostSettings, Settings


_KEY: Final[str] = 'tskey-auth-abcDEF1CNTRL-091234567890ABCDEF'


@final
class _World:
    """The Keychain, the user at the terminal, and an installed machine."""

    def __init__(self) -> None:
        self.stored: Final[dict[str, str]] = {}
        # What the user types, one entry for each question.
        self.typed: Final[list[str]] = []
        self.prompts: Final[list[str]] = []
        # The password on the machine, and why it cannot be reached.
        self.on_machine = 'old'
        self.problem: str | None = None
        self.is_keychain_broken = False
        # What happens instead of the end of a change, and whether the change has worked before that.
        self.failure: BaseException | None = None
        self.is_changed_before_failure = False

    def answer(self, prompt: str) -> str:
        self.prompts.append(prompt)

        return self.typed.pop(0)

    def store(self, item: KeychainItem, secret: str) -> None:
        if self.is_keychain_broken:
            message: Final[str] = f'The Keychain did not store {item.description}'
            raise KeychainError(message)

        self.stored[item.account] = secret

    def change(self, _connection: Connection, *, current: str, new: str) -> None:
        assert current == self.on_machine

        if self.failure is None or self.is_changed_before_failure:
            self.on_machine = new

        if self.failure is not None:
            raise self.failure


@pytest.fixture(name='world')
def fixture_world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> _World:
    world: Final[_World] = _World()
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: True, raising=False)
    monkeypatch.setattr(secrets, 'read_stored_secret', lambda item: world.stored.get(item.account))
    monkeypatch.setattr(secrets, 'store_secret', world.store)
    monkeypatch.setattr(secrets, 'change_password', world.change)
    monkeypatch.setattr(secrets, '_read_hidden', world.answer)
    monkeypatch.setattr('builtins.input', world.answer)
    monkeypatch.setattr('rpi.installer.host_state_directory', lambda name: tmp_path / name)
    monkeypatch.setattr(Connection, 'find_problem', lambda _connection: world.problem)
    monkeypatch.setattr(Connection, 'accepts_password', lambda _connection, password: password == world.on_machine)
    caplog.set_level(logging.INFO, logger='rpi')

    return world


@pytest.fixture(name='enter')
def fixture_enter(settings: Settings, host: HostSettings, world: _World) -> Callable[..., None]:
    def enter(*typed: str, with_wifi: bool = False) -> None:
        world.typed.extend(typed)
        enter_secrets(settings, [host], with_wifi=with_wifi)
        assert not world.typed

    return enter


@pytest.fixture(name='_installed')
def fixture_installed(tmp_path: Path) -> None:
    (tmp_path / 'rpi5').mkdir()
    (tmp_path / 'rpi5/known_hosts').touch()


def test_every_secret_is_asked_for_by_its_name(world: _World, enter: Callable[..., None]) -> None:
    enter('correct horse', 'correct horse', 'pässword', 'pässword', f' {_KEY} ', with_wifi=True)

    assert world.prompts == [
        'Wi-Fi passphrase: ',
        'Repeat the Wi-Fi passphrase: ',
        'Password: ',
        'Repeat the password: ',
        'Tailscale auth key: ',
    ]
    assert world.stored == {
        'wifi-passphrase': 'correct horse',
        'user-password/rpi5': 'pässword',
        'tailscale-key/rpi5': _KEY,
    }


def test_enter_keeps_what_is_stored(
    world: _World, enter: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    before: Final[dict[str, str]] = {
        'wifi-passphrase': 'correct horse',
        'user-password/rpi5': 'old',
        'tailscale-key/rpi5': _KEY,
    }
    world.stored.update(before)
    enter('', '', '', with_wifi=True)

    assert world.stored == before
    assert caplog.text.count('Press Enter to keep it') == caplog.text.count('Kept the ') == 3


def test_a_stored_secret_can_be_replaced(world: _World, enter: Callable[..., None]) -> None:
    world.stored.update({'user-password/rpi5': 'old', 'tailscale-key/rpi5': _KEY})
    enter('new', 'new', f'{_KEY}2')

    assert world.stored == {'user-password/rpi5': 'new', 'tailscale-key/rpi5': f'{_KEY}2'}


def test_only_the_key_can_be_left_out(
    world: _World, enter: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    enter('', 'new', 'new', '')

    assert world.stored == {'user-password/rpi5': 'new'}
    assert 'This must not be empty' in caplog.text
    assert 'Went on without the one-time Tailscale auth key' in caplog.text


@pytest.mark.parametrize(
    ('typed', 'reason'),
    [
        (('one', 'other'), 'The two were not the same'),
        (('with\x1b[Darrow',), 'characters that cannot be printed'),
    ],
)
def test_a_password_that_cannot_be_meant_is_asked_for_again(
    world: _World, enter: Callable[..., None], caplog: pytest.LogCaptureFixture, typed: tuple[str, ...], reason: str
) -> None:
    enter(*typed, 'new', 'new', '')

    assert world.stored == {'user-password/rpi5': 'new'}
    assert reason in caplog.text


def test_a_wrong_value_is_explained_but_not_repeated(
    world: _World, enter: Callable[..., None], caplog: pytest.LogCaptureFixture
) -> None:
    enter(
        'hunter2', 'correct horse', 'correct horse', 'Tr0ub4dor', 'Tr0ub4dor', 'tskey-api-hunter2', _KEY, with_wifi=True
    )

    assert world.stored['wifi-passphrase'] == 'correct horse'
    assert world.stored['tailscale-key/rpi5'] == _KEY
    assert '8 to 63' in caplog.text
    assert 'does not start with tskey-auth-' in caplog.text

    for secret in ('hunter2', 'correct horse', 'Tr0ub4dor', _KEY):
        assert secret not in caplog.text


def test_each_host_has_secrets_of_its_own(settings: Settings, world: _World) -> None:
    world.typed.extend(['five', 'five', _KEY, 'four', 'four', ''])
    enter_secrets(settings, settings.hosts, with_wifi=False)

    assert world.stored == {
        'user-password/rpi5': 'five',
        'tailscale-key/rpi5': _KEY,
        'user-password/rpi4': 'four',
    }


def test_an_interruption_keeps_what_was_entered_before(
    world: _World, enter: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(prompt: str) -> str:
        if prompt.startswith('Tailscale'):
            raise KeyboardInterrupt

        return world.answer(prompt)

    monkeypatch.setattr(secrets, '_read_hidden', interrupt)

    with pytest.raises(KeyboardInterrupt):
        enter('new', 'new')

    assert world.stored == {'user-password/rpi5': 'new'}


def test_without_a_terminal_nothing_is_asked(
    settings: Settings, world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: False, raising=False)

    with pytest.raises(SecretError, match='needs a terminal'):
        enter_secrets(settings, settings.hosts, with_wifi=True)

    assert not world.prompts


def test_a_variable_that_counts_instead_is_named(
    enter: Callable[..., None], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv('RPI_SECRET_USER_PASSWORD_RPI5', 'hunter2')
    enter('new', 'new', '')

    assert 'RPI_SECRET_USER_PASSWORD_RPI5 is set' in caplog.text
    assert 'hunter2' not in caplog.text


@pytest.mark.usefixtures('_installed')
@pytest.mark.parametrize('account', ['user-password/rpi5', 'user-password'])
def test_an_installed_machine_gets_the_new_password(world: _World, enter: Callable[..., None], account: str) -> None:
    # The second is the one that all machines shared.
    world.stored[account] = 'old'
    enter('new', 'new', '')

    assert world.on_machine == world.stored['user-password/rpi5'] == 'new'


@pytest.mark.usefixtures('_installed')
def test_a_change_that_was_interrupted_can_be_finished(world: _World, enter: Callable[..., None]) -> None:
    world.stored['user-password/rpi5'] = 'old'
    world.is_keychain_broken = True

    with pytest.raises(SecretError, match='enter the same one again to finish: uv run rpi secrets rpi5'):
        enter('new', 'new', '')

    assert world.on_machine == 'new'

    world.typed.clear()
    world.is_keychain_broken = False
    enter('new', 'new', '')

    assert world.stored['user-password/rpi5'] == 'new'


@pytest.mark.usefixtures('_installed')
def test_a_refused_change_stores_nothing(world: _World, enter: Callable[..., None]) -> None:
    world.stored['user-password/rpi5'] = 'old'
    world.failure = RemoteError('A script failed')

    with pytest.raises(SecretError, match=r'did not take the new password and keeps the old one'):
        enter('new', 'new')

    assert world.on_machine == world.stored['user-password/rpi5'] == 'old'


@pytest.mark.usefixtures('_installed')
@pytest.mark.parametrize('failure', [RemoteError('The connection was lost'), KeyboardInterrupt()])
def test_after_a_change_with_an_unknown_end_the_user_knows_what_to_do(
    world: _World, enter: Callable[..., None], caplog: pytest.LogCaptureFixture, failure: BaseException
) -> None:
    world.stored['user-password/rpi5'] = 'old'
    world.failure = failure
    world.is_changed_before_failure = True

    with pytest.raises((SecretError, KeyboardInterrupt)) as error:
        enter('new', 'new')

    assert 'enter the same one again to finish: uv run rpi secrets rpi5' in f'{error.value} {caplog.text}'
    assert world.stored['user-password/rpi5'] == 'old'

    world.failure = None
    enter('new', 'new', '')

    assert world.on_machine == world.stored['user-password/rpi5'] == 'new'


@pytest.mark.usefixtures('_installed')
def test_the_shared_password_is_tried_too(world: _World, enter: Callable[..., None]) -> None:
    # The first was only stored for an installation that did not happen.
    world.stored.update({'user-password/rpi5': 'for later', 'user-password': 'old'})
    enter('new', 'new', '')

    assert world.on_machine == world.stored['user-password/rpi5'] == 'new'


@pytest.mark.usefixtures('_installed')
@pytest.mark.parametrize('answer', ['y', '', 'n'])
@pytest.mark.parametrize('problem', ['Operation timed out', None])
def test_only_a_yes_stores_a_password_that_the_machine_does_not_have(
    world: _World,
    enter: Callable[..., None],
    caplog: pytest.LogCaptureFixture,
    answer: str,
    problem: str | None,
) -> None:
    world.stored['user-password/rpi5'] = 'old'
    world.problem = problem
    world.on_machine = 'another'
    enter('new', 'new', answer, '')

    assert world.on_machine == 'another'
    assert world.stored['user-password/rpi5'] == ('new' if answer == 'y' else 'old')
    assert (problem or 'It accepts neither') in caplog.text


def test_a_machine_that_was_never_installed_is_not_contacted(world: _World, enter: Callable[..., None]) -> None:
    world.stored['user-password'] = 'old'
    world.problem = 'this must not be asked for'
    enter('new', 'new', '')

    assert world.stored['user-password/rpi5'] == 'new'
