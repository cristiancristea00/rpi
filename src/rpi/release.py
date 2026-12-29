# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the latest stable release of Alpine Linux.

Nothing here names a version: the Mac installs whatever Alpine publishes as its latest stable release, and the Raspberry
Pis follow the same `latest-stable` repositories afterwards.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final, NamedTuple, final

import enum
import logging
import re

from rpi.download import fetch_text
from rpi.errors import RpiError


__all__ = ['ALPINE_REPOSITORIES', 'ImageKind', 'Release', 'ReleaseError', 'find_latest_release', 'parse_releases']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
_LATEST_STABLE: Final[str] = 'https://dl-cdn.alpinelinux.org/alpine/latest-stable'
_IMAGE_DIRECTORY: Final[str] = f'{_LATEST_STABLE}/releases/aarch64'

ALPINE_REPOSITORIES: Final[tuple[str, ...]] = (f'{_LATEST_STABLE}/main', f'{_LATEST_STABLE}/community')

# The list is YAML of a fixed form: a line with only a hyphen starts an entry, and two spaces indent its fields.
_ENTRY_START: Final[re.Pattern[str]] = re.compile(r'^-$', re.MULTILINE)
_FIELD: Final[re.Pattern[str]] = re.compile(r'^  (?P<name>\w+): (?P<value>\S+)$', re.MULTILINE)
_VERSION: Final[re.Pattern[str]] = re.compile(r'\d+\.\d+\.\d+')
_SHA256: Final[re.Pattern[str]] = re.compile(r'[0-9a-f]{64}')


@final
class ReleaseError(RpiError):
    """Alpine's list of releases does not have what the project needs."""


@final
class _FileName(NamedTuple):
    # What stands before and after the version.
    prefix: str
    suffix: str


@final
class ImageKind(enum.Enum):
    """An image Alpine publishes for every release."""

    RaspberryPi = _FileName('alpine-rpi-', '-aarch64.img.gz')
    Virtual = _FileName('alpine-virt-', '-aarch64.iso')  # For the QEMU machine of the tests.


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Release:
    """One image of one release."""

    version: Final[str]
    file_name: Final[str]
    sha256: Final[str]

    @property
    def url(self) -> str:
        """Where to download the image."""
        return f'{_IMAGE_DIRECTORY}/{self.file_name}'

    @property
    def signature_url(self) -> str:
        """Where to download the detached signature of the image."""
        return f'{self.url}.asc'


def find_latest_release(kind: ImageKind) -> Release:
    """Return the image of `kind` of the latest stable release.

    Raises:
        DownloadError: The list of releases could not be downloaded.
        ReleaseError: The list has no such image.
    """
    release: Final[Release] = parse_releases(fetch_text(f'{_IMAGE_DIRECTORY}/latest-releases.yaml'), kind)
    _LOGGER.info('The latest stable release of Alpine is %s', release.version)

    return release


def parse_releases(listing: str, kind: ImageKind) -> Release:
    """Return the image of `kind` from the text of Alpine's list of releases.

    Raises:
        ReleaseError: The list has no such image, or describes it in an unexpected form.
    """
    prefix, suffix = kind.value

    for fields in _entries(listing):
        version = fields.get('version', '')
        file_name = fields.get('file', '')
        sha256 = fields.get('sha256', '')

        # The name is built from the version instead of being taken as it is, because it becomes part of a path.
        if file_name == f'{prefix}{version}{suffix}' and _VERSION.fullmatch(version) and _SHA256.fullmatch(sha256):
            return Release(version=version, file_name=file_name, sha256=sha256)

    message: Final[str] = f"Alpine's list of releases has no {prefix}<version>{suffix}"
    raise ReleaseError(message)


def _entries(listing: str) -> Iterator[Mapping[str, str]]:
    for entry in _ENTRY_START.split(listing):
        yield {match['name']: match['value'] for match in _FIELD.finditer(entry)}
