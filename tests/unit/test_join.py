# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the script that joins Tailscale on this computer, with a stand-in for the program."""

from pathlib import Path
from typing import Final

import os
import signal
import subprocess
import time

import pytest

from rpi.deploy.common import FILES


_SCRIPT: Final[Path] = FILES / 'usr/local/lib/rpi/join-tailscale'
# It keeps the key that it was given and takes a while. Like the real one, it waits for a machine that is not approved.
_TAILSCALE: Final[tuple[str, ...]] = (
    '#!/bin/sh',
    'if [ "$1" = status ]; then',
    '    [ ! -e "$RESULTS/pid" ] || printf \'{\\n  "BackendState": "%s"\\n}\\n\' "$STATE"',
    '    exit',
    'fi',
    'for argument; do case $argument in --auth-key=file:*) cp "${argument#*:}" "$RESULTS/key" ;; esac; done',
    'echo $$ > "$RESULTS/pid.new"',
    'mv "$RESULTS/pid.new" "$RESULTS/pid"',
    'case $STATE in',
    '    NeedsMachineAuth | Starting) exec sleep 30 ;;',
    '    *) sleep 1.5 ;;',
    'esac',
    '[ "$STATE" = Running ]',
)


def _start(directory: Path, *, state: str) -> subprocess.Popen[str]:
    program: Final[Path] = directory / 'tailscale'
    program.write_text(''.join(f'{line}\n' for line in _TAILSCALE))
    program.chmod(0o755)
    process: Final[subprocess.Popen[str]] = subprocess.Popen(
        ['sh', str(_SCRIPT), str(directory / 'key file'), 'rpi5'],
        env={'PATH': f'{directory}:{os.environ["PATH"]}', 'RESULTS': str(directory), 'STATE': state},
        stdin=subprocess.PIPE,
        text=True,
    )
    assert process.stdin is not None
    process.stdin.write('tskey-auth-test')
    process.stdin.close()

    return process


def _require_nothing_left(directory: Path) -> None:
    assert (directory / 'key').read_text() == 'tskey-auth-test'
    assert not (directory / 'key file').exists()

    # The stand-in was only told to end, and may need a moment.
    for _attempt in range(50):
        try:
            os.kill(int((directory / 'pid').read_text()), 0)
        except ProcessLookupError:
            return

        time.sleep(0.1)

    pytest.fail('the program still waits')


@pytest.mark.parametrize(('state', 'exit_code'), [('Running', 0), ('NeedsMachineAuth', 0), ('NeedsLogin', 1)])
def test_joining_ends_with_the_right_result(tmp_path: Path, state: str, exit_code: int) -> None:
    with _start(tmp_path, state=state) as process:
        # Less than the program would wait for the approval.
        assert process.wait(timeout=20) == exit_code

    _require_nothing_left(tmp_path)


def test_an_interruption_leaves_no_key_behind(tmp_path: Path) -> None:
    with _start(tmp_path, state='Starting') as process:
        while not (tmp_path / 'pid').exists():
            time.sleep(0.05)

        process.send_signal(signal.SIGTERM)

        assert process.wait(timeout=20) != 0

    _require_nothing_left(tmp_path)
