# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Creates SSH host keys and records which ones to trust."""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import base64
import hashlib
import subprocess
import tempfile

from rpi.algorithms import HostKeyType
from rpi.errors import RpiError


__all__ = ['HostKey', 'HostKeyError', 'fingerprint', 'generate_host_key', 'render_known_hosts']


@final
class HostKeyError(RpiError):
    """A host key could not be created."""


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class HostKey:
    """A host key pair in OpenSSH's file formats."""

    key_type: Final[HostKeyType]
    private: Final[str]
    public: Final[str]

    def __repr__(self) -> str:
        """Return a description without the private half, which must not reach a log."""
        return f'HostKey(key_type={self.key_type!r}, public={self.public!r})'


def generate_host_key(key_type: HostKeyType, comment: str) -> HostKey:
    """Create a new host key of the given type, labelled `comment`.

    Raises:
        HostKeyError: `ssh-keygen` failed.
    """
    with tempfile.TemporaryDirectory(prefix='rpi-') as directory:
        path: Final[Path] = Path(directory) / 'host_key'

        try:
            subprocess.run(
                # The one that belongs to the `ssh` that will be used, which decides what types of key there are.
                ['ssh-keygen', '-q', '-t', key_type.generator_name, '-N', '', '-C', comment, '-f', str(path)],
                capture_output=True,
                check=True,
                text=True,
            )
        except subprocess.CalledProcessError as error:
            message: Final[str] = f'Creating a host key failed: {error.stderr.strip()}'
            raise HostKeyError(message) from None

        return HostKey(
            key_type=key_type,
            private=path.read_text(encoding='ascii'),
            public=path.with_suffix('.pub').read_text().strip(),
        )


def fingerprint(public_key: str) -> str:
    """Return the type and the fingerprint of a public key, as `ssh` shows them."""
    key_type, encoded_key, *_ = public_key.split()
    digest: Final[bytes] = hashlib.sha256(base64.b64decode(encoded_key)).digest()

    return f'{key_type} SHA256:{base64.b64encode(digest).decode().rstrip("=")}'


def render_known_hosts(host_name: str, public_keys: Iterable[str]) -> str:
    """Return a `known_hosts` file that trusts `public_keys` for the server called `host_name`."""
    lines: Final[list[str]] = []

    for key in public_keys:
        # A comment may follow the key. It is dropped, so that the file holds only what is compared.
        key_type, encoded_key, *_ = key.split()
        lines.append(f'{host_name} {key_type} {encoded_key}\n')

    return ''.join(lines)
