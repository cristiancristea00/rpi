# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from collections.abc import Callable
from pathlib import Path
from typing import Final

import copy

import pytest

from rpi.settings import HostSettings, Settings, load_settings


_EXAMPLE: Final[Path] = Path(__file__).parents[2] / 'hosts.example.toml'


@pytest.fixture(name='settings')
def fixture_settings() -> Settings:
    return load_settings(_EXAMPLE)


@pytest.fixture(name='switch_on')
def fixture_switch_on(settings: Settings) -> Callable[..., Settings]:
    """Returns the settings in which only the named hosts are switched on."""

    def switch_on(*names: str) -> Settings:
        return copy.replace(
            settings, hosts=tuple(copy.replace(host, enabled=host.name in names) for host in settings.hosts)
        )

    return switch_on


@pytest.fixture(name='host')
def fixture_host(settings: Settings) -> HostSettings:
    return settings.host('rpi5')
