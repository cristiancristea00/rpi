# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import hashlib

import pytest

from rpi import image
from rpi.image import ImageError, fetch_image
from rpi.release import Release
from rpi.signature import SignatureError, verify_signature


_CONTENT: Final[bytes] = b'an image'
_RELEASE: Final[Release] = Release(
    version='3.99.0', file_name='alpine-rpi-3.99.0-aarch64.img.gz', sha256=hashlib.sha256(_CONTENT).hexdigest()
)


@pytest.fixture(name='downloads')
def fixture_downloads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    urls: list[str] = []

    def fetch_file(url: str, destination: Path) -> None:
        urls.append(url)
        destination.write_bytes(_CONTENT)

    monkeypatch.setattr(image, 'fetch_file', fetch_file)

    return urls


@pytest.fixture(name='_signed')
def fixture_signed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(image, 'verify_signature', lambda _file, _signature: None)


@pytest.mark.usefixtures('_signed')
def test_a_verified_image_is_downloaded_once(tmp_path: Path, downloads: list[str]) -> None:
    directory = tmp_path / 'images'

    assert fetch_image(_RELEASE, directory) == fetch_image(_RELEASE, directory)
    assert downloads == [_RELEASE.url, _RELEASE.signature_url]
    assert [path.name for path in directory.iterdir()] == [_RELEASE.file_name]


@pytest.mark.usefixtures('_signed')
def test_a_damaged_image_is_replaced(tmp_path: Path, downloads: list[str]) -> None:
    (tmp_path / _RELEASE.file_name).write_bytes(b'half an im')

    assert fetch_image(_RELEASE, tmp_path).read_bytes() == _CONTENT
    assert _RELEASE.url in downloads


@pytest.mark.usefixtures('_signed', 'downloads')
def test_an_image_with_the_wrong_checksum_is_not_kept(tmp_path: Path) -> None:
    release = Release(version=_RELEASE.version, file_name=_RELEASE.file_name, sha256='0' * 64)

    with pytest.raises(ImageError, match='not the published 0000'):
        fetch_image(release, tmp_path)

    assert list(tmp_path.iterdir()) == []


@pytest.mark.usefixtures('downloads')
def test_an_unsigned_image_is_not_kept(tmp_path: Path) -> None:
    # The stand-in for the download server sends the image where the signature is expected.
    with pytest.raises(SignatureError):
        fetch_image(_RELEASE, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_a_signature_of_another_file_is_rejected(tmp_path: Path) -> None:
    # Alpine's genuine signature of its image for the Raspberry Pi, version 3.25.1.
    signature = Path(__file__).parent / 'data' / 'alpine-rpi-3.25.1-aarch64.img.gz.asc'
    file = tmp_path / 'image'
    file.write_bytes(_CONTENT)

    with pytest.raises(SignatureError, match='rejected'):
        verify_signature(file, signature)
