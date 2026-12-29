# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import io
import subprocess
import tarfile

import pytest

from rpi import medium
from rpi.algorithms import HostKeyType, supported_host_key_types
from rpi.host_keys import HostKey, fingerprint, generate_host_key, render_known_hosts
from rpi.medium import MediumError, prepare_medium
from rpi.overlay import build_overlay, overlay_entries
from rpi.settings import HostSettings, Settings


_MODIFIED: Final[int] = 1_798_000_000
_KEY: Final[HostKey] = HostKey(
    key_type=HostKeyType.MlDsa44Ed25519, private='PRIVATE\n', public='ssh-mldsa44-ed25519 AAAA rpi5-installer'
)


@pytest.fixture(name='volume')
def fixture_volume(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(medium, 'host_state_directory', lambda _name: tmp_path)
    volume = tmp_path / 'PIBOOT'
    volume.mkdir()
    (volume / '.alpine-release').write_text('alpine-rpi-3.25.1 261215\n')

    return volume


def _open(overlay: bytes) -> tarfile.TarFile:
    return tarfile.open(fileobj=io.BytesIO(overlay))


def _read(archive: tarfile.TarFile, path: str) -> str:
    file = archive.extractfile(path)
    assert file is not None

    return file.read().decode()


def test_the_overlay_makes_the_installer_reachable(settings: Settings, host: HostSettings) -> None:
    entries = overlay_entries(host, user=settings.user, host_keys=[_KEY])

    with _open(build_overlay(entries, modified=_MODIFIED)) as archive:
        members = {member.name: member for member in archive.getmembers()}

        assert 'etc/.default_boot_services' in members
        assert members['etc/runlevels/boot/networking'].linkname == '/etc/init.d/networking'
        assert members['etc/runlevels/default/sshd'].linkname == '/etc/init.d/sshd'
        assert members['etc/runlevels/default/chronyd'].linkname == '/etc/init.d/chronyd'
        assert _read(archive, 'etc/apk/world') == 'alpine-base\nchrony\nopenssh\n'
        assert _read(archive, 'etc/apk/repositories').startswith('https://')
        assert _read(archive, 'root/.ssh/authorized_keys').splitlines() == list(settings.user.authorized_keys)

        assert _read(archive, 'etc/ssh/sshd_config.d/10-rpi.conf').endswith(
            'HostKey /etc/ssh/ssh_host_mldsa44_ed25519_key\n'
        )

        # sshd refuses keys that others can read or replace.
        assert members['etc/ssh/ssh_host_mldsa44_ed25519_key'].mode == 0o600
        assert members['root'].mode == members['root/.ssh'].mode == 0o700

        assert members['var/lib/misc/openrc-shutdowntime'].mtime == _MODIFIED
        assert {(member.uid, member.gid) for member in members.values()} == {(0, 0)}


def test_a_fingerprint_is_the_one_that_ssh_shows(tmp_path: Path) -> None:
    key: Final[HostKey] = generate_host_key(HostKeyType.Ed25519, 'a comment')
    file: Final[Path] = tmp_path / 'key.pub'
    file.write_text(f'{key.public}\n')
    shown: Final[str] = subprocess.run(
        ['ssh-keygen', '-l', '-f', str(file)], capture_output=True, check=True, text=True
    ).stdout

    assert fingerprint(key.public) == f'ssh-ed25519 {shown.split()[1]}'


def test_every_directory_comes_before_its_contents(settings: Settings, host: HostSettings) -> None:

    with _open(build_overlay(overlay_entries(host, user=settings.user, host_keys=[_KEY]))) as archive:
        names = archive.getnames()

    assert len(names) == len(set(names))

    for position, name in enumerate(names):
        parent = name.rpartition('/')[0]
        assert not parent or parent in names[:position]


def test_wifi_adds_its_package_service_and_settings(settings: Settings, host: HostSettings) -> None:
    entries = overlay_entries(host, user=settings.user, host_keys=[_KEY], wpa_supplicant='country=RO\n')

    with _open(build_overlay(entries)) as archive:
        assert 'wpa_supplicant\n' in _read(archive, 'etc/apk/world')
        assert 'wlan0' in _read(archive, 'etc/network/interfaces')
        assert archive.getmember('etc/runlevels/boot/wpa_supplicant').issym()
        assert archive.getmember('etc/wpa_supplicant/wpa_supplicant.conf').mode == 0o600
        assert 'wpa_supplicant_if="wlan0"\n' in _read(archive, 'etc/conf.d/wpa_supplicant')


def test_preparing_replaces_what_another_run_or_macos_left(
    settings: Settings, host: HostSettings, volume: Path
) -> None:
    (volume / 'other.apkovl.tar.gz').write_bytes(b'')
    (volume / '._rpi5.apkovl.tar.gz').write_bytes(b'')

    prepare_medium(settings, host, volume, latest_version='3.25.1')

    assert [path.name for path in volume.glob('*apkovl*')] == ['rpi5.apkovl.tar.gz']
    assert 'dtparam=pciex1' in (volume / 'usercfg.txt').read_text().splitlines()

    with _open((volume / 'rpi5.apkovl.tar.gz').read_bytes()) as archive:
        public_keys = [_read(archive, f'etc/ssh/{key_type.file_name}.pub') for key_type in supported_host_key_types()]

    known_hosts = (volume.parent / 'installer_known_hosts').read_text().splitlines()

    assert [line.split()[1:] for line in known_hosts] == [key.split()[:2] for key in public_keys]
    assert {line.split()[0] for line in known_hosts} == {'rpi5'}


def test_pcie_stays_off_without_an_nvme_drive(settings: Settings, volume: Path) -> None:
    prepare_medium(settings, settings.host('rpi4'), volume, latest_version='3.25.1')

    assert 'pciex1' not in (volume / 'usercfg.txt').read_text()


@pytest.mark.parametrize(
    ('marker', 'message'),
    [(None, 'flash the image first'), ('alpine-rpi-3.24.0 1', 'not the latest')],
)
def test_anything_but_the_expected_image_is_left_alone(
    settings: Settings, host: HostSettings, volume: Path, marker: str | None, message: str
) -> None:
    (volume / '.alpine-release').unlink()

    if marker is not None:
        (volume / '.alpine-release').write_text(marker)

    with pytest.raises(MediumError, match=message):
        prepare_medium(settings, host, volume, latest_version='3.25.1')

    assert not list(volume.glob('*.apkovl.tar.gz'))


def test_a_host_key_does_not_show_its_private_half() -> None:
    key = generate_host_key(HostKeyType.Ed25519, 'test')

    assert key.public.startswith('ssh-ed25519 ')
    assert 'OPENSSH PRIVATE KEY' in key.private
    assert 'PRIVATE' not in repr(key)


def test_known_hosts_holds_only_what_is_compared() -> None:
    assert render_known_hosts('rpi5', ['ssh-ed25519 AAAA comment']) == 'rpi5 ssh-ed25519 AAAA\n'
