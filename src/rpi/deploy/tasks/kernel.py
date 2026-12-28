# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Kernel parameters and modules."""

from typing import Final

from pyinfra.api import deploy

from rpi.deploy.common import install_file, run_after_change


__all__ = ['configure_kernel']

_PARAMETERS: Final[str] = '/etc/sysctl.d/90-rpi.conf'
_MODULES: Final[str] = '/etc/modules-load.d/rpi.conf'


@deploy('Kernel')
def configure_kernel() -> None:
    """Harden the kernel and tune it for a small server."""
    install_file(_MODULES)
    run_after_change('Load the modules', t"grep -v '^#' {_MODULES} | xargs -n 1 modprobe", _MODULES)
    install_file(_PARAMETERS)
    run_after_change('Apply the parameters', t'sysctl -q -p {_PARAMETERS}', _PARAMETERS)
