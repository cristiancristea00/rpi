# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The bootloader in the chip of a Raspberry Pi, which decides from which drive it starts, and cuts the power."""

from typing import Final

from pyinfra.api import deploy
from pyinfra.operations import server

from rpi.apply import BOOTLOADER_NOTE, RESTART_MARKER
from rpi.bootloader import Attempt, Change, plan_change, set_wanted_settings
from rpi.deploy.common import DOWNLOAD_ATTEMPTS, install_file, read
from rpi.quoting import shell
from rpi.remote import load_script
from rpi.settings import Board, HostSettings


__all__ = ['configure_bootloader']

_SCRIPT: Final[str] = '/usr/local/lib/rpi/write-bootloader'
_PACKAGES: Final[frozendict[Board, str]] = frozendict(
    {Board.Rpi4: 'raspberrypi-eeprom-pi4', Board.Rpi5: 'raspberrypi-eeprom-pi5'}
)
# The package needs Python and takes about 80 MB, for something that happens once. Under a name of its own, it can be
# removed again with everything that came with it.
_TOOLS: Final[str] = '.rpi-bootloader'

# The files through which a new bootloader reaches the chip at a restart. The bootloader renames one of them, and may
# write its name in capital letters. If they stayed, they could replace a bootloader that was installed later.
_FIND_UPDATE_FILES: Final[str] = (
    "find /boot -maxdepth 1 -type f '(' -iname 'recovery.*' -o -iname 'pieeprom.*' -o -iname 'vl805.*' ')'"
)


@deploy('Bootloader')
def configure_bootloader(settings: HostSettings) -> None:
    """Make the bootloader try SD, USB, and NVMe in this order, and cut the power, from the next restart on."""
    if settings.board is Board.Virtual:
        return

    install_file(_SCRIPT, mode='755')
    configuration: Final[str] = read(
        # The scripts of the package come with the functions for log lines, which need a name.
        f'log_name=bootloader\n{load_script("bootloader.sh")}bootloader_configuration'
    )
    change: Final[Change] = plan_change(
        configuration,
        settings.board,
        waits_for_restart=bool(read(shell(t'cat {BOOTLOADER_NOTE} 2> /dev/null || true'))),
        has_leftovers=bool(read(f'{_FIND_UPDATE_FILES}; {shell(t"apk info --installed {_TOOLS} || true")}')),
    )

    match change:
        case Change.Nothing:
            pass
        case Change.CleanUp:
            server.shell(
                name='Remove what the change of the bootloader has left',
                commands=[
                    f'{_FIND_UPDATE_FILES} -delete',
                    shell(t'! apk info --installed {_TOOLS} || apk del {_TOOLS}'),
                ],
            )
        case Change.Write:
            server.shell(
                name='Install the tools for the bootloader',
                commands=[shell(t'apk add --virtual {_TOOLS} {_PACKAGES[settings.board]}')],
                **DOWNLOAD_ATTEMPTS,
            )
            server.shell(
                name='Write the bootloader; leave the power on',
                commands=[
                    shell(t'{_SCRIPT} {BOOTLOADER_NOTE} {RESTART_MARKER}; status=$?; apk del {_TOOLS}; exit $status')
                ],
                _stdin=set_wanted_settings(configuration, settings.board).splitlines(),
            )
        case Change.Impossible:
            server.shell(
                name='Note that the bootloader stays as it is',
                commands=[shell(t'echo {Attempt.Unreadable} > {BOOTLOADER_NOTE}')],
            )
