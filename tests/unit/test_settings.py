# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable
from pathlib import Path
from typing import Final

import copy
import json
import re

import pytest

from rpi.settings import (
    Board,
    ConnectorFan,
    Fan,
    FanStep,
    HostSettings,
    KernelNights,
    PoeFan,
    PwmFan,
    Settings,
    SettingsError,
    SwitchedFan,
    load_settings,
    parse_settings,
)


_EXAMPLE: Final[Path] = Path(__file__).parents[2] / 'hosts.example.toml'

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

[hosts.rpi4]
address = "192.168.1.4"
board = "rpi4"
disk = "/dev/sda"
kernel_nights = "odd"
"""
_CURVE: Final[str] = 'curve = [{ temperature = 50, speed = 30 }, { temperature = 60, speed = 100 }]'


def test_the_example_file_is_valid(settings: Settings) -> None:
    assert [host.name for host in settings.hosts] == ['rpi5', 'rpi4']
    assert settings.host('rpi5').board is Board.Rpi5
    assert settings.host('rpi5').boots_from_nvme
    assert not settings.host('rpi4').boots_from_nvme


def test_the_example_file_fits_every_setup(switch_on: Callable[..., Settings]) -> None:
    both: Final[Settings] = switch_on('rpi5', 'rpi4')

    assert both.kernel_nights_of(both.host('rpi5')) is KernelNights.Even
    assert both.kernel_nights_of(both.host('rpi4')) is KernelNights.Odd

    for name in ('rpi5', 'rpi4'):
        alone = switch_on(name)

        assert alone.kernel_nights_of(alone.host(name)) is KernelNights.Every


def test_optional_settings_have_defaults() -> None:
    settings = parse_settings(_VALID.replace('kernel_nights = "odd"\n', ''))
    host = settings.host('rpi4')

    assert settings.site.wifi is None
    assert settings.dotfiles is None
    assert settings.user.identity_file is None
    assert (host.port, host.container_ports, host.wifi, host.clock_battery) == (22, (), False, False)
    assert host.fan is None
    assert host.enabled
    assert host.kernel_nights is None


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
        ('"rpi4"\ndisk', '"rpi3"\ndisk', "hosts.rpi4.board must be one of 'rpi4', 'rpi5', 'virtual', not 'rpi3'"),
        ('/dev/sda', '/dev/sda1', 'hosts.rpi4.disk must be a whole disk'),
        ('/dev/sda', '/dev/nvme0n1', 'hosts.rpi4.disk is an NVMe drive'),
        ('"odd"', '"odd"\nwifi = true', 'hosts.rpi4.wifi is on'),
        ('"odd"', '"odd"\nenabled = false', 'every host has enabled = false; at least one must be switched on'),
        ('"odd"', '"odd"\nenabled = "no"', 'hosts.rpi4.enabled must be a boolean'),
        ('"odd"', '"odd"\nwifi = 1', 'hosts.rpi4.wifi must be a boolean'),
        ('"odd"', '"odd"\nwifi_address = "192.168.1.5"', 'hosts.rpi4.wifi_address needs wifi = true'),
        ('"odd"', '"odd"\nwifi_address = "rpi4-wifi"', "wifi_address must be an IPv4 address, not 'rpi4-wifi'"),
        ('"odd"', '"odd"\ntailscale_address = "fd7a::1"', "tailscale_address must be an IPv4 address, not 'fd7a::1'"),
        (
            '"odd"',
            '"odd"\ntailscale_address = "192.168.1.4"',
            'hosts.rpi4 uses 192.168.1.4, which hosts.rpi4 uses already',
        ),
        (
            '"odd"',
            '"odd"\nrouter_name = "rpi4.lan"',
            "rpi4.router_name must be a host name without a domain, not 'rpi4.lan'",
        ),
        ('"odd"', '"odd"\nwifi_router_name = "rpi4-wifi"', 'hosts.rpi4.wifi_router_name needs wifi_address'),
        ('"odd"', '"odd"\nport = true', 'hosts.rpi4.port must be a whole number'),
        ('"odd"', '"odd"\nport = 0', 'hosts.rpi4.port must be a port number, not 0'),
        ('"odd"', '"odd"\ncontainer_ports = [80, 70000]', 'hosts.rpi4.container_ports must be port numbers, not 70000'),
        ('"odd"', '"odd"\ncontainer_ports = ["80"]', 'hosts.rpi4.container_ports must hold only whole numbers'),
        ('"odd"', '"odd"\nkernel_night = "even"', 'these settings are unknown: hosts.rpi4.kernel_night'),
        ('"odd"', '"never"', "hosts.rpi4.kernel_nights must be one of 'every', 'even', 'odd', not 'never'"),
        ('[hosts.rpi4]', '[hosts.Rpi_4]', "'Rpi_4' is not a host name"),
        ('[site]', '[site', 'not valid TOML'),
    ],
)
def test_a_wrong_value_is_reported_by_name(old: str, new: str, message: str) -> None:
    assert _VALID.count(old) == 1

    with pytest.raises(SettingsError, match=re.escape(message)):
        parse_settings(_VALID.replace(old, new))


@pytest.mark.parametrize(
    ('rpi4', 'rpi5', 'name'),
    [
        ({}, {'address': '192.168.1.4'}, '192.168.1.4'),
        ({}, {'wifi_address': '192.168.1.4'}, '192.168.1.4'),
        ({}, {'address': 'rpi4'}, 'rpi4'),
        ({'address': 'rpi5'}, {}, 'rpi5'),
        ({'router_name': 'attic'}, {'router_name': 'attic'}, 'attic'),
        ({'router_name': 'attic'}, {'wifi_address': '192.168.1.6', 'wifi_router_name': 'attic'}, 'attic'),
        ({}, {'router_name': 'rpi4'}, 'rpi4'),
        # ssh does not tell capital letters from small ones.
        ({'router_name': 'attic'}, {'address': 'Attic'}, 'attic'),
        # Two addresses of one host.
        ({}, {'router_name': 'attic', 'wifi_address': '192.168.1.6', 'wifi_router_name': 'attic'}, 'attic'),
        # One that is switched off keeps its names.
        ({'enabled': False}, {'router_name': 'rpi4'}, 'rpi4'),
    ],
)
def test_no_name_leads_to_two_addresses(rpi4: dict[str, object], rpi5: dict[str, object], name: str) -> None:
    with pytest.raises(SettingsError, match=rf'uses {re.escape(name)}, which hosts\.rpi[45] uses already'):
        _parse_two(rpi4, rpi5)


@pytest.mark.parametrize('names', [{'router_name': 'rpi5'}, {'address': 'rpi5'}, {'address': 'a', 'router_name': 'a'}])
def test_one_address_may_have_the_same_name_twice(names: dict[str, object]) -> None:
    destination, *others = _parse_two({}, names).host('rpi5').destinations

    assert not others
    assert len(set(destination.names)) == len(destination.names)


def _parse_two(rpi4: dict[str, object], rpi5: dict[str, object]) -> Settings:
    head: Final[str] = _VALID[: _VALID.index('[hosts')]
    tables: Final[list[str]] = []

    for name, address, changes in (('rpi4', '192.168.1.4', rpi4), ('rpi5', '192.168.1.5', rpi5)):
        values = {'address': address, 'board': name, 'disk': '/dev/sda', 'wifi': 'wifi_address' in changes, **changes}
        lines = (f'{key} = {json.dumps(value)}\n' for key, value in values.items())
        tables.append(f'[hosts.{name}]\n{"".join(lines)}')

    return parse_settings(f'{head}[site.wifi]\nssid = "Example"\ncountry = "RO"\n{"".join(tables)}')


def test_an_unknown_host_lists_the_known_ones(settings: Settings) -> None:
    with pytest.raises(SettingsError, match=r"no host called 'rpi3'; hosts.toml has: rpi5, rpi4"):
        settings.host('rpi3')


def test_a_host_can_be_switched_off() -> None:
    settings: Final[Settings] = parse_settings(
        f'{_VALID}enabled = false\n{_VALID[_VALID.index("[hosts") :].replace("rpi4", "rpi5").replace("1.4", "1.5")}'
    )

    assert [host.name for host in settings.hosts] == ['rpi4', 'rpi5']
    assert [host.name for host in settings.enabled_hosts] == ['rpi5']
    assert settings.host('rpi5').enabled

    with pytest.raises(SettingsError, match=r'^Raspberry Pi 4 \(rpi4\) is switched off; set enabled = true for it'):
        settings.host('rpi4')


@pytest.mark.parametrize(
    ('given', 'chosen'),
    [
        # The nights in hosts.toml of each host that is switched on, and those that follow.
        ([None], ['every']),
        (['even'], ['even']),
        (['odd'], ['odd']),
        (['every'], ['every']),
        ([None, None], ['even', 'odd']),
        (['even', None], ['even', 'odd']),
        (['odd', None], ['odd', 'even']),
        ([None, 'even'], ['odd', 'even']),
        ([None, 'odd'], ['even', 'odd']),
        (['every', None], ['every', 'even']),
        ([None, 'every'], ['even', 'every']),
        (['even', 'even'], ['even', 'even']),
        ([None, None, None], ['even', 'odd', 'even']),
        ([None, 'even', None], ['odd', 'even', 'even']),
    ],
)
def test_hosts_take_turns_with_new_kernels(
    settings: Settings, host: HostSettings, given: list[str | None], chosen: list[str]
) -> None:
    hosts: Final[tuple[HostSettings, ...]] = tuple(
        copy.replace(host, name=f'rpi{index}', kernel_nights=None if nights is None else KernelNights(nights))
        for index, nights in enumerate(given)
    )
    # One that is switched off does not count.
    off: Final[HostSettings] = copy.replace(host, name='off', enabled=False, kernel_nights=KernelNights.Odd)
    all_of_them: Final[Settings] = copy.replace(settings, hosts=(off, *hosts))

    assert [all_of_them.kernel_nights_of(host) for host in hosts] == chosen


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


@pytest.mark.parametrize(
    ('board', 'table', 'fan'),
    [
        ('rpi5', 'type = "connector"', ConnectorFan(curve=())),
        (
            'rpi5',
            f'type = "connector"\n{_CURVE}',
            ConnectorFan(curve=(FanStep(temperature=50, speed=30), FanStep(temperature=60, speed=100))),
        ),
        ('rpi4', 'type = "switched"\npin = 14\ntemperature = 60', SwitchedFan(pin=14, temperature=60)),
        ('rpi5', 'type = "switched"\npin = 27\ntemperature = 80', SwitchedFan(pin=27, temperature=80)),
        ('rpi4', 'type = "pwm"\npin = 18', PwmFan(pin=18, curve=())),
        ('rpi4', 'type = "poe"\ntemperatures = [40, 45, 50, 55]', PoeFan(temperatures=(40, 45, 50, 55))),
    ],
)
def test_every_kind_of_fan_is_understood(board: str, table: str, fan: Fan) -> None:
    settings = parse_settings(f'{_VALID.replace('"rpi4"', f'"{board}"')}[hosts.rpi4.fan]\n{table}\n')

    assert settings.host('rpi4').fan == fan


@pytest.mark.parametrize(
    ('board', 'table', 'message'),
    [
        ('rpi4', 'pin = 14', 'hosts.rpi4.fan.type is missing'),
        ('rpi4', 'type = "usb"', "fan.type must be one of 'connector', 'switched', 'pwm', 'poe', not 'usb'"),
        ('rpi4', 'type = "connector"', "hosts.rpi4.fan.type is 'connector', which needs the board 'rpi5'"),
        ('rpi5', 'type = "pwm"\npin = 18', "hosts.rpi4.fan.type is 'pwm', which needs the board 'rpi4'"),
        ('rpi5', 'type = "poe"', "hosts.rpi4.fan.type is 'poe', which needs the board 'rpi4'"),
        ('virtual', 'type = "switched"', "hosts.rpi4.fan.type is 'switched', which needs the board 'rpi4' or 'rpi5'"),
        ('rpi4', 'type = "switched"\ntemperature = 60', 'hosts.rpi4.fan.pin is missing'),
        ('rpi4', 'type = "switched"\npin = 1\ntemperature = 60', 'fan.pin must be a GPIO number from 2 to 27, not 1'),
        ('rpi4', 'type = "switched"\npin = 14\ntemperature = 81', 'fan.temperature must be degrees Celsius from 30 to'),
        (
            'rpi4',
            f'type = "switched"\npin = 14\ntemperature = 60\n{_CURVE}',
            'these settings are unknown: hosts.rpi4.fan.curve',
        ),
        ('rpi4', 'type = "pwm"\npin = 14', 'hosts.rpi4.fan.pin must be GPIO 12, 13, 18, or 19, not 14'),
        ('rpi4', 'type = "pwm"\npin = 18\ncurve = [50]', 'hosts.rpi4.fan.curve must hold only tables'),
        ('rpi5', 'type = "connector"\ncurve = [{ speed = 30 }]', 'hosts.rpi4.fan.curve[0].temperature is missing'),
        (
            'rpi5',
            f'type = "connector"\n{_CURVE.replace("= 100", "= 101")}',
            'hosts.rpi4.fan.curve[1].speed must be a percentage from 1 to 100, not 101',
        ),
        (
            'rpi5',
            f'type = "connector"\n{_CURVE.replace("speed", "rpm")}',
            'hosts.rpi4.fan.curve[0].speed is missing',
        ),
        (
            'rpi5',
            f'type = "connector"\n{_CURVE.replace("= 60", "= 50")}',
            'hosts.rpi4.fan.curve must get hotter with each step',
        ),
        ('rpi5', f'type = "connector"\n{_CURVE.replace("= 100", "= 20")}', 'and never slower'),
        (
            'rpi5',
            f'type = "connector"\ncurve = [{", ".join(f"{{ temperature = {4 + n}0, speed = 50 }}" for n in range(5))}]',
            'hosts.rpi4.fan.curve must have at most 4 steps',
        ),
        ('rpi4', 'type = "poe"\ntemperatures = [40, 45, 50]', 'fan.temperatures must hold 4 temperatures'),
        ('rpi4', 'type = "poe"\ntemperatures = [40, 45, 45, 50]', 'each higher than the one before'),
        ('rpi4', 'type = "poe"\ntemperatures = [40, 45, 50, 90]', 'fan.temperatures must be degrees Celsius from 30'),
    ],
)
def test_a_fan_that_cannot_work_is_refused(board: str, table: str, message: str) -> None:
    with pytest.raises(SettingsError, match=re.escape(message)):
        parse_settings(f'{_VALID.replace('"rpi4"', f'"{board}"')}[hosts.rpi4.fan]\n{table}\n')


def test_the_fans_in_the_example_file_are_valid() -> None:
    lines = _EXAMPLE.read_text().splitlines()
    starts = [index for index, line in enumerate(lines) if re.fullmatch(r'# \[hosts\.rpi[45]\.fan\]', line)]

    for start in starts:
        # Up to the empty line after the example.
        table = '\n'.join(line.removeprefix('# ') for line in lines[start : [*lines, ''].index('', start)])
        board = 'rpi5' if 'rpi5' in lines[start] else 'rpi4'

        assert parse_settings(f'{_VALID.replace("rpi4", board)}{table}\n').host(board).fan is not None

    assert len(starts) == len(('connector', 'switched', 'pwm', 'poe'))


def test_a_label_names_the_model() -> None:
    settings: Final[Settings] = load_settings(_EXAMPLE)

    assert [host.label for host in settings.hosts] == ['Raspberry Pi 5 (rpi5)', 'Raspberry Pi 4 (rpi4)']


def test_the_short_label_has_the_name_only_where_it_is_needed() -> None:
    settings: Final[Settings] = load_settings(_EXAMPLE)
    rpi5, rpi4 = settings.hosts
    twins: Final[Settings] = copy.replace(settings, hosts=(rpi5, copy.replace(rpi5, name='attic'), rpi4))

    assert [settings.short_label(host) for host in settings.hosts] == ['Raspberry Pi 5', 'Raspberry Pi 4']
    assert [twins.short_label(host) for host in twins.hosts] == [
        'Raspberry Pi 5 (rpi5)',
        'Raspberry Pi 5 (attic)',
        'Raspberry Pi 4',
    ]
