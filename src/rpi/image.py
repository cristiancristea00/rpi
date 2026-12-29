# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads the image of the latest Alpine release and verifies it."""

from pathlib import Path
from typing import Final, final

import hashlib
import logging
import tempfile

from rpi.download import fetch_file
from rpi.errors import RpiError
from rpi.release import Release
from rpi.signature import verify_signature


__all__ = ['ImageError', 'fetch_image']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


@final
class ImageError(RpiError):
    """An image is not the one Alpine published."""


def fetch_image(release: Release, directory: Path) -> Path:
    """Return the verified image of `release` in `directory`, downloading it only if it is missing or damaged.

    Raises:
        DownloadError: A download failed.
        ImageError: The image does not have the published checksum.
        SignatureError: The image is not signed by Alpine.
    """
    image: Final[Path] = directory / release.file_name

    if image.exists() and _sha256_of(image) == release.sha256:
        _LOGGER.info('Alpine %s is already downloaded, and has the published checksum: %s', release.version, image)

        return image

    _LOGGER.info('The image of Alpine %s is missing or damaged in %s', release.version, directory)
    directory.mkdir(parents=True, exist_ok=True)

    # The final name appears only after both checks, so an interrupted run cannot leave a file that looks verified.
    # Every run has its own directory, because the tests start several at the same time.
    with tempfile.TemporaryDirectory(prefix='partial-', dir=directory) as temporary:
        partial: Final[Path] = Path(temporary) / release.file_name
        signature: Final[Path] = Path(temporary) / f'{release.file_name}.asc'

        fetch_file(release.url, partial)
        _require_checksum(partial, release)
        fetch_file(release.signature_url, signature)
        verify_signature(partial, signature)
        partial.replace(image)

    _LOGGER.info('The image is ready to be flashed: %s', image)

    return image


def _require_checksum(file: Path, release: Release) -> None:
    actual: Final[str] = _sha256_of(file)

    if actual != release.sha256:
        message: Final[str] = f'The file {release.url} has the checksum {actual}, not the published {release.sha256}'
        raise ImageError(message)

    _LOGGER.info('The SHA-256 checksum is the published one: %s', actual)


def _sha256_of(path: Path) -> str:
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()
