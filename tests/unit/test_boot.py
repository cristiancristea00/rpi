# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import copy

import pytest

from rpi.boot import kernel_options, merge_firmware_block, merge_kernel_options, render_firmware_settings
from rpi.settings import (
    Board,
    ConnectorFan,
    Fan,
    FanStep,
    PoeFan,
    PwmFan,
    Settings,
    SwitchedFan,
)


# What Alpine's installer writes.
_INSTALLED: Final[str] = 'root=UUID=1234-abcd modules=sd-mod,usb-storage,ext4,nvme quiet rootfstype=ext4\n'


def test_the_options_a_raspberry_pi_needs_are_added() -> None:
    line = merge_kernel_options(_INSTALLED, kernel_options(Board.Rpi5))
    words = line.split()

    assert words[:3] == ['root=UUID=1234-abcd', 'modules=sd-mod,usb-storage,ext4,nvme', 'rootfstype=ext4']
    assert {'cgroup_enable=memory', 'lsm=yama,apparmor', 'init_on_alloc=1', 'console=tty1'} < set(words)
    # The firmware reads one line only.
    assert line.count('\n') == 1


def test_merging_again_changes_nothing() -> None:
    once = merge_kernel_options(_INSTALLED, kernel_options(Board.Rpi4))

    assert merge_kernel_options(once, kernel_options(Board.Rpi4)) == once


def test_a_changed_option_replaces_its_old_value() -> None:
    assert merge_kernel_options('root=/dev/sda2 lsm=apparmor quiet', ['lsm=yama,apparmor']) == (
        'root=/dev/sda2 quiet lsm=yama,apparmor\n'
    )


def test_pcie_is_on_only_for_an_nvme_drive(settings: Settings) -> None:
    assert 'dtparam=pciex1' in render_firmware_settings(settings.host('rpi5')).splitlines()
    assert 'dtparam=pciex1' not in render_firmware_settings(settings.host('rpi4')).splitlines()


@pytest.mark.parametrize(
    ('name', 'fan', 'before', 'after'),
    [
        ('rpi4', None, [], []),
        ('rpi5', ConnectorFan(curve=()), ['dtparam=cooling_fan=on'], []),
        (
            'rpi5',
            ConnectorFan(curve=(FanStep(temperature=50, speed=30), FanStep(temperature=70, speed=100))),
            [
                'dtparam=cooling_fan=on',
                'dtparam=fan_temp0=50000',
                'dtparam=fan_temp0_speed=76',
                # The levels that the curve does not have keep the speed of its last step.
                'dtparam=fan_temp1=70000',
                'dtparam=fan_temp1_speed=255',
                'dtparam=fan_temp2=70000',
                'dtparam=fan_temp2_speed=255',
                'dtparam=fan_temp3=70000',
                'dtparam=fan_temp3_speed=255',
            ],
            [],
        ),
        ('rpi4', SwitchedFan(pin=17, temperature=60), [], ['dtoverlay=gpio-fan,gpiopin=17,temp=60000']),
        # The serial port uses this pin.
        (
            'rpi4',
            SwitchedFan(pin=14, temperature=60),
            [],
            ['enable_uart=0', 'dtoverlay=gpio-fan,gpiopin=14,temp=60000'],
        ),
        ('rpi4', PwmFan(pin=18, curve=()), [], ['dtoverlay=pwm-fan,fan_gpio_18']),
        (
            'rpi4',
            PoeFan(temperatures=(40, 50, 60, 70)),
            [
                f'dtparam=poe_fan_temp{level}={temperature}'
                for level, temperature in enumerate((40_000, 50_000, 60_000, 70_000))
            ],
            [],
        ),
    ],
)
def test_a_fan_is_set_where_its_parameters_are_known(
    settings: Settings, name: str, fan: Fan | None, before: list[str], after: list[str]
) -> None:
    text = render_firmware_settings(copy.replace(settings.host(name), fan=fan))
    lines = [line for line in text.splitlines() if not line.startswith('#') and line != 'dtparam=pciex1']

    # An overlay ends what `dtparam` sets for the board or a HAT before it, and starts what it sets for the overlay.
    assert lines == [*before, 'dtoverlay=disable-bt', *after]


def test_the_curve_of_a_pwm_fan_follows_its_overlay(settings: Settings) -> None:
    fan = PwmFan(pin=12, curve=(FanStep(temperature=45, speed=40),))
    lines = render_firmware_settings(copy.replace(settings.host('rpi4'), fan=fan)).splitlines()
    start = lines.index('dtoverlay=pwm-fan,fan_gpio_12')

    assert lines[start + 1 : start + 3] == ['dtparam=fan_temp0=45000', 'dtparam=fan_temp0_speed=102']
    assert len(lines[start + 1 :]) == 8


def test_the_firmware_settings_follow_alpines_own() -> None:
    alpine = 'kernel=vmlinuz-rpi\ninitramfs initramfs-rpi\narm_64bit=1\ninclude usercfg.txt\n'
    merged = merge_firmware_block(alpine)

    assert merged.startswith(alpine)
    assert 'gpu_mem=16' in merged.splitlines()
    # What Alpine appends after an upgrade must not end up in the section for the Raspberry Pi 4.
    assert merged.splitlines()[-2:] == ['[all]', '# END rpi']
    assert merge_firmware_block(merged) == merged


def test_an_older_block_is_replaced() -> None:
    assert merge_firmware_block('a=1\n# BEGIN rpi\nold=1\n# END rpi\nb=2\n').count('# BEGIN rpi') == 1
    assert 'old=1' not in merge_firmware_block('a=1\n# BEGIN rpi\nold=1\n# END rpi\nb=2\n')
