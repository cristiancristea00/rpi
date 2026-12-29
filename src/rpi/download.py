# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads files over HTTPS."""

from collections.abc import Callable
from http.client import HTTPException, HTTPResponse
from pathlib import Path
from typing import Final, final
from urllib.error import HTTPError

import itertools
import logging
import shutil
import time
import urllib.request

from rpi.errors import RpiError


__all__ = ['DownloadError', 'fetch_file', 'fetch_text']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
_TIMEOUT_SECONDS: Final[float] = 10.0
_ATTEMPTS: Final[int] = 3
_RETRY_SECONDS: Final[float] = 2.0
_LOWEST_SERVER_ERROR: Final[int] = 500


@final
class DownloadError(RpiError):
    """A download failed."""


def fetch_text(url: str) -> str:
    """Return the UTF-8 text at `url`.

    Raises:
        DownloadError: The address is not HTTPS, or the download failed.
    """
    return _with_retries(url, lambda response: response.read().decode())


def fetch_file(url: str, destination: Path) -> None:
    """Write the content at `url` to `destination`, which may be left incomplete by an error.

    Raises:
        DownloadError: The address is not HTTPS, or the download failed.
    """

    def write(response: HTTPResponse) -> None:
        began: Final[float] = time.monotonic()

        with destination.open('wb') as file:
            shutil.copyfileobj(response, file)
            size: Final[int] = file.tell()

        seconds: Final[float] = time.monotonic() - began

        # Reading in parts, http.client does not notice that the connection ended too early.
        if response.headers['Content-Length'] not in {None, str(size)}:
            message: Final[str] = f'only {size} of {response.headers["Content-Length"]} bytes arrived'
            raise ConnectionError(message)

        _LOGGER.info('Downloaded %.1f MB in %.1f s', size / 10**6, seconds)

    _with_retries(url, write)


def _with_retries[Result](url: str, receive: Callable[[HTTPResponse], Result]) -> Result:
    if not url.startswith('https://'):
        message = f'The address {url} is not an https address'
        raise DownloadError(message)

    _LOGGER.info('Downloading %s', url)

    for attempt in itertools.count(start=1):
        try:
            with urllib.request.urlopen(url, timeout=_TIMEOUT_SECONDS) as response:
                if not response.url.startswith('https://'):
                    message = f'The address {url} leads to {response.url}, which is not an https address'
                    raise DownloadError(message)

                return receive(response)
        except (HTTPException, OSError) as error:
            if attempt == _ATTEMPTS or not _is_temporary(error):
                message = f'Downloading {url} failed: {error}'
                raise DownloadError(message) from error

            _LOGGER.warning('The download failed and is tried again (attempt %d of %d): %s', attempt, _ATTEMPTS, error)
            time.sleep(_RETRY_SECONDS)

    raise AssertionError


def _is_temporary(error: Exception) -> bool:
    # A client error, such as a missing file, stays the same on the next attempt.
    return not isinstance(error, HTTPError) or error.code >= _LOWEST_SERVER_ERROR
