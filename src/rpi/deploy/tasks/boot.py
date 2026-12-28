# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The files on the boot partition of a Raspberry Pi."""

from io import StringIO
from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.server import Command
from pyinfra.operations import files, server

from rpi.boot import kernel_options, merge_firmware_block, merge_kernel_options, render_firmware_settings
from rpi.deploy.common import request_restart
from rpi.quoting import shell
from rpi.settings import Board, HostSettings


__all__ = ['configure_boot']


@deploy('Boot')
def configure_boot(settings: HostSettings) -> None:
    """Set the options of the kernel and the firmware, which take effect at the next restart."""
    if settings.board is Board.Virtual:
        return

    command_line: Final[str] = _read_boot_file('cmdline.txt')
    firmware: Final[str] = _read_boot_file('config.txt')

    # Both files would be written without what Alpine's installer put there, and the Raspberry Pi would not start again.
    if 'root=' not in command_line or 'kernel=' not in firmware:
        # An operation that fails ends the run for this Raspberry Pi. An exception here would end it for the others too.
        server.shell(
            name='Check the files in /boot',
            commands=['echo "They are incomplete. Is the boot partition mounted?" >&2; exit 1'],
        )
        return

    _install_boot_file('cmdline.txt', merge_kernel_options(command_line, kernel_options(settings.board)))
    _install_boot_file('config.txt', merge_firmware_block(firmware))
    _install_boot_file('usercfg.txt', render_firmware_settings(settings))
    request_restart('Use the new boot settings', '/boot/cmdline.txt', '/boot/config.txt', '/boot/usercfg.txt')


def _read_boot_file(name: str) -> str:
    return host.get_fact(Command, shell(t'cat /boot/{name}')) or ''


def _install_boot_file(name: str, text: str) -> None:
    # Without an owner and a mode, which the FAT file system of the boot partition cannot store.
    files.put(name=f'Write /boot/{name}', src=StringIO(text), dest=f'/boot/{name}')
