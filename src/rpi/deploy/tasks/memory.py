# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compressed swap in memory."""

from typing import Final

from pyinfra.api import deploy

from rpi.deploy.common import install_file, run_service


__all__ = ['configure_memory']

_CONFIGURATION: Final[str] = '/etc/conf.d/zram-init'


@deploy('Memory')
def configure_memory() -> None:
    """Let half of the memory hold compressed pages, so that a small board has room for more containers."""
    install_file(_CONFIGURATION)
    run_service('zram-init', _CONFIGURATION, runlevel='boot')
