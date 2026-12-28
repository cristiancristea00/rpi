# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

from rpi.boot import kernel_options, merge_firmware_block, merge_kernel_options, render_firmware_settings
from rpi.settings import Board, Settings


# What Alpine's installer writes.
_INSTALLED: Final[str] = 'root=UUID=1234-abcd modules=sd-mod,usb-storage,ext4,nvme quiet rootfstype=ext4\n'


def test_the_options_a_raspberry_pi_needs_are_added() -> None:
    line = merge_kernel_options(_INSTALLED, kernel_options(Board.Pi5))
    words = line.split()

    assert words[:3] == ['root=UUID=1234-abcd', 'modules=sd-mod,usb-storage,ext4,nvme', 'rootfstype=ext4']
    assert {'cgroup_enable=memory', 'lsm=yama,apparmor', 'init_on_alloc=1', 'console=tty1'} < set(words)
    # The firmware reads one line only.
    assert line.count('\n') == 1


def test_merging_again_changes_nothing() -> None:
    once = merge_kernel_options(_INSTALLED, kernel_options(Board.Pi4))

    assert merge_kernel_options(once, kernel_options(Board.Pi4)) == once


def test_a_changed_option_replaces_its_old_value() -> None:
    assert merge_kernel_options('root=/dev/sda2 lsm=apparmor quiet', ['lsm=yama,apparmor']) == (
        'root=/dev/sda2 quiet lsm=yama,apparmor\n'
    )


def test_pcie_is_on_only_for_an_nvme_drive(settings: Settings) -> None:
    assert 'dtparam=pciex1' in render_firmware_settings(settings.host('pi5')).splitlines()
    assert 'dtparam=pciex1' not in render_firmware_settings(settings.host('pi4')).splitlines()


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
