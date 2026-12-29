# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verifies that a file was signed with the key of Alpine's release manager."""

from importlib import resources
from pathlib import Path
from typing import Final, final

import logging
import subprocess
import tempfile

from rpi.errors import RpiError


__all__ = ['SignatureError', 'verify_signature']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# https://alpinelinux.org/downloads/ publishes this fingerprint. The key itself is in the package, so that a compromised
# download server cannot replace both the image and the key.
_FINGERPRINT: Final[str] = '0482D84022F52DF1C4E7CD43293ACD0907D9495A'
_KEY_FILE: Final[str] = 'alpine-release-key.asc'


@final
class SignatureError(RpiError):
    """A signature is not valid, was made with another key, or could not be checked."""


def verify_signature(file: Path, signature: Path) -> None:
    """Check that `signature` is Alpine's detached signature of `file`.

    Raises:
        SignatureError: It is not, or GnuPG is not installed.
    """
    # A key ring of its own, so that the check neither depends on the user's keys nor changes them.
    with (
        tempfile.TemporaryDirectory(prefix='rpi-') as home,
        resources.as_file(resources.files('rpi') / 'files' / _KEY_FILE) as key,
    ):
        _run_gpg(home, '--import', str(key))
        status: Final[str] = _run_gpg(home, '--status-fd', '1', '--verify', str(signature), str(file))

    # The last field of this line is the fingerprint of the primary key.
    signers: Final[set[str]] = {
        line.split()[-1] for line in status.splitlines() if line.startswith('[GNUPG:] VALIDSIG ')
    }

    if signers != {_FINGERPRINT}:
        message: Final[str] = f"The file {file.name} is not signed with Alpine's release key"
        raise SignatureError(message)

    _LOGGER.info("The signature was made with Alpine's release key %s", _FINGERPRINT)


def _run_gpg(home: str, *arguments: str) -> str:
    try:
        result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
            ['gpg', '--homedir', home, '--batch', '--quiet', '--no-autostart', *arguments],
            capture_output=True,
            check=False,
            text=True,
        )
    except FileNotFoundError:
        message = "Checking Alpine's signature needs GnuPG; run: brew install gnupg"
        raise SignatureError(message) from None

    if result.returncode != 0:
        message = f'GnuPG rejected the signature: {result.stderr.strip()}'
        raise SignatureError(message)

    return result.stdout
