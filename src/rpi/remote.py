# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs scripts on a Raspberry Pi through the Mac's own `ssh`.

Every connection is checked against a file of known hosts that belongs to this project, so neither the user's own file
nor a question at the terminal decides whom to trust.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Final, final

import os
import re
import shlex
import subprocess
import sys

from rpi.algorithms import HostKeyType, preferred_key_exchange, supported_host_key_types
from rpi.errors import RpiError
from rpi.log import wants_colour
from rpi.quoting import shell


__all__ = ['Connection', 'RemoteError', 'load_script', 'log_variables', 'render_ssh_configuration']

_CONNECT_TIMEOUT_SECONDS: Final[int] = 5
# ssh would otherwise wait for hours for a Raspberry Pi that lost its power or its network.
_ALIVE_INTERVAL_SECONDS: Final[int] = 15
_ALIVE_QUESTIONS: Final[int] = 4
# The exit code of `ssh` itself, as opposed to the one of the remote command.
_CONNECTION_FAILED: Final[int] = 255
# The last line of what ssh writes if the host keys are not the recorded ones, or if the file with these is missing.
_WRONG_HOST_KEYS: Final[str] = 'Host key verification failed.'
# The scripts that stay on a Raspberry Pi read this file there; the others get it sent along.
_LOG_LIBRARY: Final[str] = 'deploy/files/usr/local/lib/rpi/log.sh'
_KEY_EXCHANGE: Final[re.Pattern[str]] = re.compile(r'^debug1: kex: algorithm: (?P<method>\S+)', re.MULTILINE)
_VARIABLE: Final[re.Pattern[str]] = re.compile(r'[a-z][a-z0-9_]*')


@final
class RemoteError(RpiError):
    """A Raspberry Pi could not be reached, or a command on it failed."""


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Connection:
    """How to log in to a Raspberry Pi.

    Its host keys are recorded under `host_name`, so they stay valid when its address changes.
    """

    host_name: Final[str]
    user: Final[str]
    address: Final[str]
    port: Final[int]
    known_hosts: Final[Path]
    identity_file: Final[Path | None]

    def run(self, script: str, variables: Mapping[str, str] | None = None) -> str:
        """Run a shell script on the Raspberry Pi and return its output. Its error stream goes to the terminal.

        The script and its variables travel over the connection, so secrets among them never appear in a command line.

        Args:
            script: The text of the script.
            variables: Shell variables to set before the script starts.

        Raises:
            RemoteError: The connection or the script failed.
        """
        result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
            self.command('sh', '-s'),
            check=False,
            input=f'{_render_variables(variables or {})}{script}',
            stdout=subprocess.PIPE,
            text=True,
        )

        if result.returncode == _CONNECTION_FAILED:
            message = f'Connecting to {self.user}@{self.address} failed'
            raise RemoteError(message)

        if result.returncode != 0:
            message = f'A script on {self.address} failed with exit code {result.returncode}'
            raise RemoteError(message)

        return result.stdout

    def run_as_root(self, script: str, variables: Mapping[str, str] | None = None, *, sudo_password: str) -> str:
        """Run a shell script like `run`, but with the rights of root.

        Raises:
            RemoteError: The connection or the script failed, or the password is wrong.
        """
        return self.run(
            # `-k` makes sudo read the password even if it remembers it, so that the script never gets to see it.
            'printf "%s\\n%s" "$sudo_password" "$script" | sudo -k -S -p "" sh -s\n',
            {'sudo_password': sudo_password, 'script': f'{_render_variables(variables or {})}{script}'},
        )

    def accepts_password(self, password: str) -> bool:
        """Return whether `password` is the one with which the user may use sudo.

        Raises:
            RemoteError: The connection failed.
        """
        script: Final[str] = 'if printf "%s\\n" "$password" | sudo -k -S -p "" true 2> /dev/null; then echo yes; fi\n'

        return self.run(script, {'password': password}) == 'yes\n'

    def key_exchange(self) -> str:
        """Return the name of the key exchange that a connection to the Raspberry Pi uses.

        Raises:
            RemoteError: The connection failed.
        """
        # The last value of an option wins only if it is the first one given, so this goes before the others.
        ssh, *options = self.command('true')
        result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
            [ssh, '-o', 'LogLevel=DEBUG1', *options], capture_output=True, check=False, text=True
        )
        match: Final[re.Match[str] | None] = _KEY_EXCHANGE.search(result.stderr)

        if result.returncode != 0 or match is None:
            message: Final[str] = f'Connecting to {self.user}@{self.address} failed'
            raise RemoteError(message)

        return match['method']

    def find_problem(self) -> str | None:
        """Return why the Raspberry Pi does not accept a login, or None if it does."""
        result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
            self.command('true'), capture_output=True, check=False, errors='replace', text=True
        )

        if result.returncode == 0:
            return None

        return self.explain(result.stderr) or f'ssh ended with {result.returncode}'

    def explain(self, error: str) -> str:
        """Return what `error`, which `ssh` wrote when it could not connect, means for the user."""
        # ssh advises changing the file with the host keys. Whoever does that trusts anything that answers, or can no
        # longer log in at all.
        if _WRONG_HOST_KEYS in error:
            if not self._recorded_host_keys():
                return f'The file {self.known_hosts} has no host keys of {self.host_name}'

            return f'What answers at {self.address} does not have the recorded host keys of {self.host_name}'

        return error.strip()

    def command(self, *arguments: str, control_path: Path | None = None) -> list[str]:
        """Return the command that runs `ssh` with this project's options, followed by `arguments`.

        Args:
            arguments: The remote command, or options such as `-O exit`.
            control_path: A socket through which several commands share one connection, or None for a connection each,
                whatever the user's own configuration says.
        """
        options: Final[dict[str, str]] = {
            'BatchMode': 'yes',
            'ConnectTimeout': str(_CONNECT_TIMEOUT_SECONDS),
            'ControlPath': 'none',
            'LogLevel': 'ERROR',
            'ServerAliveCountMax': str(_ALIVE_QUESTIONS),
            'ServerAliveInterval': str(_ALIVE_INTERVAL_SECONDS),
            **self.options(),
        }

        if control_path is not None:
            options.update(ControlMaster='auto', ControlPath=_render_path(control_path), ControlPersist='60')

        flags: Final[tuple[str, ...]] = tuple(*('-o', f'{name}={value}') for name, value in options.items())

        # Options go before the address, and a remote command after it.
        if arguments and arguments[0].startswith('-'):
            return ['ssh', *flags, *arguments, self.address]

        return ['ssh', *flags, self.address, *arguments]

    def options(self) -> frozendict[str, str]:
        """Return the options of `ssh` that find and verify the Raspberry Pi and choose the account and algorithms."""
        options: Final[dict[str, str]] = {
            # Not left to the address on the command line, because a block for it in the user's own configuration would
            # take precedence. The one that `render_ssh_configuration` writes is such a block.
            'HostName': self.address,
            'GlobalKnownHostsFile': '/dev/null',
            'HostKeyAlgorithms': ','.join(self._host_key_types()),
            'HostKeyAlias': self.host_name,
            'Port': str(self.port),
            'StrictHostKeyChecking': 'yes',
            'User': self.user,
            'UserKnownHostsFile': _render_path(self.known_hosts),
        }
        key_exchange: Final[str | None] = preferred_key_exchange()

        if key_exchange is not None:
            options['KexAlgorithms'] = f'^{key_exchange}'

        if self.identity_file is not None:
            options['IdentityFile'] = _render_path(self.identity_file)
            options['IdentitiesOnly'] = 'yes'

        return frozendict(options)

    def _recorded_host_keys(self) -> str:
        return self.known_hosts.read_text(encoding='ascii') if self.known_hosts.exists() else ''

    def _host_key_types(self) -> tuple[HostKeyType, ...]:
        # The Raspberry Pi may have a key that is not recorded yet, for example since its OpenSSH supports a stronger
        # type. Asking for that one would look like an attack, although a recorded key would prove who it is.
        supported: Final[tuple[HostKeyType, ...]] = supported_host_key_types()
        recorded: Final[str] = self._recorded_host_keys()

        return tuple(key_type for key_type in supported if f' {key_type} ' in recorded) or supported


def render_ssh_configuration(connections: Mapping[str, Connection]) -> str:
    """Return a configuration with which a plain `ssh` connects like this project does.

    Args:
        connections: How to connect, by what is typed after `ssh`: a name, an address, or several of them with spaces.
    """
    lines: Final[list[str]] = ['# Written by "rpi install" and "rpi apply". Changes are lost.\n']

    for patterns, connection in connections.items():
        lines.append(f'\nHost {patterns}\n')
        lines.extend(f'    {name} {value}\n' for name, value in connection.options().items())

    return ''.join(lines)


def load_script(*names: str) -> str:
    """Return the text of the scripts `names` that come with this package, joined and ready to write log lines."""
    package: Final[Traversable] = resources.files('rpi')

    return ''.join((package / path).read_text() for path in (_LOG_LIBRARY, *(f'files/{name}' for name in names)))


def log_variables(name: str) -> frozendict[str, str]:
    """Return the variables with which a script from `load_script` writes its log lines as `name`."""
    # The script cannot see a terminal at the other end of the connection, so the Mac decides about colour.
    return frozendict(log_name=name, log_colour='always' if wants_colour(sys.stderr, os.environ) else 'never')


def _render_path(path: Path) -> str:
    # ssh replaces what follows a percent sign, and it reads a quoted path with spaces as one.
    return shlex.quote(str(path).replace('%', '%%'))


def _render_variables(variables: Mapping[str, str]) -> str:
    for name in variables:
        if _VARIABLE.fullmatch(name) is None:
            message = f'{name!r} is not a name for a shell variable'
            raise ValueError(message)

    return ''.join(shell(t'{name}={value}\n') for name, value in variables.items())
