# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Builds the overlay that makes the official Alpine image reachable over SSH on its first boot.

Alpine's boot script unpacks a `*.apkovl.tar.gz` file it finds on the boot medium over the root file system, which is in
memory. This overlay holds only what a remote installation needs; the installed system is configured later.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Final, NamedTuple, assert_never, final

import io
import tarfile
import time

from rpi.host_keys import HostKey
from rpi.network import render_interfaces, render_wpa_supplicant_service
from rpi.release import ALPINE_REPOSITORIES
from rpi.settings import HostSettings, UserSettings
from rpi.ssh_server import SSHD_CONFIGURATION_FILE, render_installer_configuration


__all__ = ['OverlayEntry', 'OverlayFile', 'OverlayLink', 'build_overlay', 'overlay_entries', 'overlay_name']


@final
@dataclass(frozen=True, slots=True)
class OverlayFile:
    """A regular file, by its path without the leading slash."""

    path: Final[str]
    content: Final[str]
    mode: Final[int] = 0o644


@final
@dataclass(frozen=True, slots=True)
class OverlayLink:
    """A symbolic link, by its path without the leading slash."""

    path: Final[str]
    target: Final[str]


type OverlayEntry = OverlayFile | OverlayLink


@final
class _Service(NamedTuple):
    runlevel: str
    name: str


# The boot script enables its own default services when `.default_boot_services` exists, but these are not among them.
_SERVICES: Final[tuple[_Service, ...]] = (
    _Service('boot', 'networking'),
    _Service('default', 'chronyd'),
    _Service('default', 'sshd'),
)
_WIFI_SERVICES: Final[tuple[_Service, ...]] = (_Service('boot', 'wpa_supplicant'),)

_PACKAGES: Final[tuple[str, ...]] = ('alpine-base', 'chrony', 'openssh')
_WIFI_PACKAGES: Final[tuple[str, ...]] = ('wpa_supplicant',)

_PRIVATE_DIRECTORIES: Final[frozenset[str]] = frozenset({'root', 'root/.ssh'})


def overlay_name(host: HostSettings) -> str:
    """Return the file name under which the boot script finds the overlay of `host`."""
    return f'{host.name}.apkovl.tar.gz'


def overlay_entries(
    host: HostSettings, *, user: UserSettings, host_keys: Sequence[HostKey], wpa_supplicant: str | None = None
) -> tuple[OverlayEntry, ...]:
    """Return what the overlay of `host` holds.

    Args:
        host: The Raspberry Pi to install.
        user: The user whose keys may log in as root during the installation.
        host_keys: The temporary host keys, by which the Mac recognises the Raspberry Pi.
        wpa_supplicant: The wireless configuration, or None to use the cable only.
    """
    with_wifi: Final[bool] = wpa_supplicant is not None
    packages: Final[list[str]] = [*_PACKAGES, *(_WIFI_PACKAGES if with_wifi else ())]
    services: Final[list[_Service]] = [*_SERVICES, *(_WIFI_SERVICES if with_wifi else ())]

    entries: Final[list[OverlayEntry]] = [
        OverlayFile('etc/.default_boot_services', ''),
        OverlayFile('etc/apk/repositories', render_repositories()),
        OverlayFile('etc/apk/world', _lines(sorted(packages))),
        OverlayFile('etc/hostname', _lines([host.name])),
        OverlayFile('etc/network/interfaces', render_interfaces(host, with_wifi=with_wifi)),
        OverlayFile(
            SSHD_CONFIGURATION_FILE.removeprefix('/'),
            render_installer_configuration(key.key_type for key in host_keys),
        ),
        OverlayFile('root/.ssh/authorized_keys', _lines(user.authorized_keys), 0o600),
        # A Raspberry Pi 4 has no clock. OpenRC starts from the modification time of this file, which is when the
        # overlay was made, so that the date is close enough until the time servers answer.
        OverlayFile('var/lib/misc/openrc-shutdowntime', ''),
    ]

    entries.extend(
        *(
            OverlayFile(f'etc/ssh/{key.key_type.file_name}', key.private, 0o600),
            OverlayFile(f'etc/ssh/{key.key_type.file_name}.pub', _lines([key.public])),
        )
        for key in host_keys
    )

    if wpa_supplicant is not None:
        entries.append(OverlayFile('etc/wpa_supplicant/wpa_supplicant.conf', wpa_supplicant, 0o600))
        # As root, because the overlay cannot give the file above to an account that only a package creates.
        entries.append(OverlayFile('etc/conf.d/wpa_supplicant', render_wpa_supplicant_service(user='root')))

    entries.extend(
        OverlayLink(f'etc/runlevels/{service.runlevel}/{service.name}', f'/etc/init.d/{service.name}')
        for service in services
    )

    return tuple(sorted(entries, key=lambda entry: entry.path))


def build_overlay(entries: Iterable[OverlayEntry], *, modified: float | None = None) -> bytes:
    """Return `entries` as the compressed archive the boot script expects.

    Args:
        entries: The files and links. Their directories are added.
        modified: The modification time of everything in the archive, or None for now.
    """
    timestamp: Final[int] = int(time.time() if modified is None else modified)
    buffer: Final[io.BytesIO] = io.BytesIO()
    directories: Final[set[str]] = set()

    with tarfile.open(fileobj=buffer, mode='w:gz', format=tarfile.USTAR_FORMAT) as archive:
        for entry in entries:
            for parent in reversed(PurePosixPath(entry.path).parents):
                name = str(parent)

                if name != '.' and name not in directories:
                    directories.add(name)
                    archive.addfile(_directory_member(name, timestamp))

            match entry:
                case OverlayFile(path, content, mode):
                    data = content.encode()
                    archive.addfile(_file_member(path, timestamp, mode=mode, size=len(data)), io.BytesIO(data))
                case OverlayLink(path, target):
                    archive.addfile(_link_member(path, timestamp, target=target))
                case _:
                    assert_never(entry)

    return buffer.getvalue()


def render_repositories() -> str:
    """Return `/etc/apk/repositories`, which follows the latest stable release over the network."""
    # The boot medium is left out: it is unmounted when the Raspberry Pi is installed onto the drive it booted from.
    return _lines(ALPINE_REPOSITORIES)


def _directory_member(path: str, timestamp: int) -> tarfile.TarInfo:
    member: Final[tarfile.TarInfo] = _member(path, timestamp, mode=0o700 if path in _PRIVATE_DIRECTORIES else 0o755)
    member.type = tarfile.DIRTYPE

    return member


def _file_member(path: str, timestamp: int, *, mode: int, size: int) -> tarfile.TarInfo:
    member: Final[tarfile.TarInfo] = _member(path, timestamp, mode=mode)
    member.size = size

    return member


def _link_member(path: str, timestamp: int, *, target: str) -> tarfile.TarInfo:
    member: Final[tarfile.TarInfo] = _member(path, timestamp, mode=0o777)
    member.type = tarfile.SYMTYPE
    member.linkname = target

    return member


def _member(path: str, timestamp: int, *, mode: int) -> tarfile.TarInfo:
    member: Final[tarfile.TarInfo] = tarfile.TarInfo(path)
    member.mode = mode
    member.mtime = timestamp
    member.uname = 'root'
    member.gname = 'root'

    return member


def _lines(lines: Iterable[str]) -> str:
    return ''.join(f'{line}\n' for line in lines)
