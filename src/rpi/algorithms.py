# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Chooses the strongest algorithms that the Mac's `ssh` supports.

A post-quantum key exchange keeps a recorded connection secret even from a later quantum computer, and a post-quantum
host key cannot be forged by one. Both are hybrids, at least as strong as the classical algorithm in them. macOS puts
classical algorithms first, so the choice is made here instead of being left to `ssh`.
"""

from typing import Final, final

import enum
import functools
import subprocess


__all__ = ['HostKeyType', 'preferred_key_exchange', 'supported_host_key_types']

_KEY_EXCHANGES: Final[tuple[str, ...]] = ('mlkem768x25519-sha256', 'sntrup761x25519-sha512@openssh.com')


@final
class HostKeyType(enum.StrEnum):
    """A type of host key, from the strongest to the weakest.

    A Raspberry Pi has a key of every type it supports, and `ssh` uses the first type that the Mac supports too.
    """

    MlDsa87P384 = 'ssh-mldsa87-p384'  # Since OpenSSH 10.7.
    MlDsa44Ed25519 = 'ssh-mldsa44-ed25519'  # Since OpenSSH 10.6.
    # Not post-quantum. For clients that cannot verify the others.
    Ed25519 = 'ssh-ed25519'

    @property
    def generator_name(self) -> str:
        """The name by which `ssh-keygen` knows the type."""
        return self.removeprefix('ssh-')

    @property
    def file_name(self) -> str:
        """The name of the private key's file in `/etc/ssh`."""
        return f'ssh_host_{self.generator_name.replace("-", "_")}_key'


def supported_host_key_types() -> tuple[HostKeyType, ...]:
    """Return the types of host key that `ssh` can verify, from the strongest to the weakest."""
    supported: Final[frozenset[str]] = _query('HostKeyAlgorithms')

    return tuple(key_type for key_type in HostKeyType if key_type in supported)


def preferred_key_exchange() -> str | None:
    """Return the first post-quantum key exchange that `ssh` supports, or None if it is too old to have one."""
    supported: Final[frozenset[str]] = _query('kex')

    return next((method for method in _KEY_EXCHANGES if method in supported), None)


@functools.cache
def _query(kind: str) -> frozenset[str]:
    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        ['ssh', '-Q', kind], capture_output=True, check=True, text=True
    )

    return frozenset(result.stdout.split())
