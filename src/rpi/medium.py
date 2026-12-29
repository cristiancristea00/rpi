# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns a flashed copy of the official Alpine image into an installer that accepts the user's SSH key."""

from pathlib import Path
from typing import Final, final

import logging
import os

from rpi.algorithms import supported_host_key_types
from rpi.errors import RpiError
from rpi.host_keys import HostKey, fingerprint, generate_host_key, render_known_hosts
from rpi.network import render_wpa_supplicant
from rpi.overlay import build_overlay, overlay_entries, overlay_name
from rpi.paths import host_state_directory
from rpi.settings import HostSettings, Settings, WifiSettings


__all__ = ['MediumError', 'installer_known_hosts', 'prepare_medium']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

_MARKER: Final[str] = '.alpine-release'
_BOOT_SETTINGS: Final[str] = 'usercfg.txt'
_OVERLAY_PATTERN: Final[str] = '*.apkovl.tar.gz'


@final
class MediumError(RpiError):
    """The given directory is not the boot partition of the expected Alpine image."""


def installer_known_hosts(host: HostSettings) -> Path:
    """Return the `known_hosts` file that trusts the installer of `host`, and nothing else."""
    return host_state_directory(host.name) / 'installer_known_hosts'


def prepare_medium(
    settings: Settings, host: HostSettings, volume: Path, *, latest_version: str, passphrase: str | None = None
) -> None:
    """Write the overlay and the boot settings of `host` to the boot partition mounted at `volume`.

    The temporary host keys of the installer are recorded on the Mac, so that the first connection is already verified.

    Args:
        settings: The project's settings.
        host: The Raspberry Pi that will boot from the medium.
        volume: Where macOS mounted the boot partition.
        latest_version: The version of Alpine that the medium must hold.
        passphrase: The wireless passphrase, or None to use the cable for the installation.

    Raises:
        MediumError: `volume` does not hold the latest Alpine image.
    """
    _require_alpine(volume, latest_version)

    wifi: Final[WifiSettings | None] = None if passphrase is None else settings.site.wifi
    wpa_supplicant: Final[str | None] = (
        None if passphrase is None or wifi is None else render_wpa_supplicant(wifi, passphrase=passphrase)
    )
    # The Mac may support a stronger type than the image, so the installer gets a key of every type the Mac supports.
    host_keys: Final[tuple[HostKey, ...]] = tuple(
        generate_host_key(key_type, f'{host.name}-installer') for key_type in supported_host_key_types()
    )

    for key in host_keys:
        _LOGGER.info('The installer will identify itself with %s', fingerprint(key.public))

    overlay: Final[bytes] = build_overlay(
        overlay_entries(host, user=settings.user, host_keys=host_keys, wpa_supplicant=wpa_supplicant)
    )

    # The boot script takes the first overlay it finds, so one left from another host must go.
    for stale in volume.glob(_OVERLAY_PATTERN):
        _LOGGER.info('Removing %s from an earlier run', stale.name)
        # macOS deletes the companion of a file together with it.
        stale.unlink(missing_ok=True)

    (volume / overlay_name(host)).write_bytes(overlay)
    _LOGGER.info('Wrote %s with %d host keys (%d bytes)', overlay_name(host), len(host_keys), len(overlay))
    (volume / _BOOT_SETTINGS).write_text(_render_boot_settings(host), encoding='ascii')
    _LOGGER.info('Wrote %s', _BOOT_SETTINGS)
    _remove_macos_files(volume)
    os.sync()

    installer_known_hosts(host).write_text(
        render_known_hosts(host.name, (key.public for key in host_keys)), encoding='ascii'
    )
    _LOGGER.info('Recorded the host keys of the installer in %s', installer_known_hosts(host))
    _LOGGER.info(
        'Prepared %s for %s, using %s',
        volume,
        host.label,
        'the cable' if wpa_supplicant is None else 'the cable or Wi-Fi',
    )


def _require_alpine(volume: Path, latest_version: str) -> None:
    marker: Final[Path] = volume / _MARKER
    expected: Final[str] = f'alpine-rpi-{latest_version}'

    if not marker.is_file():
        message = f'The directory {volume} is not the boot partition of an Alpine image; flash the image first'
        raise MediumError(message)

    release: Final[str] = marker.read_text().strip()

    if release.split()[:1] != [expected]:
        message = f'The image on {volume} is {release!r}, not the latest {expected}; run: uv run rpi image'
        raise MediumError(message)

    _LOGGER.info('The image on %s is %s', volume, release)


def _render_boot_settings(host: HostSettings) -> str:
    lines: Final[list[str]] = ['# Read by config.txt. Replaced when the installed system is configured.']

    if host.boots_from_nvme:
        lines.append('dtparam=pciex1')

    return ''.join(f'{line}\n' for line in lines)


def _remove_macos_files(volume: Path) -> None:
    # macOS keeps extended attributes on a FAT file system in files called `._<name>`. The boot script would take the
    # one of the overlay for an overlay.
    for companion in volume.glob('._*'):
        companion.unlink(missing_ok=True)
