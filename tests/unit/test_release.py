# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import pytest

from rpi.release import ALPINE_REPOSITORIES, ImageKind, ReleaseError, parse_releases


_LISTING: Final[str] = f"""\
---
-
  title: "Raspberry Pi"
  desc: |
    First generation Raspberry Pis including Zero/W (armhf).
    file: not-a-field
  branch: v3.99
  version: 3.99.0
  flavor: alpine-rpi
  file: alpine-rpi-3.99.0-aarch64.tar.gz
  sha256: {'1' * 64}
-
  title: "Raspberry Pi Disk Image"
  version: 3.99.0
  file: alpine-rpi-3.99.0-aarch64.img.gz
  sha256: {'2' * 64}
  extracted_sha256: {'3' * 64}
-
  title: "Virtual"
  version: 3.99.0
  file: alpine-virt-3.99.0-aarch64.iso
  sha256: {'4' * 64}
"""


@pytest.mark.parametrize(
    ('kind', 'file_name', 'digit'),
    [
        (ImageKind.RaspberryPi, 'alpine-rpi-3.99.0-aarch64.img.gz', '2'),
        (ImageKind.Virtual, 'alpine-virt-3.99.0-aarch64.iso', '4'),
    ],
)
def test_the_image_of_the_listed_version_is_found(kind: ImageKind, file_name: str, digit: str) -> None:
    release = parse_releases(_LISTING, kind)

    assert (release.version, release.file_name, release.sha256) == ('3.99.0', file_name, digit * 64)
    assert release.url.endswith(f'/latest-stable/releases/aarch64/{file_name}')


@pytest.mark.parametrize(
    ('old', 'new'),
    [
        ('alpine-virt-3.99.0-aarch64.iso', 'alpine-virt-3.98.0-aarch64.iso'),
        ('alpine-virt-3.99.0-aarch64.iso', '../../alpine-virt-3.99.0-aarch64.iso'),
        ('4' * 64, 'unknown'),
    ],
)
def test_an_entry_that_does_not_add_up_is_ignored(old: str, new: str) -> None:
    with pytest.raises(ReleaseError, match='no alpine-virt-'):
        parse_releases(_LISTING.replace(old, new), ImageKind.Virtual)


def test_the_pis_follow_the_latest_release() -> None:
    assert all('/latest-stable/' in repository for repository in ALPINE_REPOSITORIES)
