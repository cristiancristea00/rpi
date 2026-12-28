# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Keeps the project's secrets in the macOS Keychain, through the `security` command that comes with macOS.

Secrets are typed into `security` itself, so they never appear in a command line, a file, or the shell's history.
"""

from dataclasses import dataclass
from typing import Final, final

import os
import re
import subprocess

from rpi.errors import RpiError


__all__ = [
    'USER_PASSWORD',
    'WIFI_PASSPHRASE',
    'KeychainError',
    'KeychainItem',
    'has_secret',
    'read_secret',
    'store_secret',
    'tailscale_key',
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

    @property
    def environment_variable(self) -> str:
        """The variable that replaces the stored secret."""
        return f'RPI_SECRET_{re.sub(r"[^a-z0-9]", "_", self.account).upper()}'


USER_PASSWORD: Final[KeychainItem] = KeychainItem(
    account='user-password', description='the password of your account on the Raspberry Pis, which sudo asks for'
)
WIFI_PASSPHRASE: Final[KeychainItem] = KeychainItem(
    account='wifi-passphrase', description='the passphrase of your wireless network'
)

_SECURITY: Final[str] = '/usr/bin/security'
_SERVICE: Final[str] = 'rpi'
_ITEM_NOT_FOUND: Final[int] = 44

# `security` prints a secret in quotes, or, when it holds anything but plain characters, as hexadecimal bytes.
_HEXADECIMAL_SECRET: Final[re.Pattern[str]] = re.compile(r'^password: 0x(?P<bytes>[0-9A-F]+)', re.MULTILINE)
_QUOTED_SECRET: Final[re.Pattern[str]] = re.compile(r'^password: "(?P<text>.*)"$', re.MULTILINE)


def tailscale_key(host_name: str) -> KeychainItem:
    """Return the item for the one-time key with which `host_name` joins Tailscale."""
    return KeychainItem(
        account=f'tailscale-key/{host_name}', description=f'the one-time Tailscale auth key for {host_name}'
    )


def read_secret(item: KeychainItem) -> str:
    """Return the secret stored for `item`.

    An environment variable such as `RPI_SECRET_USER_PASSWORD` takes precedence, for machines without a Keychain.

    Raises:
        KeychainError: The secret is not stored, is empty, or cannot be read.
    """
    override: Final[str | None] = os.environ.get(item.environment_variable)

    if override:
        return override

    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        [_SECURITY, 'find-generic-password', '-s', _SERVICE, '-a', item.account, '-g'],
        capture_output=True,
        check=False,
        text=True,
    )

    if result.returncode == _ITEM_NOT_FOUND:
        message = f'the Keychain does not have {item.description}; run: uv run rpi secrets'
        raise KeychainError(message)

    if result.returncode != 0:
        # The output is left out, because it can hold the secret.
        message = f'the Keychain did not give access to {item.description} (security exit code {result.returncode})'
        raise KeychainError(message)

    secret: Final[str | None] = _parse_secret(result.stderr)

    if secret is None:
        message = f'the Keychain has an empty value for {item.description}; run: uv run rpi secrets --replace'
        raise KeychainError(message)

    return secret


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


def store_secret(item: KeychainItem) -> None:
    """Let the user type the secret for `item` at the terminal, replacing the stored one.

    Raises:
        KeychainError: The user typed two different values, or the Keychain refused to store the secret.
    """
    # With `-w` last and without a value, `security` asks for the secret itself.
    result: Final[subprocess.CompletedProcess[bytes]] = subprocess.run(
        [_SECURITY, 'add-generic-password', '-U', '-s', _SERVICE, '-a', item.account, '-w'], check=False
    )

    if result.returncode != 0:
        message: Final[str] = f'the Keychain did not store {item.description}'
        raise KeychainError(message)


def _parse_secret(output: str) -> str | None:
    hexadecimal: Final[re.Match[str] | None] = _HEXADECIMAL_SECRET.search(output)

    if hexadecimal is not None:
        return bytes.fromhex(hexadecimal['bytes']).decode()

    quoted: Final[re.Match[str] | None] = _QUOTED_SECRET.search(output)

    return None if quoted is None else quoted['text']
