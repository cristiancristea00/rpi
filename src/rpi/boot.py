# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Kernel and firmware settings that take effect at boot."""

from collections.abc import Iterable
from typing import Final, NamedTuple, assert_never, final

import re

from rpi.settings import FAN_STEPS, Board, ConnectorFan, Fan, FanStep, HostSettings, PoeFan, PwmFan, SwitchedFan


__all__ = ['boot_files', 'kernel_options', 'merge_firmware_block', 'merge_kernel_options', 'render_firmware_settings']

# Hardening that costs little. The kernel's documentation puts the first at under 1% for typical loads; clearing memory
# when it is freed as well would cost 3 to 5%, so that is left off.
_HARDENING_OPTIONS: Final[tuple[str, ...]] = (
    'init_on_alloc=1',
    'slab_nomerge',
    'randomize_kstack_offset=on',
    'hash_pointers=always',
    'proc_mem.force_override=never',
)
_RASPBERRY_PI_OPTIONS: Final[tuple[str, ...]] = (
    # The firmware's device tree turns the memory controller off, and Docker cannot limit memory without it.
    'cgroup_enable=memory',
    # The Raspberry Pi kernel has both modules but starts neither by itself.
    'lsm=yama,apparmor',
    # Without this, a Raspberry Pi 5 sends the messages of a failed start to its serial port instead of a monitor.
    'console=tty1',
)

_RASPBERRY_PI_FILES: Final[tuple[str, ...]] = ('config.txt', 'cmdline.txt', 'vmlinuz-rpi', 'initramfs-rpi')

# This has to be in `config.txt` itself, because the firmware reads the memory split before it includes other files. A
# Raspberry Pi without a monitor needs 16 MB for graphics instead of 76, which also selects the smaller firmware. Later
# models of the Raspberry Pi 4 may run at 1.8 GHz instead of 1.5. A Raspberry Pi 5 needs neither.
_BLOCK_START: Final[str] = '# BEGIN rpi'
_BLOCK_END: Final[str] = '# END rpi'
_FIRMWARE_BLOCK: Final[str] = f'{_BLOCK_START}\n[pi4]\ngpu_mem=16\narm_boost=1\n[all]\n{_BLOCK_END}\n'
_OLD_BLOCK: Final[re.Pattern[str]] = re.compile(rf'^{_BLOCK_START}$.*?^{_BLOCK_END}$\n?', re.DOTALL | re.MULTILINE)

_FULL_SPEED: Final[int] = 255
# The serial port sends through the first of these pins, which is also the one for the official fan of a Raspberry Pi 4.
_SERIAL_PINS: Final[frozenset[int]] = frozenset({14, 15})


@final
class _FanSettings(NamedTuple):
    """The lines for a fan, apart from each other because an overlay ends what `dtparam` could set before it."""

    parameters: str = ''
    overlay: str = ''


def kernel_options(board: Board) -> tuple[str, ...]:
    """Return the options to add to the kernel command line on `board`."""
    return ('quiet', *_HARDENING_OPTIONS, *(() if board is Board.Virtual else _RASPBERRY_PI_OPTIONS))


def boot_files(board: Board) -> tuple[str, ...]:
    """Return the names of the files in `/boot` without which `board` does not start."""
    match board:
        case Board.Virtual:
            return ('vmlinuz-virt', 'initramfs-virt')
        case Board.Rpi4:
            return (*_RASPBERRY_PI_FILES, 'start4.elf')
        case Board.Rpi5:
            return _RASPBERRY_PI_FILES


def merge_kernel_options(command_line: str, options: Iterable[str]) -> str:
    """Return `command_line` with `options` in it, and with everything else, such as the root partition, unchanged.

    An option replaces an earlier value of the same name, so an option that changed here does not appear twice.
    """
    wanted: Final[tuple[str, ...]] = tuple(options)
    names: Final[frozenset[str]] = frozenset(_name_of(option) for option in wanted)
    kept: Final[list[str]] = [word for word in command_line.split() if _name_of(word) not in names]

    return ' '.join((*kept, *wanted)) + '\n'


def render_firmware_settings(host: HostSettings) -> str:
    """Return `usercfg.txt`, which Alpine's own `config.txt` includes and never overwrites."""
    connector: Final[str] = '# The connector of the NVMe drive.\ndtparam=pciex1\n' if host.boots_from_nvme else ''
    # The value that Raspberry Pi documents for its own battery, in microvolts. Charging is off without it.
    battery: Final[str] = (
        '# Charge the battery of the clock.\ndtparam=rtc_bbat_vchg=3000000\n'
        if host.clock_battery and host.board is Board.Rpi5
        else ''
    )
    fan: Final[_FanSettings] = _FanSettings() if host.fan is None else _render_fan(host.fan)
    # The parameters of the board and of a HAT come first. After an overlay, a parameter belongs to that.
    bluetooth: Final[str] = '# Nothing uses Bluetooth.\ndtoverlay=disable-bt\n'

    return f'{connector}{battery}{fan.parameters}{bluetooth}{fan.overlay}'


def merge_firmware_block(text: str) -> str:
    """Return the `config.txt` in `text` with this project's settings at its end, and otherwise unchanged."""
    rest: Final[str] = _OLD_BLOCK.sub('', text).rstrip('\n')

    return f'{rest}\n{_FIRMWARE_BLOCK}'


def _render_fan(fan: Fan) -> _FanSettings:
    match fan:
        case ConnectorFan(curve=curve):
            # By itself, the firmware turns on only a fan that reports its speed.
            return _FanSettings(parameters=f'# The fan.\ndtparam=cooling_fan=on\n{_render_curve(curve)}')
        case SwitchedFan(pin=pin, temperature=temperature):
            # The serial port is on by default, and its pin would keep the fan running until the kernel takes over.
            serial_port: Final[str] = 'enable_uart=0\n' if pin in _SERIAL_PINS else ''

            return _FanSettings(
                overlay=f'# The fan.\n{serial_port}dtoverlay=gpio-fan,gpiopin={pin},temp={_millidegrees(temperature)}\n'
            )
        case PwmFan(pin=pin, curve=curve):
            return _FanSettings(overlay=f'# The fan.\ndtoverlay=pwm-fan,fan_gpio_{pin}\n{_render_curve(curve)}')
        case PoeFan(temperatures=temperatures):
            # The firmware loads the overlay of the HAT by itself.
            lines: Final[str] = ''.join(
                f'dtparam=poe_fan_temp{level}={_millidegrees(temperature)}\n'
                for level, temperature in enumerate(temperatures)
            )

            return _FanSettings(parameters=f'# The fan of the HAT.\n{lines}')
        case _:
            assert_never(fan)


def _render_curve(curve: tuple[FanStep, ...]) -> str:
    if not curve:
        return ''

    # The kernel has a default for each step that is not set, which would change the speed again after the last one.
    steps: Final[tuple[FanStep, ...]] = curve + curve[-1:] * (FAN_STEPS - len(curve))

    # One on each line, because the firmware ignores what comes after 98 characters.
    return ''.join(
        f'dtparam=fan_temp{level}={_millidegrees(step.temperature)}\n'
        f'dtparam=fan_temp{level}_speed={round(step.speed * _FULL_SPEED / 100)}\n'
        for level, step in enumerate(steps)
    )


def _millidegrees(temperature: int) -> int:
    return temperature * 1000


def _name_of(option: str) -> str:
    return option.partition('=')[0]
