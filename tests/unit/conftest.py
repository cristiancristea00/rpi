# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import pytest

from rpi.settings import HostSettings, Settings, load_settings


_EXAMPLE: Final[Path] = Path(__file__).parents[2] / 'hosts.example.toml'


@pytest.fixture(name='settings')
def fixture_settings() -> Settings:
    return load_settings(_EXAMPLE)


@pytest.fixture(name='host')
def fixture_host(settings: Settings) -> HostSettings:
    return settings.host('rpi5')
