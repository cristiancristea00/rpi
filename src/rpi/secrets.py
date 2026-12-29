# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Asks for the passwords and keys, and stores them in the macOS Keychain."""

from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass
from typing import Final, final

import contextlib
import copy
import functools
import getpass
import logging
import os
import sys

from rpi.errors import RpiError
from rpi.installer import user_connection
from rpi.keychain import (
    WIFI_PASSPHRASE,
    KeychainItem,
    read_stored_secret,
    store_secret,
    tailscale_key,
    user_password,
)
from rpi.network import require_passphrase
from rpi.remote import Connection, RemoteError, load_script, log_variables
from rpi.settings import HostSettings, Settings, WifiSettings


__all__ = ['SecretError', 'change_password', 'enter_secrets']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# https://tailscale.com/docs/reference/key-prefixes. Those for its programming interface begin differently.
_AUTH_KEY_PREFIX: Final[str] = 'tskey-auth-'
# Before each machine had a password of its own, all had this one. An installed machine may still have it.
_SHARED_PASSWORD: Final[KeychainItem] = KeychainItem(
    account='user-password', description='the old password for all Raspberry Pis'
)


@final
class SecretError(RpiError):
    """A secret cannot be used, or cannot be asked for."""


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class _Question:
    """How to ask for a secret."""

    item: Final[KeychainItem]
    # What stands before the cursor. It is short, because a line that wraps is drawn wrongly after a correction.
    name: Final[str]
    # Raises an `RpiError` for a value that cannot work, without repeating it.
    check: Final[Callable[[str], None]]
    # What follows the description where the secret is asked for the first time.
    purpose: Final[str] = ''
    # When a new value counts.
    effect: Final[str] = ''
    # Typed by hand and shown as stars, so it is asked for twice.
    is_typed: Final[bool] = True
    is_optional: Final[bool] = False


def enter_secrets(settings: Settings, hosts: Sequence[HostSettings], *, with_wifi: bool) -> None:
    """Ask for the secrets of `hosts`. A stored one stays if the user only presses Enter.

    Args:
        settings: The project's settings.
        hosts: The Raspberry Pis whose password and Tailscale key to ask for.
        with_wifi: Whether to ask for the passphrase of the Wi-Fi as well, which all of them share.

    Raises:
        SecretError: There is no terminal to ask at, or a password could not be changed on a machine.
        RemoteError: The connection to a machine was lost.
        KeychainError: The Keychain refused access to a secret, or did not store one.
    """
    if not sys.stdin.isatty():
        message: Final[str] = 'Entering secrets needs a terminal'
        raise SecretError(message)

    if with_wifi and settings.site.wifi is not None:
        _enter(_ask_for_passphrase(settings.site.wifi), store=_store)

    for host in hosts:
        _enter(_ask_for_password(host), store=functools.partial(_store_password, settings, host))
        _enter(_ask_for_key(host), store=_store)


def change_password(connection: Connection, *, current: str, new: str) -> None:
    """Change the password of the user on the machine from `current` to `new`, and prove that it works.

    Raises:
        RemoteError: The connection was lost, after which either may count, or the new password does not work. Then
            `current` still counts.
    """
    connection.run_as_root(
        load_script('password.sh'),
        {**log_variables('password'), 'user_name': connection.user, 'new_password': new},
        sudo_password=current,
    )


def _ask_for_passphrase(wifi: WifiSettings) -> _Question:
    return _Question(
        item=copy.replace(WIFI_PASSPHRASE, description=f'the passphrase of the Wi-Fi network "{wifi.ssid}"'),
        name='Wi-Fi passphrase',
        check=require_passphrase,
        effect='It counts from the next "rpi apply" on',
    )


def _ask_for_password(host: HostSettings) -> _Question:
    return _Question(
        item=user_password(host), name='password', check=lambda _password: None, purpose=', which sudo asks for'
    )


def _ask_for_key(host: HostSettings) -> _Question:
    return _Question(
        item=tailscale_key(host),
        name='Tailscale auth key',
        check=_require_auth_key,
        purpose=', or press Enter to go on without it',
        effect='It is used when the machine joins Tailscale',
        is_typed=False,
        is_optional=True,
    )


def _enter(question: _Question, *, store: Callable[[KeychainItem, str], bool]) -> None:
    item: Final[KeychainItem] = question.item
    is_stored: Final[bool] = read_stored_secret(item) is not None

    if os.environ.get(item.environment_variable):
        _LOGGER.warning('The variable %s is set, and counts instead of what you enter here', item.environment_variable)

    if is_stored:
        _LOGGER.info('%s is stored. Press Enter to keep it, or type a new one', _start_sentence(item.description))
    else:
        _LOGGER.info('Enter %s%s', item.description, question.purpose)

    secret: Final[str | None] = _ask(question, may_be_empty=is_stored or question.is_optional)

    if secret is not None and store(item, secret):
        _LOGGER.info('Stored %s%s', item.description, f'. {question.effect}' if question.effect else '')
    elif is_stored:
        _LOGGER.info('Kept %s', item.description)
    else:
        _LOGGER.warning('Went on without %s', item.description)


def _store(item: KeychainItem, secret: str) -> bool:
    store_secret(item, secret)

    return True


def _store_password(settings: Settings, host: HostSettings, item: KeychainItem, new: str) -> bool:
    """Store a password, after changing it on `host` if that is installed, and return whether it was stored.

    Raises:
        RemoteError: The connection was lost before anything was changed.
        SecretError: The change failed, or the machine has the new password and it could not be stored.
        KeychainError: The Keychain refused access to a password, or did not store the new one.
    """
    # The stored one may be for the next installation, while the machine still has the one that all had.
    known: Final[list[str]] = [
        password for password in map(read_stored_secret, (item, _SHARED_PASSWORD)) if password is not None
    ]
    connection: Final[Connection] = user_connection(settings, host)

    # Without recorded host keys, it was never installed. It gets the password with the installation.
    if not known or not connection.known_hosts.exists():
        return _store(item, new)

    _LOGGER.info('Looking whether %s is installed and needs the new password', host.label)
    problem: Final[str | None] = connection.find_problem() or _update_machine(host, item, connection, known, new)

    if problem is not None:
        _LOGGER.warning('The password on %s was not changed: %s', host.label, problem)
        _LOGGER.warning('It keeps its old password. If the new one is stored anyway, you have to remember the old one')

        return _wants_to_store_anyway() and _store(item, new)

    with _explaining_how_to_finish(host, item):
        return _store(item, new)


def _update_machine(
    host: HostSettings, item: KeychainItem, connection: Connection, known: Sequence[str], new: str
) -> str | None:
    """Give the machine the password `new`, and return None, or why it cannot be given.

    Raises:
        RemoteError: The connection was lost before anything was changed.
        SecretError: The change failed.
    """
    # It has it already if an earlier run was interrupted before the end.
    if connection.accepts_password(new):
        return None

    current: Final[str | None] = next(filter(connection.accepts_password, known), None)

    if current is None:
        return 'It accepts neither the new password nor a stored one'

    with _explaining_how_to_finish(host, item):
        try:
            change_password(connection, current=current, new=new)

            return None
        except RemoteError:
            if connection.find_problem() is not None or not connection.accepts_password(current):
                raise

    # The script puts the old one back if the new one does not work.
    message: Final[str] = f'{host.label} did not take the new password and keeps the old one'
    raise SecretError(message)


@contextlib.contextmanager
def _explaining_how_to_finish(host: HostSettings, item: KeychainItem) -> Generator[None]:
    """Add to an error or an interruption what to do if the machine has the new password already.

    Raises:
        SecretError: The error, with the advice.
        EOFError: The same interruption, after a line with the advice.
        KeyboardInterrupt: The same.
    """
    advice: Final[str] = (
        f'If {host.label} has the new password already, enter the same one again to finish: {item.command}'
    )

    try:
        yield
    except (RpiError, OSError) as error:
        message: Final[str] = f'{error}. {advice}'
        raise SecretError(message) from error
    except EOFError, KeyboardInterrupt:
        _LOGGER.warning('%s', advice)
        raise


def _wants_to_store_anyway() -> bool:
    answer: Final[str] = input('Store the new one for the next installation? [y/N]: ')

    return answer.strip().lower() in {'y', 'yes'}


def _ask(question: _Question, *, may_be_empty: bool) -> str | None:
    """Return what the user enters, or None for only Enter, and ask again until it can be used."""
    while True:
        # A pasted value may come with the spaces around it. In one that is typed, they may be meant.
        answer = _read_hidden(f'{_start_sentence(question.name)}: ')
        secret = answer if question.is_typed else answer.strip()

        if not secret and may_be_empty:
            return None

        try:
            _require_printable(secret)
            question.check(secret)
        except RpiError as error:
            _LOGGER.error('%s', error)
            continue

        if question.is_typed and _read_hidden(f'Repeat the {question.name}: ') != secret:
            _LOGGER.error('The two were not the same')
            continue

        return secret


def _read_hidden(prompt: str) -> str:
    return getpass.getpass(prompt, echo_char='*')


def _require_printable(secret: str) -> None:
    if not secret:
        message = 'This must not be empty'
        raise SecretError(message)

    # An arrow key, for example, leaves some that nobody sees.
    if not secret.isprintable():
        message = 'This has characters that cannot be printed, for example from an arrow key'
        raise SecretError(message)


def _require_auth_key(key: str) -> None:
    if not key.startswith(_AUTH_KEY_PREFIX):
        message: Final[str] = f'This is not an auth key, because it does not start with {_AUTH_KEY_PREFIX}'
        raise SecretError(message)


def _start_sentence(text: str) -> str:
    return text[:1].upper() + text[1:]
