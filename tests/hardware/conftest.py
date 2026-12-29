# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the Raspberry Pi to test, which is installed already, in the owner's own `hosts.toml`."""

from dataclasses import dataclass
from typing import Final, final

import os

import pytest

from rpi.installer import user_connection
from rpi.keychain import read_secret, user_password
from rpi.paths import HOSTS_FILE
from rpi.settings import HostSettings, Settings, load_settings
from tests.system import Environment, System


__all__ = ['RaspberryPi']


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class RaspberryPi(System):
    """An installed Raspberry Pi and how to reach it."""

    host: Final[HostSettings]

    def apply(self) -> str:
        """Configure the Raspberry Pi and return the output."""
        return self.rpi('apply', self.host.name)

    def check(self) -> str:
        """Run the project's own check and return the output."""
        return self.rpi('check', self.host.name)


def pytest_addoption(parser: pytest.Parser) -> None:
    # Required, because the tests slow the Raspberry Pi down for minutes and restart it. None may be chosen by accident.
    parser.addoption('--board', required=True, metavar='NAME', help='the Raspberry Pi in hosts.toml to test')


@pytest.fixture(scope='session', name='raspberry_pi')
def fixture_raspberry_pi(request: pytest.FixtureRequest) -> RaspberryPi:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    host: Final[HostSettings] = settings.host(request.config.getoption('--board'))
    raspberry_pi: Final[RaspberryPi] = RaspberryPi(
        connection=user_connection(settings, host),
        environment=Environment(os.environ),
        host=host,
        password=read_secret(user_password(host)),
    )
    # The first run after a restart may still have to remove what an update of the bootloader has left.
    raspberry_pi.apply()

    return raspberry_pi
