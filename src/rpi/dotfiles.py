# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Packs the shell configuration from the owner's dotfiles repository."""

from collections.abc import Iterator
from typing import IO, Final, NamedTuple, final

import io
import logging
import subprocess
import tarfile

from rpi.errors import RpiError
from rpi.settings import DotfilesSettings


__all__ = ['DotfilesError', 'pack_dotfiles']


@final
class _Link(NamedTuple):
    name: str
    target: str


@final
class _Member(NamedTuple):
    description: tarfile.TarInfo
    content: IO[bytes] | None


_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# The parts of the repository that make sense on a server. Each has a directory .config, laid out as in the home
# directory.
_PACKAGES: Final[tuple[str, ...]] = ('bat', 'fish', 'git', 'nvim')
_EXCLUDED: Final[frozenset[str]] = frozenset(
    {
        # For macOS.
        'bat/config.darwin',
        # The identity for the owner's work, which has no place on these machines.
        'git/config.work',
    }
)
# The repository's own installer creates this link, which selects the variant for the operating system.
_LINKS: Final[tuple[_Link, ...]] = (_Link('bat/config', 'config.linux'),)


@final
class DotfilesError(RpiError):
    """The dotfiles repository does not have the commit in `hosts.toml`."""


def pack_dotfiles(settings: DotfilesSettings) -> bytes:
    """Return a tar archive for the home directory, made from the commit in `settings`.

    Uncommitted changes are never part of it, so every Raspberry Pi gets the same files.

    Raises:
        DotfilesError: The repository or the commit does not exist, or has no such directories.
    """
    buffer: Final[io.BytesIO] = io.BytesIO()
    count: int = 0

    with tarfile.open(fileobj=buffer, mode='w', format=tarfile.PAX_FORMAT) as packed:
        for package in _PACKAGES:
            for description, content in _read_package(settings, package):
                if description.name in _EXCLUDED:
                    continue

                description.name = f'.config/{description.name}'
                packed.addfile(description, content)
                count += 1

        for name, target in _LINKS:
            link = tarfile.TarInfo(f'.config/{name}')
            link.type = tarfile.SYMTYPE
            link.linkname = target
            packed.addfile(link)

    _LOGGER.info('Packed %d files of %s at the commit %.12s', count, settings.path, settings.commit)

    return buffer.getvalue()


def _read_package(settings: DotfilesSettings, package: str) -> Iterator[_Member]:
    tree: Final[str] = f'{settings.commit}:{package}/.config'
    result: Final[subprocess.CompletedProcess[bytes]] = subprocess.run(
        ['git', '-C', str(settings.path), 'archive', '--format=tar', tree], capture_output=True, check=False
    )

    if result.returncode != 0:
        reason: Final[str] = result.stderr.decode(errors='replace').strip()
        message: Final[str] = f'The repository {settings.path} has no {tree}: {reason}'
        raise DotfilesError(message)

    with tarfile.open(fileobj=io.BytesIO(result.stdout)) as archive:
        for member in archive:
            # Directories come into being with their files, with the user's own permissions.
            if not member.isdir():
                yield _Member(member, archive.extractfile(member) if member.isfile() else None)
