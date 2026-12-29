# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeps the project's secrets in the macOS Keychain, through the `security` command that comes with macOS.

A secret reaches that command through its input, so it never appears in a command line, a file, or the shell's history.
"""

from dataclasses import dataclass
from typing import Final, final

import os
import re
import subprocess

from rpi.errors import RpiError
from rpi.settings import HostSettings


__all__ = [
    'WIFI_PASSPHRASE',
    'KeychainError',
    'KeychainItem',
    'has_secret',
    'read_secret',
    'read_stored_secret',
    'store_secret',
    'tailscale_key',
    'user_password',
]


@final
class KeychainError(RpiError):
    """A secret is not in the Keychain, or the Keychain refused access to it."""


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class KeychainItem:
    """One secret, by its account name in the Keychain and by the words that describe it to the user."""

    account: Final[str]
    description: Final[str]
    # What asks for it.
    command: Final[str] = 'uv run rpi secrets'

    @property
    def environment_variable(self) -> str:
        """The variable that replaces the stored secret."""
        return f'RPI_SECRET_{re.sub(r"[^a-z0-9]", "_", self.account).upper()}'


WIFI_PASSPHRASE: Final[KeychainItem] = KeychainItem(
    account='wifi-passphrase', description='the passphrase of your Wi-Fi network'
)

_SECURITY: Final[str] = '/usr/bin/security'
_SERVICE: Final[str] = 'rpi'
_ITEM_NOT_FOUND: Final[int] = 44
# In its interactive mode, `security` would take the rest of a longer line for another command.
_LONGEST_LINE: Final[int] = 4095

# `security` prints a secret in quotes, or, when it holds anything but plain characters, as hexadecimal bytes.
_HEXADECIMAL_SECRET: Final[re.Pattern[str]] = re.compile(r'^password: 0x(?P<bytes>[0-9A-F]+)', re.MULTILINE)
_QUOTED_SECRET: Final[re.Pattern[str]] = re.compile(r'^password: "(?P<text>.*)"$', re.MULTILINE)


def user_password(host: HostSettings) -> KeychainItem:
    """Return the item for the password of the user's account on `host`."""
    return KeychainItem(
        account=f'user-password/{host.name}',
        description=f'the password of your account on {host.label}',
        command=f'uv run rpi secrets {host.name}',
    )


def tailscale_key(host: HostSettings) -> KeychainItem:
    """Return the item for the one-time key with which `host` joins Tailscale."""
    return KeychainItem(
        account=f'tailscale-key/{host.name}',
        description=f'the one-time Tailscale auth key for {host.label}',
        command=f'uv run rpi secrets {host.name}',
    )


def read_secret(item: KeychainItem) -> str:
    """Return the secret for `item`.

    An environment variable such as `RPI_SECRET_WIFI_PASSPHRASE` takes precedence, for machines without a Keychain.

    Raises:
        KeychainError: The secret is not stored, is empty, or cannot be read.
    """
    secret: Final[str | None] = os.environ.get(item.environment_variable) or read_stored_secret(item)

    if secret is None:
        message: Final[str] = f'the Keychain does not have {item.description}; run: {item.command}'
        raise KeychainError(message)

    return secret


def read_stored_secret(item: KeychainItem) -> str | None:
    """Return the secret that the Keychain has for `item`, or None if it has none or an empty one.

    Raises:
        KeychainError: The Keychain refused access to it.
    """
    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        [_SECURITY, 'find-generic-password', '-s', _SERVICE, '-a', item.account, '-g'],
        capture_output=True,
        check=False,
        text=True,
    )

    if result.returncode == _ITEM_NOT_FOUND:
        return None

    if result.returncode != 0:
        # The output is left out, because it can hold the secret.
        message: Final[str] = (
            f'the Keychain did not give access to {item.description} (security exit code {result.returncode})'
        )
        raise KeychainError(message)

    return _parse_secret(result.stderr)


def has_secret(item: KeychainItem) -> bool:
    """Return whether there is a secret for `item`, without reading it from the Keychain.

    The environment variable takes precedence here too. An empty one says that there is no secret.
    """
    override: Final[str | None] = os.environ.get(item.environment_variable)

    if override is not None:
        return bool(override)

    result: Final[subprocess.CompletedProcess[bytes]] = subprocess.run(
        [_SECURITY, 'find-generic-password', '-s', _SERVICE, '-a', item.account], capture_output=True, check=False
    )

    return result.returncode == 0


def store_secret(item: KeychainItem, secret: str) -> None:
    """Store `secret` for `item`, replacing the one that is stored.

    Raises:
        KeychainError: The secret is too long, or the Keychain did not store it.
    """
    # In hexadecimal, so that no character needs a quote.
    line: Final[str] = f'add-generic-password -U -s {_SERVICE} -a {item.account} -X {secret.encode().hex()}\n'

    if len(line) > _LONGEST_LINE:
        message = f'the Keychain cannot store {item.description}, because it is too long'
        raise KeychainError(message)

    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        [_SECURITY, '-i'], capture_output=True, check=False, input=line, text=True
    )

    # The exit code is that of the last command that was read, which proves little.
    if result.returncode != 0 or read_stored_secret(item) != secret:
        message = f'the Keychain did not store {item.description}'
        raise KeychainError(message)


def _parse_secret(output: str) -> str | None:
    hexadecimal: Final[re.Match[str] | None] = _HEXADECIMAL_SECRET.search(output)

    if hexadecimal is not None:
        return bytes.fromhex(hexadecimal['bytes']).decode()

    quoted: Final[re.Match[str] | None] = _QUOTED_SECRET.search(output)

    return None if quoted is None else quoted['text']
