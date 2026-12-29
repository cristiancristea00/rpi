# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from datetime import date
from typing import Final

import dataclasses

import pytest

from rpi.bootloader import (
    Bootloader,
    Change,
    Verdict,
    cuts_power,
    has_wanted_order,
    judge_drive,
    plan_change,
    set_wanted_settings,
)
from rpi.settings import Board


# What a Raspberry Pi 5 with the bootloader of 2025 and the 27 W supply reports.
_BOOTLOADER: Final[Bootloader] = Bootloader(
    built=date(2025, 12, 8),
    configuration='[all]\nBOOT_UART=1\nBOOT_ORDER=0xf461\nPCIE_PROBE=1\n',
    has_usb_support=True,
    supply_milliamperes=5000,
)


def _judge(
    disk: str, board: Board = Board.Rpi5, *, sector_bytes: int = 512, started_from_it: bool = False, **changes: object
) -> Verdict:
    return judge_drive(
        disk,
        board=board,
        bootloader=dataclasses.replace(_BOOTLOADER, **changes),
        sector_bytes=sector_bytes,
        started_from_it=started_from_it,
    ).verdict


@pytest.mark.parametrize('disk', ['/dev/mmcblk0', '/dev/sda', '/dev/nvme0n1'])
def test_a_current_bootloader_starts_from_every_drive(disk: str) -> None:
    assert _judge(disk) is Verdict.Fine


def test_the_facts_of_a_raspberry_pi_are_understood() -> None:
    bootloader = Bootloader.from_facts(
        {
            'bootloader_built': '1765152000',
            'bootloader_capabilities': '127',
            'bootloader_configuration': '[all]|BOOT_UART=1|BOOT_ORDER=0xf461|PCIE_PROBE=1|',
            'supply_milliamperes': '5000',
        }
    )

    assert bootloader == _BOOTLOADER


def test_a_raspberry_pi_that_reports_nothing_is_not_refused() -> None:
    nothing = Bootloader.from_facts(
        dict.fromkeys(
            ('bootloader_built', 'bootloader_capabilities', 'bootloader_configuration', 'supply_milliamperes'), ''
        )
    )

    for board, disk in ((Board.Rpi4, '/dev/sda'), (Board.Rpi5, '/dev/sda'), (Board.Rpi5, '/dev/nvme0n1')):
        judgement = judge_drive(disk, board=board, bootloader=nothing, sector_bytes=512, started_from_it=False)

        assert judgement.verdict is Verdict.Unknown
        assert judgement.explanation


@pytest.mark.parametrize(
    ('order', 'verdict'),
    [
        ('BOOT_ORDER=0xf41', Verdict.Impossible),
        ('BOOT_ORDER=0xf416', Verdict.Fine),
        # Everything to the left of the first f or e is never reached.
        ('BOOT_ORDER=0x6f41', Verdict.Impossible),
        ('BOOT_ORDER=0xe41', Verdict.Impossible),
        # Only with a button pressed.
        ('[gpio4=0]\nBOOT_ORDER=0xf6', Verdict.Unknown),
        ('', Verdict.Unknown),
    ],
)
def test_the_order_has_to_name_the_drive(order: str, verdict: Verdict) -> None:
    assert _judge('/dev/nvme0n1', configuration=f'PCIE_PROBE=1\n{order}\n') is verdict


def test_what_is_unknown_does_not_hide_what_is_impossible() -> None:
    assert _judge('/dev/sda', supply_milliamperes=None) is Verdict.Unknown
    assert _judge('/dev/sda', supply_milliamperes=None, configuration='BOOT_ORDER=0xf61') is Verdict.Impossible
    assert _judge('/dev/nvme0n1', configuration='', built=date(2023, 10, 30)) is Verdict.Impossible


def test_an_adapter_may_need_a_setting() -> None:
    assert _judge('/dev/nvme0n1', configuration='BOOT_ORDER=0xf461') is Verdict.Unknown
    assert _judge('/dev/nvme0n1', configuration='BOOT_ORDER=0xf461', started_from_it=True) is Verdict.Fine


def test_an_old_bootloader_is_refused() -> None:
    assert _judge('/dev/nvme0n1', built=date(2023, 10, 30)) is Verdict.Impossible
    assert _judge('/dev/nvme0n1', built=date(2024, 1, 1), sector_bytes=4096) is Verdict.Impossible
    assert _judge('/dev/nvme0n1', sector_bytes=4096) is Verdict.Fine
    assert _judge('/dev/sda', Board.Rpi4, has_usb_support=False) is Verdict.Impossible
    assert _judge('/dev/sda', sector_bytes=4096) is Verdict.Impossible


def test_a_raspberry_pi_4_has_a_default_order() -> None:
    assert _judge('/dev/sda', Board.Rpi4, configuration='[all]\nBOOT_UART=0\n') is Verdict.Fine


@pytest.mark.parametrize('started_from_it', [True, False])
def test_usb_needs_a_strong_supply(started_from_it: bool) -> None:
    assert _judge('/dev/sda', supply_milliamperes=3000, started_from_it=started_from_it) is Verdict.Impossible
    # The Raspberry Pi 4 does not measure it, and needs less.
    assert _judge('/dev/sda', Board.Rpi4, supply_milliamperes=None) is Verdict.Fine


@pytest.mark.parametrize(('board', 'disk'), [(Board.Rpi4, '/dev/sda'), (Board.Rpi5, '/dev/nvme0n1')])
def test_the_recommended_image_does_not_put_the_sd_card_last(board: Board, disk: str) -> None:
    bootloader = dataclasses.replace(_BOOTLOADER, configuration='BOOT_ORDER=0xf1\nPCIE_PROBE=1\n')
    judgement = judge_drive(disk, board=board, bootloader=bootloader, sector_bytes=512, started_from_it=False)

    assert judgement.verdict is Verdict.Impossible
    assert 'SD Card Boot' in judgement.explanation


@pytest.mark.parametrize(
    ('board', 'configuration', 'expected'),
    [
        (Board.Rpi5, 'BOOT_ORDER=0xf641', True),
        # What a Raspberry Pi 5 comes with.
        (Board.Rpi5, 'BOOT_ORDER=0xf461', False),
        (Board.Rpi5, 'BOOT_ORDER=0xf41', False),
        # The network comes after the drives here, and before them in the next one.
        (Board.Rpi5, 'BOOT_ORDER=0xf2641', True),
        (Board.Rpi5, 'BOOT_ORDER=0xf6412', False),
        # Nothing says what a Raspberry Pi 5 does without the setting.
        (Board.Rpi5, 'PCIE_PROBE=1', False),
        (Board.Rpi5, '[gpio4=0]\nBOOT_ORDER=0xf641', False),
        (Board.Rpi5, 'BOOT_ORDER=0xf641\n[gpio4=0]\nBOOT_ORDER=0xf6', True),
        # The last one counts.
        (Board.Rpi5, 'BOOT_ORDER=0xf641\n[gpio4=0]\n[all]\nBOOT_ORDER=0xf461', False),
        (Board.Rpi4, 'BOOT_UART=0', True),
        (Board.Rpi4, 'BOOT_ORDER=0xf41', True),
        (Board.Rpi4, 'BOOT_ORDER=0xf14', False),
        # What a Compute Module 4 comes with.
        (Board.Rpi4, 'BOOT_ORDER=0xf25641', True),
        (Board.Rpi4, 'BOOT_ORDER=0xf412', False),
    ],
)
def test_the_wanted_order_is_recognised(board: Board, configuration: str, expected: bool) -> None:
    assert has_wanted_order(configuration, board) is expected


@pytest.mark.parametrize(
    ('board', 'configuration', 'expected'),
    [
        (Board.Rpi5, 'POWER_OFF_ON_HALT=1', True),
        (Board.Rpi5, 'POWER_OFF_ON_HALT=0', False),
        # The default of a Raspberry Pi 5.
        (Board.Rpi5, 'BOOT_ORDER=0xf641', False),
        (Board.Rpi5, '[gpio4=0]\nPOWER_OFF_ON_HALT=1', False),
        (Board.Rpi4, 'BOOT_ORDER=0xf41', True),
    ],
)
def test_the_setting_for_the_power_is_recognised(board: Board, configuration: str, expected: bool) -> None:
    assert cuts_power(configuration, board) is expected


@pytest.mark.parametrize(
    ('board', 'old', 'new'),
    [
        (Board.Rpi5, 'BOOT_ORDER=0xf461\n', 'BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1\n'),
        (Board.Rpi5, 'BOOT_ORDER=0xf2461', 'BOOT_ORDER=0xf2641\nPOWER_OFF_ON_HALT=1\n'),
        (Board.Rpi5, 'BOOT_ORDER=0xf2612\n', 'BOOT_ORDER=0xf2641\nPOWER_OFF_ON_HALT=1\n'),
        # No more than eight digits, whatever was there.
        (Board.Rpi5, 'BOOT_ORDER=0x75327532\n', 'BOOT_ORDER=0xf7532641\nPOWER_OFF_ON_HALT=1\n'),
        (Board.Rpi4, 'BOOT_ORDER=0xf412\n', 'BOOT_ORDER=0xf241\n'),
        (
            Board.Rpi5,
            '[all]\nBOOT_UART=1\nBOOT_ORDER=0xf461\nPCIE_PROBE=1\n',
            'BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1\n[all]\nBOOT_UART=1\nPCIE_PROBE=1\n',
        ),
        (Board.Rpi5, '# Mine\n\nPCIE_PROBE=1\n', 'BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1\n# Mine\n\nPCIE_PROBE=1\n'),
        (
            Board.Rpi5,
            'BOOT_ORDER=0xf1\n[gpio4=0]\nBOOT_ORDER=0xf6\n[all]\nBOOT_ORDER=0xf461\n',
            'BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1\n[gpio4=0]\nBOOT_ORDER=0xf6\n[all]\n',
        ),
        (
            Board.Rpi5,
            'POWER_OFF_ON_HALT=0\n[gpio4=0]\nPOWER_OFF_ON_HALT=0\n',
            'BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1\n[gpio4=0]\nPOWER_OFF_ON_HALT=0\n',
        ),
        # There, only a jumper could start it again.
        (Board.Rpi4, 'POWER_OFF_ON_HALT=0\n', 'BOOT_ORDER=0xf41\nPOWER_OFF_ON_HALT=0\n'),
    ],
)
def test_only_the_wanted_settings_change(board: Board, old: str, new: str) -> None:
    assert set_wanted_settings(old, board) == new
    assert has_wanted_order(new, board)
    assert cuts_power(new, board)
    assert set_wanted_settings(new, board) == new


@pytest.mark.parametrize(
    ('configuration', 'waits_for_restart', 'has_leftovers', 'expected'),
    [
        ('BOOT_ORDER=0xf461', False, False, Change.Write),
        # The tools of an earlier run that failed do not count as an attempt.
        ('BOOT_ORDER=0xf461', False, True, Change.Write),
        # The chip was written, but the running bootloader is still the old one.
        ('BOOT_ORDER=0xf461', True, True, Change.Nothing),
        ('BOOT_ORDER=0xf641', False, False, Change.Write),
        ('BOOT_ORDER=0xf641\nPOWER_OFF_ON_HALT=1', False, True, Change.CleanUp),
        ('BOOT_ORDER=0xf641\n[all]\nBOOT_UART=1\nPOWER_OFF_ON_HALT=1\n', False, False, Change.Nothing),
        # Without the old settings, the new ones would lack all but the wanted ones.
        ('', False, False, Change.Impossible),
        # This was noted already.
        ('', True, True, Change.Nothing),
    ],
)
def test_the_bootloader_is_written_only_if_needed(
    configuration: str, waits_for_restart: bool, has_leftovers: bool, expected: Change
) -> None:
    change = plan_change(configuration, Board.Rpi5, waits_for_restart=waits_for_restart, has_leftovers=has_leftovers)

    assert change is expected
