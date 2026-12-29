# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Controls a machine that this project has installed, whether it is a virtual or a real one."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, final

import re
import subprocess
import sys
import time

from rpi.remote import Connection, RemoteError


__all__ = ['SERVICES', 'Environment', 'System', 'require_no_change', 'run_rpi']

# What a configured machine runs.
SERVICES: Final[tuple[str, ...]] = (
    'chronyd',
    'coredns',
    'crond',
    'docker',
    'host-firewall',
    'rex-personal',
    'sshd',
    'tailscale',
    'zram-init',
)

_COMMAND_TIMEOUT_SECONDS: Final[float] = 1800.0
_RESTART_SECONDS: Final[float] = 300.0
_SUMMARY: Final[re.Pattern[str]] = re.compile(
    r'\[apply\] .+: \d+ unchanged, (\d+) changed, (\d+) failed, in \d+ s$', re.MULTILINE
)


@final
class Environment(Mapping[str, str]):
    """The variables of a command, which can hold secrets, so pytest must not show them when a test fails."""

    def __init__(self, variables: Mapping[str, str]) -> None:
        self._variables: Final[frozendict[str, str]] = frozendict(variables)

    def __getitem__(self, name: str) -> str:
        return self._variables[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._variables)

    def __len__(self) -> int:
        return len(self._variables)

    def __repr__(self) -> str:
        return '<environment>'


@dataclass(frozen=True, slots=True, kw_only=True)
class System:
    """An installed machine and how to reach it."""

    connection: Final[Connection]
    environment: Final[Environment]
    # pytest shows the object when a test fails, and the password of a real Raspberry Pi is a real one.
    password: Final[str] = field(repr=False)

    @final
    def rpi(self, *arguments: str) -> str:
        """Run one of the project's commands and return its output."""
        return run_rpi(arguments, self.environment)

    @final
    def restart(self) -> None:
        """Restart the machine and wait until every service was started."""
        before: Final[str] = self.shell('cat /proc/sys/kernel/random/boot_id')
        self.root_shell('(sleep 1; reboot) > /dev/null 2>&1 &')
        deadline: Final[float] = time.monotonic() + _RESTART_SECONDS

        while True:
            try:
                if self.shell('cat /proc/sys/kernel/random/boot_id') != before:
                    break
            except RemoteError:
                pass

            assert time.monotonic() < deadline, 'the machine did not come back'
            time.sleep(1)

        # The SSH server is not the last service to start.
        self.root_shell('while [ -e /run/openrc/rc.starting ]; do sleep 1; done')

    @final
    def shell(self, script: str) -> str:
        """Return the output of a script that runs as the user."""
        return self.connection.run(script)

    @final
    def root_shell(self, script: str) -> str:
        """Return the output of a script that runs as root, through sudo and the user's password."""
        try:
            return self.connection.run(
                'printf "%s\\n" "$password" | sudo -S -p "" sh -c "$script"\n',
                {'password': self.password, 'script': script},
            )
        except BaseException as error:
            # pytest also shows the arguments of the functions below this one, and the password is among them.
            raise error.with_traceback(None) from None


def require_no_change(output: str) -> None:
    """Fail unless `rpi apply` has written into `output` that it changed nothing on any host."""
    assert set(_SUMMARY.findall(output)) == {('0', '0')}, output


def run_rpi(arguments: Sequence[str], environment: Environment) -> str:
    """Run one of the project's commands in `environment` and return its output."""
    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        [sys.executable, '-m', 'rpi', *arguments],
        check=False,
        env=environment,
        stderr=subprocess.STDOUT,
        stdout=subprocess.PIPE,
        text=True,
        timeout=_COMMAND_TIMEOUT_SECONDS,
    )
    print(result.stdout)
    result.check_returncode()

    return result.stdout
