# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import re

import pytest

from rpi.settings import Board, KernelNights, Settings, SettingsError, load_settings, parse_settings


# The length of this type leaves four bits of the last character unused.
_P384_KEY: Final[str] = (
    'ecdsa-sha2-nistp384 AAAAE2VjZHNhLXNoYTItbmlzdHAzODQAAAAIbmlzdHAzODQAAABhBN2+D8ij7Ldy9LKl8jn8peANBC0GRCbjcbMSbqAFin'
    'I2Di4Un7BdtOFEBMnREoyb1dxkcoOawr/6Ra9wm3xdvREaAuTm4k6ml7tA02/oYgJ1aPXJ7GTGts4LrOORco68vA=='
)
_KEY: Final[str] = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFB9lb3W+FyecjxSl0y7KpUOEQLLWdxvMFaK84nGTdOm alice@mac'
_VALID: Final[str] = f"""\
[user]
name = "alice"
full_name = "Alice Example"
authorized_keys = ["{_KEY}"]

[site]
time_zone = "Europe/Bucharest"

[hosts.pi4]
address = "192.168.1.4"
board = "pi4"
disk = "/dev/sda"
kernel_nights = "odd"
"""


def test_the_example_file_is_valid(settings: Settings) -> None:
    assert [host.name for host in settings.hosts] == ['pi5', 'pi4']
    assert settings.host('pi5').board is Board.Pi5
    assert settings.host('pi5').boots_from_nvme
    assert settings.host('pi4').kernel_nights is KernelNights.Odd
    assert not settings.host('pi4').boots_from_nvme


def test_optional_settings_have_defaults() -> None:
    settings = parse_settings(_VALID)
    host = settings.host('pi4')

    assert settings.site.wifi is None
    assert settings.dotfiles is None
    assert settings.user.identity_file is None
    assert (host.port, host.container_ports, host.wifi, host.clock_battery) == (22, (), False, False)


def test_paths_expand_the_home_directory() -> None:
    settings = parse_settings(f'{_VALID}[dotfiles]\npath = "~/personal/dotfiles"\ncommit = "{"0" * 40}"\n')

    assert settings.dotfiles is not None
    assert settings.dotfiles.path == Path.home() / 'personal/dotfiles'


@pytest.mark.parametrize(
    ('old', 'new', 'message'),
    [
        ('name = "alice"', 'name = "Alice"', 'user.name must be a lower-case account name'),
        ('name = "alice"', 'name = "root"', 'user.name must not be root'),
        ('name = "alice"', '', 'user.name is missing'),
        ('"Alice Example"', '"Alice:x:0"', 'user.full_name must be a name without colons'),
        (_KEY, 'not a key', "user.authorized_keys must be public keys, not 'not a key'"),
        (f'"{_KEY}"', '', 'user.authorized_keys must hold at least one public key'),
        (_KEY, _KEY.replace(' alice', r'\nssh-rsa AAAA alice'), 'user.authorized_keys must be public keys'),
        ('Europe/Bucharest', 'Europe/Nowhere', 'site.time_zone must be a time zone'),
        ('"pi4"\ndisk', '"pi3"\ndisk', "hosts.pi4.board must be one of 'pi4', 'pi5', 'virtual', not 'pi3'"),
        ('/dev/sda', '/dev/sda1', 'hosts.pi4.disk must be a whole disk'),
        ('/dev/sda', '/dev/nvme0n1', 'hosts.pi4.disk is an NVMe drive'),
        ('"odd"', '"odd"\nwifi = true', 'hosts.pi4.wifi is on'),
        ('"odd"', '"odd"\nwifi = 1', 'hosts.pi4.wifi must be a boolean'),
        ('"odd"', '"odd"\nport = true', 'hosts.pi4.port must be a whole number'),
        ('"odd"', '"odd"\nport = 0', 'hosts.pi4.port must be a port number, not 0'),
        ('"odd"', '"odd"\ncontainer_ports = [80, 70000]', 'hosts.pi4.container_ports must be port numbers, not 70000'),
        ('"odd"', '"odd"\ncontainer_ports = ["80"]', 'hosts.pi4.container_ports must hold only whole numbers'),
        ('"odd"', '"odd"\nkernel_night = "even"', 'unknown settings: hosts.pi4.kernel_night'),
        ('[hosts.pi4]', '[hosts.Pi_4]', "'Pi_4' is not a host name"),
        ('[site]', '[site', 'not valid TOML'),
    ],
)
def test_a_wrong_value_is_reported_by_name(old: str, new: str, message: str) -> None:
    assert _VALID.count(old) == 1

    with pytest.raises(SettingsError, match=re.escape(message)):
        parse_settings(_VALID.replace(old, new))


def test_an_unknown_host_lists_the_known_ones(settings: Settings) -> None:
    with pytest.raises(SettingsError, match=r"no host called 'pi3'; hosts.toml has: pi5, pi4"):
        settings.host('pi3')


def test_a_missing_file_says_what_to_copy(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match=r'copy hosts\.example\.toml to hosts\.toml'):
        load_settings(tmp_path / 'hosts.toml')


def test_a_key_may_be_of_any_type() -> None:
    assert parse_settings(_VALID.replace(_KEY, _P384_KEY)).user.authorized_keys == (_P384_KEY,)


@pytest.mark.parametrize(
    'key',
    [
        # The end was not copied, at a place that is still valid base64.
        'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFB9lb3W+FyecjxSl0y7KpUOEQLLWdxvMFaK84nG',
        'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5',
        'ssh-rsa A',
        # A key of another type.
        'ssh-rsa AAAAC3NzaC1lZDI1NTE5AAAAIFB9lb3W+FyecjxSl0y7KpUOEQLLWdxvMFaK84nGTdOm',
        # One of the unused bits is set.
        _P384_KEY.replace('A==', 'B=='),
    ],
)
def test_a_damaged_key_cannot_lock_the_user_out(key: str) -> None:
    with pytest.raises(SettingsError, match=r'user\.authorized_keys must be public keys'):
        parse_settings(_VALID.replace(_KEY, key))
