# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import pytest

from rpi.inspection import check, measure
from rpi.remote import Connection, RemoteError
from rpi.settings import HostSettings, Settings


@pytest.mark.parametrize('command', [check, measure])
def test_a_failed_login_says_why(
    settings: Settings, host: HostSettings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command: object
) -> None:
    monkeypatch.setattr('rpi.installer.host_state_directory', lambda name: tmp_path / name)
    monkeypatch.setattr(Connection, 'find_problem', lambda _connection: 'Operation timed out')
    assert callable(command)

    with pytest.raises(RemoteError, match=r'^Raspberry Pi 5 \(rpi5\) does not let alice in: Operation timed out$'):
        command(settings, host, sudo_password='')
