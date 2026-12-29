# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Judges whether the bootloader of a Raspberry Pi can start from a drive, and decides on its settings.

The bootloader is in a chip on the board and has settings of its own. Linux sees drives that it cannot start from, so an
installation could end with a Raspberry Pi that stays silent.
"""

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final, final

import enum
import re

from rpi.settings import Board


__all__ = [
    'Attempt',
    'Bootloader',
    'Change',
    'Judgement',
    'Verdict',
    'cuts_power',
    'has_wanted_order',
    'judge_drive',
    'plan_change',
    'set_wanted_settings',
]

# Whatever follows these digits in BOOT_ORDER is never tried: stop, and start again from the right.
_LAST: Final[re.Pattern[str]] = re.compile(r'[ef]', re.IGNORECASE)

# What a Raspberry Pi 4 tries without the setting. Nothing says it for a Raspberry Pi 5.
_DEFAULT_ORDER_RPI4: Final[str] = '14'

# From the release notes in https://github.com/raspberrypi/rpi-eeprom.
_FIRST_WITH_NVME: Final[date] = date(2023, 11, 20)
_FIRST_WITH_LARGE_NVME_SECTORS: Final[date] = date(2025, 10, 8)

_USUAL_SECTOR_BYTES: Final[int] = 512
_CURRENT_FOR_USB: Final[int] = 5000

_SECTION: Final[re.Pattern[str]] = re.compile(r'\[(?P<name>.*)\]')
_SETTING: Final[re.Pattern[str]] = re.compile(r'^\s*(?P<name>\w+)\s*=\s*(?P<value>\S+)')

# This image tries every kind of drive that the board can have. The ones for USB and NVMe do too, but the SD card last.
_IMAGER_STEPS: Final[str] = (
    'write an SD card in Raspberry Pi Imager with Misc utility images > Bootloader for this board > SD Card Boot, '
    'start the Raspberry Pi from it until the green light blinks quickly, and try again'
)


@final
class _Drive(enum.StrEnum):
    """A kind of drive, as its digit in BOOT_ORDER, which the bootloader reads from the right to the left."""

    SdCard = '1'
    Usb = '4'
    Nvme = '6'


# What a person connects by hand comes before what is built in, so that a card or a stick can always take over.
_WANTED_ORDERS: Final[frozendict[Board, str]] = frozendict(
    {
        Board.Rpi4: f'{_Drive.SdCard}{_Drive.Usb}',
        Board.Rpi5: f'{_Drive.SdCard}{_Drive.Usb}{_Drive.Nvme}',
    }
)
# BOOT_ORDER has room for eight digits, and the last one starts the search again.
_MOST_MODES: Final[int] = 7

# With the value 1, a Raspberry Pi 5 uses almost no power after a shutdown, and its button still starts it. A Raspberry
# Pi 4 would need another setting for that as well, with which only a jumper could start it.
_POWER_SETTING: Final[str] = 'POWER_OFF_ON_HALT'


@final
class Change(enum.Enum):
    """What has to happen to the bootloader of a running Raspberry Pi."""

    Nothing = enum.auto()
    # Remove what an earlier change has left on the drive.
    CleanUp = enum.auto()
    Write = enum.auto()
    # Its settings are not known, and writing would lose them.
    Impossible = enum.auto()


@final
class Attempt(enum.StrEnum):
    """How an attempt to write the bootloader went. The Raspberry Pi keeps it in a file until it restarts."""

    Written = 'written'
    # The bootloader is newer than the one that Alpine has.
    Newer = 'newer'
    Unreadable = 'unreadable'


@final
class Verdict(enum.Enum):
    """Whether the Raspberry Pi can start from the drive, from the best answer to the worst."""

    Fine = enum.auto()
    Unknown = enum.auto()
    Impossible = enum.auto()


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Judgement:
    """A verdict, and what the user has to know about it."""

    verdict: Final[Verdict]
    explanation: Final[str] = ''


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Bootloader:
    """What a Raspberry Pi reports about its bootloader. Everything it does not report is None or empty."""

    built: Final[date | None]
    configuration: Final[str]
    # Whether a Raspberry Pi 4 knows USB drives.
    has_usb_support: Final[bool | None]
    supply_milliamperes: Final[int | None]

    @classmethod
    def from_facts(cls, facts: Mapping[str, str]) -> Bootloader:
        """Return the bootloader described by the output of `describe.sh`."""
        built: Final[str] = facts['bootloader_built']
        capabilities: Final[str] = facts['bootloader_capabilities']
        current: Final[str] = facts['supply_milliamperes']

        return cls(
            built=datetime.fromtimestamp(int(built), tz=UTC).date() if built else None,
            # One line in the output, so that it fits among the other facts.
            configuration=facts['bootloader_configuration'].replace('|', '\n'),
            has_usb_support=bool(int(capabilities) & 1) if capabilities else None,
            supply_milliamperes=int(current) if current else None,
        )

    def setting(self, name: str) -> str | None:
        """Return the value of a setting, or None if it is not set or depends on a condition."""
        return _find_setting(self.configuration, name)


def judge_drive(
    disk: str, *, board: Board, bootloader: Bootloader, sector_bytes: int, started_from_it: bool
) -> Judgement:
    """Return whether `board` can start from `disk`.

    Args:
        disk: The device, such as `/dev/nvme0n1`.
        board: The board it is connected to.
        bootloader: What the board reports about its bootloader.
        sector_bytes: The size of the logical sectors of the drive.
        started_from_it: Whether the running system was started from this drive.
    """
    fine: Final[Judgement] = Judgement(verdict=Verdict.Fine)

    if board is Board.Virtual:
        return fine

    drive: Final[_Drive] = _drive_of(disk)
    # Looked at even if the system was started from the drive, because after a warm restart, the bootloader starts from
    # USB with a weak supply too.
    supply: Final[Judgement | None] = _judge_supply(bootloader) if drive is _Drive.Usb and board is Board.Rpi5 else None

    if started_from_it:
        return supply or fine

    problems: Final[Sequence[Judgement | None]] = (
        supply,
        _judge_age(drive, board=board, bootloader=bootloader, sector_bytes=sector_bytes),
        _judge_order(drive, board=board, bootloader=bootloader),
    )

    # What cannot be known must not hide what is known to be impossible.
    return max(
        (problem for problem in problems if problem is not None),
        key=lambda problem: problem.verdict.value,
        default=fine,
    )


def has_wanted_order(configuration: str, board: Board) -> bool:
    """Return whether the bootloader of `board` tries SD, USB, and NVMe in this order, before anything else.

    Args:
        configuration: The settings of the bootloader, one on each line.
        board: The board, which must be a real one.
    """
    return (_boot_order(configuration, board) or '').startswith(_WANTED_ORDERS[board])


def cuts_power(configuration: str, board: Board) -> bool:
    """Return whether the bootloader cuts the power of `board` after a shutdown, or `board` cannot do that.

    Args:
        configuration: The settings of the bootloader, one on each line.
        board: The board, which must be a real one.
    """
    return board is not Board.Rpi5 or _find_setting(configuration, _POWER_SETTING) == '1'


def set_wanted_settings(configuration: str, board: Board) -> str:
    """Return `configuration` with what `has_wanted_order` and `cuts_power` ask for, and otherwise unchanged.

    Other ways to start, such as the network, come after the drives. A setting that depends on a condition stays.
    """
    wanted: Final[str] = _WANTED_ORDERS[board]
    # A dictionary keeps each of them once, and in their order.
    others: Final[str] = ''.join(
        dict.fromkeys(mode for mode in _boot_order(configuration, board) or '' if mode not in wanted)
    )
    settings: Final[dict[str, str]] = {'BOOT_ORDER': f'0xf{(wanted + others)[:_MOST_MODES][::-1]}'}

    if board is Board.Rpi5:
        settings[_POWER_SETTING] = '1'

    lines: Final[list[str]] = configuration.splitlines()
    kept: Final[list[str]] = [
        line
        for line, setting in zip(lines, _read_settings(lines), strict=True)
        if setting is None or setting['name'] not in settings
    ]

    # At the start, they hold always, and those for a special case still come after them.
    return ''.join(f'{line}\n' for line in (*(f'{name}={value}' for name, value in settings.items()), *kept))


def plan_change(configuration: str, board: Board, *, waits_for_restart: bool, has_leftovers: bool) -> Change:
    """Return what to do so that the bootloader of `board` gets the wanted settings.

    Args:
        configuration: The settings with which the bootloader was started, or an empty text if they cannot be read.
        board: The board, which must be a real one.
        waits_for_restart: Whether an earlier run has done what it can do before the next restart.
        has_leftovers: Whether an earlier run has left something on the drive that is of no use after the restart.
    """
    if configuration and has_wanted_order(configuration, board) and cuts_power(configuration, board):
        return Change.CleanUp if has_leftovers else Change.Nothing

    if waits_for_restart:
        return Change.Nothing

    return Change.Write if configuration else Change.Impossible


def _judge_supply(bootloader: Bootloader) -> Judgement | None:
    if bootloader.setting('PSU_MAX_CURRENT') == str(_CURRENT_FOR_USB):
        return None

    if bootloader.supply_milliamperes is None:
        return Judgement(verdict=Verdict.Unknown, explanation='it starts from USB only with a power supply of 5 A')

    if bootloader.supply_milliamperes < _CURRENT_FOR_USB:
        return Judgement(
            verdict=Verdict.Impossible,
            explanation=(
                f'its power supply gives {bootloader.supply_milliamperes} mA, and a Raspberry Pi 5 starts from USB '
                'only with 5 A; use the 27 W supply'
            ),
        )

    return None


def _judge_age(drive: _Drive, *, board: Board, bootloader: Bootloader, sector_bytes: int) -> Judgement | None:
    problem: str | None = None
    large_sectors: Final[bool] = sector_bytes != _USUAL_SECTOR_BYTES

    if drive is _Drive.Usb and large_sectors:
        # No version can do this, so the steps for a new one would not help.
        return Judgement(
            verdict=Verdict.Impossible,
            explanation=f'on USB, it needs a drive with sectors of 512 bytes, not {sector_bytes}',
        )

    if drive is _Drive.Usb and board is Board.Rpi4 and bootloader.has_usb_support is False:
        problem = 'USB'
    elif drive is _Drive.Nvme and bootloader.built is not None:
        if bootloader.built < _FIRST_WITH_NVME:
            problem = 'NVMe'
        elif large_sectors and bootloader.built < _FIRST_WITH_LARGE_NVME_SECTORS:
            problem = f'sectors of {sector_bytes} bytes'

    if problem is None:
        return None

    return Judgement(
        verdict=Verdict.Impossible,
        explanation=f'the bootloader is too old for {problem}; {_IMAGER_STEPS}',
    )


def _judge_order(drive: _Drive, *, board: Board, bootloader: Bootloader) -> Judgement | None:
    order: Final[str | None] = _boot_order(bootloader.configuration, board)

    if order is None:
        return Judgement(verdict=Verdict.Unknown, explanation='the settings of the bootloader could not be read')

    if drive not in order:
        return Judgement(
            verdict=Verdict.Impossible,
            explanation=f'the bootloader never tries this kind of drive; {_IMAGER_STEPS}',
        )

    if drive is _Drive.Nvme and bootloader.setting('PCIE_PROBE') != '1':
        return Judgement(
            verdict=Verdict.Unknown,
            explanation=(
                'it starts from NVMe only if the adapter is a HAT+, or with PCIE_PROBE=1 in the settings of the '
                'bootloader, which "sudo rpi-eeprom-config --edit" changes in Raspberry Pi OS'
            ),
        )

    return None


def describe_order(configuration: str) -> str:
    """Return the boot order in `configuration` for a message."""
    return _find_setting(configuration, 'BOOT_ORDER') or 'not set'


def _find_setting(configuration: str, name: str) -> str | None:
    values: Final[list[str]] = [
        setting['value']
        for setting in _read_settings(configuration.splitlines())
        if setting is not None and setting['name'] == name
    ]

    # The last one counts.
    return values[-1] if values else None


def _read_settings(lines: Iterable[str]) -> Iterator[re.Match[str] | None]:
    """Yield the setting in each line, or None if the line has none or it depends on a condition."""
    # Sections such as [gpio4=1] are for special cases. Only what comes before them or in [all] always holds.
    section = 'all'

    for line in lines:
        if (header := _SECTION.fullmatch(line.strip())) is not None:
            section = header['name']

        yield _SETTING.prefixmatch(line) if section == 'all' else None


def _boot_order(configuration: str, board: Board) -> str | None:
    value: Final[str | None] = _find_setting(configuration, 'BOOT_ORDER')

    if value is not None:
        # From the right to the first digit that ends the search.
        return _LAST.split(value.removeprefix('0x')[::-1], maxsplit=1)[0]

    # The default holds only if the settings could be read and do not have it in a section for a special case.
    is_default: Final[bool] = bool(configuration) and 'BOOT_ORDER' not in configuration

    return _DEFAULT_ORDER_RPI4 if is_default and board is Board.Rpi4 else None


def _drive_of(disk: str) -> _Drive:
    if disk.startswith('/dev/nvme'):
        return _Drive.Nvme

    return _Drive.SdCard if disk.startswith('/dev/mmcblk') else _Drive.Usb
