# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reads and validates `hosts.toml`, the description of the user, the network, and the Raspberry Pis.

Every mistake is reported by the full name of its key, because a wrong value would otherwise surface only on a Raspberry
Pi that is already half configured.
"""

from collections import Counter
from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Final, NamedTuple, TypeIs, final

import base64
import binascii
import enum
import ipaddress
import re
import tomllib
import zoneinfo

from rpi.errors import RpiError


__all__ = [
    'FAN_STEPS',
    'Board',
    'ConnectorFan',
    'Destination',
    'DotfilesSettings',
    'Fan',
    'FanStep',
    'HostSettings',
    'KernelNights',
    'PoeFan',
    'PwmFan',
    'Settings',
    'SettingsError',
    'SiteSettings',
    'SwitchedFan',
    'UserSettings',
    'WifiSettings',
    'load_settings',
    'parse_settings',
]

# As many speeds as the kernel knows for a fan, apart from off.
FAN_STEPS: Final[int] = 4


@final
class SettingsError(RpiError):
    """`hosts.toml` is missing, is not valid TOML, or holds a value that cannot work."""


@final
class Board(enum.StrEnum):
    """The hardware a host runs on."""

    Rpi4 = 'rpi4'
    Rpi5 = 'rpi5'
    Virtual = 'virtual'  # The QEMU machine of the tests.

    @property
    def model(self) -> str:
        """The name of the hardware for people. A Raspberry Pi starts the name it reports with it."""
        match self:
            case Board.Rpi4:
                return 'Raspberry Pi 4'
            case Board.Rpi5:
                return 'Raspberry Pi 5'
            case Board.Virtual:
                return 'Virtual machine'

    @property
    def has_power_button(self) -> bool:
        """Whether the board has a button that the system can react to."""
        match self:
            case Board.Rpi5 | Board.Virtual:
                return True
            case Board.Rpi4:
                return False


@final
class KernelNights(enum.StrEnum):
    """The nights on which a host may upgrade its kernel: every one, or those with an even or an odd date."""

    Every = 'every'
    Even = 'even'
    Odd = 'odd'


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class UserSettings:
    """The account that owns the Raspberry Pis."""

    name: Final[str]
    full_name: Final[str]
    authorized_keys: Final[tuple[str, ...]]
    identity_file: Final[Path | None]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class WifiSettings:
    """The wireless network. Its passphrase is in the Keychain."""

    ssid: Final[str]
    country: Final[str]
    wpa3_only: Final[bool]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class SiteSettings:
    """What all hosts share because they are in one place."""

    time_zone: Final[str]
    wifi: Final[WifiSettings | None]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class DotfilesSettings:
    """The checkout and the commit from which the shell configuration is copied."""

    path: Final[Path]
    commit: Final[str]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class FanStep:
    """How fast a fan runs from a temperature on."""

    temperature: Final[int]  # In degrees Celsius.
    speed: Final[int]  # In percent.


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class ConnectorFan:
    """A fan on the fan connector of a Raspberry Pi 5. Without a curve, it keeps the one of the firmware."""

    curve: Final[tuple[FanStep, ...]]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class SwitchedFan:
    """A fan that a GPIO pin turns on at a temperature in degrees Celsius, and off again when it is 10 degrees lower."""

    pin: Final[int]
    temperature: Final[int]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class PwmFan:
    """A fan whose speed a GPIO pin of a Raspberry Pi 4 sets. Without a curve, it keeps the one of the kernel."""

    pin: Final[int]
    curve: Final[tuple[FanStep, ...]]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class PoeFan:
    """The fan of a PoE or PoE+ HAT, which runs faster from each temperature on. The HAT decides how fast."""

    temperatures: Final[tuple[int, ...]]  # In degrees Celsius.


type Fan = ConnectorFan | SwitchedFan | PwmFan | PoeFan


@final
class Destination(NamedTuple):
    """An address of a host, and all that can be typed after `ssh` to get there, the address among it."""

    address: str
    names: tuple[str, ...]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class HostSettings:
    """One Raspberry Pi."""

    name: Final[str]
    # No command does anything with a machine that is switched off.
    enabled: Final[bool]
    address: Final[str]
    port: Final[int]
    board: Final[Board]
    disk: Final[str]
    container_ports: Final[tuple[int, ...]]
    # What hosts.toml says. `Settings.kernel_nights_of` decides where it says nothing.
    kernel_nights: Final[KernelNights | None]
    clock_battery: Final[bool]
    wifi: Final[bool]
    fan: Final[Fan | None]
    # The ones that the router and Tailscale are expected to give to it, besides `address`.
    wifi_address: Final[str | None]
    tailscale_address: Final[str | None]
    # What the router calls `address` and `wifi_address`.
    router_name: Final[str | None]
    wifi_router_name: Final[str | None]

    @property
    def label(self) -> str:
        """The name for messages. It starts with the model, because a message starts with a capital letter."""
        return f'{self.board.model} ({self.name})'

    @property
    def tailscale_tag(self) -> str:
        """The tag by which the access rules of Tailscale know it. It comes from the key with which it joins."""
        return f'tag:{self.name}'

    @property
    def destinations(self) -> tuple[Destination, ...]:
        """Every address that `ssh` on the Mac can connect to, the one that this project uses first."""
        destinations: Final[list[Destination]] = [
            # The address may be a name itself, also one of the other two.
            Destination(address=self.address, names=_unique(self.name, self.address, self.router_name))
        ]

        if self.wifi_address is not None:
            names: Final[tuple[str, ...]] = _unique(self.wifi_address, self.wifi_router_name)
            destinations.append(Destination(address=self.wifi_address, names=names))

        if self.tailscale_address is not None:
            destinations.append(Destination(address=self.tailscale_address, names=(self.tailscale_address,)))

        return tuple(destinations)

    @property
    def boots_from_nvme(self) -> bool:
        """Whether the system disk is behind the PCIe connector, which the firmware leaves off by default."""
        return self.disk.startswith('/dev/nvme')


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Settings:
    """The whole of `hosts.toml`."""

    user: Final[UserSettings]
    site: Final[SiteSettings]
    dotfiles: Final[DotfilesSettings | None]
    hosts: Final[tuple[HostSettings, ...]]

    @property
    def enabled_hosts(self) -> tuple[HostSettings, ...]:
        """The hosts that are switched on, of which there is at least one."""
        return tuple(host for host in self.hosts if host.enabled)

    def short_label(self, host: HostSettings) -> str:
        """Return the model of `host`, followed by its name only if another host has the same model."""
        is_unique: Final[bool] = sum(other.board is host.board for other in self.hosts) == 1

        return host.board.model if is_unique else host.label

    def kernel_nights_of(self, host: HostSettings) -> KernelNights:
        """Return the nights on which `host`, which must be switched on, may upgrade its kernel.

        A bad kernel must not reach every host in one night. So those for which hosts.toml says nothing take turns, and
        only a host that is alone does not wait for its security updates.
        """
        if host.kernel_nights is not None:
            return host.kernel_nights

        if len(self.enabled_hosts) == 1:
            return KernelNights.Every

        counts: Final[Counter[KernelNights | None]] = Counter(other.kernel_nights for other in self.enabled_hosts)
        chosen: Final[dict[str, KernelNights]] = {}

        for other in self.enabled_hosts:
            if other.kernel_nights is None:
                # The first of the two if both have as many hosts.
                nights = min((KernelNights.Even, KernelNights.Odd), key=lambda parity: counts[parity])
                counts[nights] += 1
                chosen[other.name] = nights

        return chosen[host.name]

    def host(self, name: str) -> HostSettings:
        """Return the host called `name`, to do something with it.

        Raises:
            SettingsError: No host has that name, or it is switched off.
        """
        for host in self.hosts:
            if host.name == name:
                if not host.enabled:
                    message = f'{host.label} is switched off; set enabled = true for it in hosts.toml'
                    raise SettingsError(message)

                return host

        known: Final[str] = ', '.join(host.name for host in self.hosts)
        message = f'There is no host called {name!r}; hosts.toml has: {known}'
        raise SettingsError(message)


@final
class _FanType(enum.StrEnum):
    """What `type` in the table of a fan can be."""

    Connector = 'connector'
    Switched = 'switched'
    Pwm = 'pwm'
    Poe = 'poe'


_HOST_NAME: Final[re.Pattern[str]] = re.compile(r'[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?')
_ADDRESS: Final[re.Pattern[str]] = re.compile(r'[A-Za-z0-9:][A-Za-z0-9.:-]*')
_USER_NAME: Final[re.Pattern[str]] = re.compile(r'[a-z_][a-z0-9_-]{0,31}')
# A colon would start the next field of /etc/passwd.
_FULL_NAME: Final[re.Pattern[str]] = re.compile(r'[^:\x00-\x1f\x7f]+')
_COUNTRY: Final[re.Pattern[str]] = re.compile(r'[A-Z]{2}')
_COMMIT: Final[re.Pattern[str]] = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
_DISK: Final[re.Pattern[str]] = re.compile(r'/dev/(mmcblk[0-9]|nvme[0-9]n[0-9]|sd[a-z]|vd[a-z])')
_PUBLIC_KEY: Final[re.Pattern[str]] = re.compile(
    r'(?P<type>ssh-mldsa87-p384|ssh-mldsa44-ed25519|ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)'
    r'|sk-ssh-ed25519@openssh\.com) (?P<key>[A-Za-z0-9+/]+={0,2})( [^\x00-\x1f\x7f]*)?'
)
# RFC 4251 writes the length of every field in front of it.
_LENGTH_BYTES: Final[int] = 4
_LONGEST_SSID: Final[int] = 32
_HIGHEST_PORT: Final[int] = 65_535
_SSH_PORT: Final[int] = 22

_FAN_BOARDS: Final[frozendict[_FanType, tuple[Board, ...]]] = frozendict(
    {
        _FanType.Connector: (Board.Rpi5,),
        _FanType.Switched: (Board.Rpi4, Board.Rpi5),
        # The kernel's description of this fan names the pins in a way that only a Raspberry Pi 4 understands.
        _FanType.Pwm: (Board.Rpi4,),
        _FanType.Poe: (Board.Rpi4,),
    }
)
# The first two pins are for the memory of a HAT.
_FAN_PINS: Final[range] = range(2, 28)
# The pins on which the hardware can set a speed.
_PWM_PINS: Final[frozenset[int]] = frozenset({12, 13, 18, 19})
# A Raspberry Pi slows itself down from 80 degrees on, so a fan that starts later would be of no use.
_FAN_TEMPERATURES: Final[range] = range(30, 81)
_TEMPERATURE_FORM: Final[str] = 'degrees Celsius from 30 to 80'
_FAN_SPEEDS: Final[range] = range(1, 101)


@final
class _Table:
    """One TOML table, whose keys are taken one at a time so that the ones left over can be reported as unknown."""

    def __init__(self, values: Mapping[str, object], *, path: str) -> None:
        self._remaining: Final[dict[str, object]] = dict(values)
        self._path: Final[str] = path

    def name_of(self, key: str) -> str:
        """Return the full name of `key`, for messages."""
        return f'{self._path}.{key}' if self._path else key

    def take[Value](self, key: str, kind: type[Value], *, default: Value | None = None) -> Value:
        """Remove and return the value of `key`, or `default` if the key is absent.

        Raises:
            SettingsError: The key is absent and has no default, or its value is not a `kind`.
        """
        if key not in self._remaining:
            if default is None:
                message = f'{self.name_of(key)} is missing'
                raise SettingsError(message)

            return default

        value: Final[object] = self._remaining.pop(key)

        if not _is_exactly(value, kind):
            message = f'{self.name_of(key)} must be a {_TOML_NAMES[kind]}'
            raise SettingsError(message)

        return value

    def take_text(self, key: str, *, form: re.Pattern[str], expected: str) -> str:
        """Remove and return the string `key`, which must match `form` as a whole.

        Raises:
            SettingsError: The key is absent, is not a string, or does not match.
        """
        value: Final[str] = self.take(key, str)

        if form.fullmatch(value) is None:
            message: Final[str] = f'{self.name_of(key)} must be {expected}, not {value!r}'
            raise SettingsError(message)

        return value

    def take_choice[Choice: enum.StrEnum](self, key: str, choices: type[Choice]) -> Choice:
        """Remove and return the string `key` as a member of `choices`.

        Raises:
            SettingsError: The key is absent, or its value is not one of the choices.
        """
        value: Final[str] = self.take(key, str)

        try:
            return choices(value)
        except ValueError:
            known: Final[str] = ', '.join(repr(choice.value) for choice in choices)
            message: Final[str] = f'{self.name_of(key)} must be one of {known}, not {value!r}'
            raise SettingsError(message) from None

    def take_optional_choice[Choice: enum.StrEnum](self, key: str, choices: type[Choice]) -> Choice | None:
        """Remove and return the string `key` as a member of `choices`, or None if it is absent.

        Raises:
            SettingsError: The value is not one of the choices.
        """
        return self.take_choice(key, choices) if key in self._remaining else None

    def take_table(self, key: str) -> _Table:
        """Remove and return the table `key`.

        Raises:
            SettingsError: The key is absent or is not a table.
        """
        return _Table(self.take(key, dict), path=self.name_of(key))

    def take_optional_table(self, key: str) -> _Table | None:
        """Remove and return the table `key`, or None if it is absent.

        Raises:
            SettingsError: The key is not a table.
        """
        return self.take_table(key) if key in self._remaining else None

    def keys(self) -> tuple[str, ...]:
        """Return the keys not taken yet."""
        return tuple(self._remaining)

    def finish(self) -> None:
        """Check that every key was taken.

        Raises:
            SettingsError: Keys are left over, which usually means a spelling mistake.
        """
        if self._remaining:
            names: Final[str] = ', '.join(self.name_of(key) for key in self._remaining)
            message: Final[str] = f'these settings are unknown: {names}'
            raise SettingsError(message)


_TOML_NAMES: Final[frozendict[type, str]] = frozendict(
    {
        bool: 'boolean',
        dict: 'table',
        int: 'whole number',
        list: 'list',
        str: 'string',
    }
)


def load_settings(path: Path) -> Settings:
    """Read and validate the settings file at `path`.

    Raises:
        SettingsError: The file is missing, is not valid TOML, or holds a wrong value.
    """
    try:
        text: Final[str] = path.read_text()
    except FileNotFoundError:
        message = f'The file {path} does not exist; copy hosts.example.toml to {path.name} and fill it in'
        raise SettingsError(message) from None

    try:
        return parse_settings(text)
    except SettingsError as error:
        # So what the parser says goes on in the middle of a sentence.
        message = f'In {path.name}, {error}'
        raise SettingsError(message) from None


def parse_settings(text: str) -> Settings:
    """Validate settings given as TOML text.

    Raises:
        SettingsError: The text is not valid TOML or holds a wrong value.
    """
    try:
        root: Final[_Table] = _Table(tomllib.loads(text), path='')
    except tomllib.TOMLDecodeError as error:
        message: Final[str] = f'the text is not valid TOML: {error}'
        raise SettingsError(message) from None

    user: Final[UserSettings] = _parse_user(root.take_table('user'))
    site: Final[SiteSettings] = _parse_site(root.take_table('site'))
    dotfiles_table: Final[_Table | None] = root.take_optional_table('dotfiles')
    dotfiles: Final[DotfilesSettings | None] = None if dotfiles_table is None else _parse_dotfiles(dotfiles_table)
    hosts: Final[tuple[HostSettings, ...]] = _parse_hosts(root.take_table('hosts'), site=site)
    root.finish()

    return Settings(user=user, site=site, dotfiles=dotfiles, hosts=hosts)


def _parse_user(table: _Table) -> UserSettings:
    keys: Final[tuple[str, ...]] = _take_list(table, 'authorized_keys', str)

    if not keys:
        message = f'{table.name_of("authorized_keys")} must hold at least one public key'
        raise SettingsError(message)

    _require_all(keys, _is_public_key, name=table.name_of('authorized_keys'), expected='public keys')
    identity_file: Final[str] = table.take('identity_file', str, default='')
    user: Final[UserSettings] = UserSettings(
        name=table.take_text('name', form=_USER_NAME, expected='a lower-case account name'),
        full_name=table.take_text('full_name', form=_FULL_NAME, expected='a name without colons'),
        authorized_keys=keys,
        identity_file=Path(identity_file).expanduser() if identity_file else None,
    )

    if user.name == 'root':
        message = f'{table.name_of("name")} must not be root, which cannot log in'
        raise SettingsError(message)

    table.finish()

    return user


def _parse_site(table: _Table) -> SiteSettings:
    time_zone: Final[str] = table.take('time_zone', str)

    if time_zone not in zoneinfo.available_timezones():
        message = f'{table.name_of("time_zone")} must be a time zone such as "Europe/Bucharest", not {time_zone!r}'
        raise SettingsError(message)

    wifi_table: Final[_Table | None] = table.take_optional_table('wifi')
    wifi: Final[WifiSettings | None] = None if wifi_table is None else _parse_wifi(wifi_table)
    table.finish()

    return SiteSettings(time_zone=time_zone, wifi=wifi)


def _parse_wifi(table: _Table) -> WifiSettings:
    ssid: Final[str] = table.take('ssid', str)

    if not 1 <= len(ssid.encode()) <= _LONGEST_SSID:
        message: Final[str] = f'{table.name_of("ssid")} must be 1 to {_LONGEST_SSID} bytes long'
        raise SettingsError(message)

    country: Final[str] = table.take_text('country', form=_COUNTRY, expected='two capital letters, such as "RO"')
    wpa3_only: Final[bool] = table.take('wpa3_only', bool, default=False)
    table.finish()

    return WifiSettings(ssid=ssid, country=country, wpa3_only=wpa3_only)


def _parse_dotfiles(table: _Table) -> DotfilesSettings:
    dotfiles: Final[DotfilesSettings] = DotfilesSettings(
        path=Path(table.take('path', str)).expanduser(),
        commit=table.take_text('commit', form=_COMMIT, expected='a full commit hash'),
    )
    table.finish()

    return dotfiles


def _parse_hosts(table: _Table, *, site: SiteSettings) -> tuple[HostSettings, ...]:
    names: Final[tuple[str, ...]] = table.keys()

    if not names:
        message = 'hosts must describe at least one Raspberry Pi'
        raise SettingsError(message)

    hosts: Final[tuple[HostSettings, ...]] = tuple(
        _parse_host(table.take_table(name), name=name, site=site) for name in names
    )

    if not any(host.enabled for host in hosts):
        message = 'every host has enabled = false; at least one must be switched on'
        raise SettingsError(message)

    _require_different_names(hosts)

    return hosts


def _require_different_names(hosts: Iterable[HostSettings]) -> None:
    # `ssh` would use the address and the host keys of the first host for every other one with the same name. It takes
    # capital letters for small ones.
    owners: Final[dict[str, str]] = {}

    for host in hosts:
        for destination in host.destinations:
            for name in dict.fromkeys(name.lower() for name in destination.names):
                if name in owners:
                    message = f'hosts.{host.name} uses {name}, which hosts.{owners[name]} uses already'
                    raise SettingsError(message)

                owners[name] = host.name


def _unique(*names: str | None) -> tuple[str, ...]:
    return tuple(dict.fromkeys(name for name in names if name is not None))


def _parse_host(table: _Table, *, name: str, site: SiteSettings) -> HostSettings:
    if _HOST_NAME.fullmatch(name) is None:
        message = f'{name!r} is not a host name; use lower-case letters, digits, and hyphens'
        raise SettingsError(message)

    ports: Final[tuple[int, ...]] = _take_list(table, 'container_ports', int, default=[])
    _require_all(ports, _is_port, name=table.name_of('container_ports'), expected='port numbers')
    board: Final[Board] = table.take_choice('board', Board)
    fan_table: Final[_Table | None] = table.take_optional_table('fan')

    host: Final[HostSettings] = HostSettings(
        name=name,
        enabled=table.take('enabled', bool, default=True),
        address=table.take_text('address', form=_ADDRESS, expected='a host name or an IP address'),
        port=table.take('port', int, default=_SSH_PORT),
        board=board,
        disk=table.take_text('disk', form=_DISK, expected='a whole disk, such as "/dev/nvme0n1"'),
        container_ports=ports,
        kernel_nights=table.take_optional_choice('kernel_nights', KernelNights),
        clock_battery=table.take('clock_battery', bool, default=False),
        wifi=table.take('wifi', bool, default=False),
        fan=None if fan_table is None else _parse_fan(fan_table, board=board),
        wifi_address=_take_ipv4_address(table, 'wifi_address'),
        tailscale_address=_take_ipv4_address(table, 'tailscale_address'),
        router_name=_take_name(table, 'router_name'),
        wifi_router_name=_take_name(table, 'wifi_router_name'),
    )
    _require_all((host.port,), _is_port, name=table.name_of('port'), expected='a port number')

    if host.wifi and site.wifi is None:
        message = f'{table.name_of("wifi")} is on, but site.wifi does not describe the network'
        raise SettingsError(message)

    if host.wifi_address is not None and not host.wifi:
        message = f'{table.name_of("wifi_address")} needs wifi = true'
        raise SettingsError(message)

    if host.wifi_router_name is not None and host.wifi_address is None:
        message = f'{table.name_of("wifi_router_name")} needs wifi_address'
        raise SettingsError(message)

    if host.boots_from_nvme and host.board is Board.Rpi4:
        message = f'{table.name_of("disk")} is an NVMe drive, which a {Board.Rpi4.model} cannot have'
        raise SettingsError(message)

    table.finish()

    return host


def _take_name(table: _Table, key: str) -> str | None:
    value: Final[str] = table.take(key, str, default='')

    if value and _HOST_NAME.fullmatch(value) is None:
        message: Final[str] = f'{table.name_of(key)} must be a host name without a domain, not {value!r}'
        raise SettingsError(message)

    return value or None


def _take_ipv4_address(table: _Table, key: str) -> str | None:
    # Not a name, because `rpi check` compares it with what the interface has.
    value: Final[str] = table.take(key, str, default='')

    if not value:
        return None

    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError:
        message: Final[str] = f'{table.name_of(key)} must be an IPv4 address, not {value!r}'
        raise SettingsError(message) from None


def _parse_fan(table: _Table, *, board: Board) -> Fan:
    fan_type: Final[_FanType] = table.take_choice('type', _FanType)
    boards: Final[tuple[Board, ...]] = _FAN_BOARDS[fan_type]

    if board not in boards:
        known: Final[str] = ' or '.join(repr(known.value) for known in boards)
        message: Final[str] = f'{table.name_of("type")} is {fan_type.value!r}, which needs the board {known}'
        raise SettingsError(message)

    fan: Final[Fan] = _take_fan(table, fan_type)
    table.finish()

    return fan


def _take_fan(table: _Table, fan_type: _FanType) -> Fan:
    match fan_type:
        case _FanType.Connector:
            return ConnectorFan(curve=_take_curve(table))
        case _FanType.Switched:
            return SwitchedFan(
                pin=_take_number(table, 'pin', _FAN_PINS, expected='a GPIO number from 2 to 27'),
                temperature=_take_temperature(table),
            )
        case _FanType.Pwm:
            return PwmFan(
                pin=_take_number(table, 'pin', _PWM_PINS, expected='GPIO 12, 13, 18, or 19'), curve=_take_curve(table)
            )
        case _FanType.Poe:
            return PoeFan(temperatures=_take_temperatures(table))


def _take_curve(table: _Table) -> tuple[FanStep, ...]:
    name: Final[str] = table.name_of('curve')
    steps: Final[tuple[FanStep, ...]] = tuple(
        _parse_step(_Table(values, path=f'{name}[{index}]'))
        for index, values in enumerate(_take_list(table, 'curve', dict, default=[]))
    )

    if len(steps) > FAN_STEPS:
        message = f'{name} must have at most {FAN_STEPS} steps'
        raise SettingsError(message)

    if any(later.temperature <= step.temperature or later.speed < step.speed for step, later in pairwise(steps)):
        message = f'{name} must get hotter with each step, and never slower'
        raise SettingsError(message)

    return steps


def _parse_step(table: _Table) -> FanStep:
    step: Final[FanStep] = FanStep(
        temperature=_take_temperature(table),
        speed=_take_number(table, 'speed', _FAN_SPEEDS, expected='a percentage from 1 to 100'),
    )
    table.finish()

    return step


def _take_temperatures(table: _Table) -> tuple[int, ...]:
    name: Final[str] = table.name_of('temperatures')
    temperatures: Final[tuple[int, ...]] = _take_list(table, 'temperatures', int)
    _require_all(temperatures, _FAN_TEMPERATURES.__contains__, name=name, expected=_TEMPERATURE_FORM)

    if len(temperatures) != FAN_STEPS or any(later <= earlier for earlier, later in pairwise(temperatures)):
        message: Final[str] = f'{name} must hold {FAN_STEPS} temperatures, each higher than the one before'
        raise SettingsError(message)

    return temperatures


def _take_temperature(table: _Table) -> int:
    return _take_number(table, 'temperature', _FAN_TEMPERATURES, expected=_TEMPERATURE_FORM)


def _take_number(table: _Table, key: str, choices: Container[int], *, expected: str) -> int:
    number: Final[int] = table.take(key, int)
    _require_all((number,), choices.__contains__, name=table.name_of(key), expected=expected)

    return number


def _take_list[Item](
    table: _Table, key: str, kind: type[Item], *, default: Sequence[Item] | None = None
) -> tuple[Item, ...]:
    values: Final[list[object]] = table.take(key, list, default=None if default is None else list(default))
    items: Final[list[Item]] = []

    for value in values:
        if not _is_exactly(value, kind):
            message = f'{table.name_of(key)} must hold only {_TOML_NAMES[kind]}s'
            raise SettingsError(message)

        items.append(value)

    return tuple(items)


def _require_all[Item](items: Iterable[Item], check: Callable[[Item], bool], *, name: str, expected: str) -> None:
    for item in items:
        if not check(item):
            message = f'{name} must be {expected}, not {item!r}'
            raise SettingsError(message)


def _is_exactly[Value](value: object, kind: type[Value]) -> TypeIs[Value]:
    # Python counts True and False as integers, and TOML does not.
    return isinstance(value, kind) and (kind is bool or not isinstance(value, bool))


def _is_public_key(text: str) -> bool:
    # A key that lost its end while it was copied must not get through: it would replace the ones that work, and nobody
    # could log in any more.
    match: Final[re.Match[str] | None] = _PUBLIC_KEY.fullmatch(text)

    if match is None:
        return False

    try:
        # Canonical, because OpenSSH refuses a key in which the unused bits of the last character are set.
        remaining = base64.b64decode(match['key'], canonical=True, validate=True)
    except binascii.Error:
        return False

    # The first field repeats the type, and the others are the key itself.
    fields: Final[list[bytes]] = []

    while remaining:
        length = int.from_bytes(remaining[:_LENGTH_BYTES])
        field = remaining[_LENGTH_BYTES : _LENGTH_BYTES + length]
        remaining = remaining[_LENGTH_BYTES + length :]

        if len(field) != length or not field:
            return False

        fields.append(field)

    return len(fields) > 1 and fields[0] == match['type'].encode()


def _is_port(number: int) -> bool:
    return 1 <= number <= _HIGHEST_PORT
