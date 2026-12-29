# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The power button."""

from pyinfra.api import deploy

from rpi.deploy.common import install_file, run_service
from rpi.settings import Board


__all__ = ['configure_power_button']


@deploy('Power button')
def configure_power_button(board: Board) -> None:
    """Shut down when the button is pressed. The hardware starts the system again at the next press."""
    # Without a button, acpid finds no device, ends at once, and counts as crashed.
    if not board.has_power_button:
        return

    # The service reads the script anew for every press, so it needs no restart for it.
    install_file('/etc/acpi/PWRF/00000080', mode='755')
    run_service('acpid')
