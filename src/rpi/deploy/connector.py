# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets pyinfra work through the Mac's own `ssh`.

pyinfra comes with an SSH library that knows no post-quantum host keys or signatures. This connector uses `ssh` instead,
with the same options and pinned host keys as the rest of the project. It also sends the password for `sudo` over the
input stream. pyinfra itself would put it into a command line, which every process on the Raspberry Pi can read.
"""

from collections.abc import Callable, Iterable, Iterator
from io import IOBase
from pathlib import Path
from typing import IO, Final, NamedTuple, ReadOnly, TypedDict, Unpack, cast, final, override

import shutil
import tempfile

from gevent.subprocess import PIPE, Popen
from pyinfra.api import StringCommand
from pyinfra.api.arguments import ConnectorArguments
from pyinfra.api.exceptions import ConnectError
from pyinfra.api.host import Host
from pyinfra.api.output import echo
from pyinfra.api.state import State
from pyinfra.api.util import get_file_io
from pyinfra.connectors.base import BaseConnector, DataMeta
from pyinfra.connectors.util import CommandOutput, make_unix_command_for_host, read_output_buffers

import gevent

from rpi.keychain import KeychainError
from rpi.quoting import shell
from rpi.remote import Connection


__all__ = ['ConnectorData', 'OpenSshConnector']


class ConnectorData(TypedDict):
    """What the inventory has to provide for a host."""

    connection: ReadOnly[Connection]
    # Called once, when the host is connected.
    read_sudo_password: ReadOnly[Callable[[], str]]


# A lost connection or power cut must not leave half a file, which could keep the Raspberry Pi from starting or let
# others in. So the content goes to a file next to the target, which then takes its place. The size is compared, because
# a lost connection looks like the end of the content.
_WRITE_FILE: Final[str] = """\
set -eu
umask 077
new=$(mktemp "$target.XXXXXX")
trap 'rm -f "$new"' EXIT
cat > "$new"
[ "$(stat -c %s "$new")" -eq "$size" ]
if [ -e "$target" ]; then
    chown "$(stat -c %u:%g "$target")" "$new"
    chmod "$(stat -c %a "$target")" "$new"
fi
fsync "$new"
mv -f "$new" "$target"
"""


@final
class _Result(NamedTuple):
    exit_code: int
    output: CommandOutput


@final
class _RemoteCommand(NamedTuple):
    text: str
    # What the command reads, and before it what sudo reads.
    content: bytes


@final
class OpenSshConnector(BaseConnector):
    """Runs commands and copies files with `ssh`, over one connection that stays open during a run."""

    handles_execution = True
    data_cls = ConnectorData
    data_meta = {  # ruff: ignore[mutable-class-default] (the base class declares the type)
        'connection': DataMeta('How to log in'),
        'read_sudo_password': DataMeta('How to get the password of the user'),
    }

    def __init__(self, state: State, host: Host) -> None:
        """Create the connector for one host, without connecting."""
        super().__init__(state, host)
        self._connection: Final[Connection] = self.data['connection']
        self._read_sudo_password: Final[Callable[[], str]] = self.data['read_sudo_password']
        # Empty until the host is connected.
        self._sudo_password: str = ''
        # For the socket of the shared connection. Exists while the host is connected.
        self._directory: Path | None = None

    @override
    @staticmethod
    def make_names_data(name: str) -> Iterator[tuple[str, dict[str, object], list[str]]]:
        yield name, {}, []

    @override
    def connect(self) -> None:
        try:
            self._sudo_password = self._read_sudo_password()
        except KeychainError as error:
            # Any other type would end the run for all hosts.
            raise ConnectError(str(error)) from None

        # Below /tmp, because the path of a socket may have only about 100 characters and macOS's own directory for
        # temporary files uses half of them.
        self._directory = Path(tempfile.mkdtemp(prefix='rpi-', dir='/tmp'))
        exit_code, output = self._execute('true', b'')

        if exit_code != 0:
            self.disconnect()
            raise ConnectError(self._connection.explain(output.stderr))

    @override
    def disconnect(self) -> None:
        if self._directory is None:
            return

        with Popen(self._ssh('-O', 'exit'), stdin=PIPE, stdout=PIPE, stderr=PIPE) as process:
            process.communicate()

        shutil.rmtree(self._directory, ignore_errors=True)
        self._directory = None

    @override
    def run_shell_command(
        self,
        command: StringCommand,
        print_output: bool = False,
        print_input: bool = False,
        **arguments: Unpack[ConnectorArguments],
    ) -> tuple[bool, CommandOutput]:
        if (
            arguments.pop('_su_user', None)
            or arguments.pop('_doas', False)
            or arguments.pop('_dzdo', False)
            or arguments.pop('_get_pty', False)
        ):
            message: Final[str] = 'the connector supports no way to change the user but sudo, and no terminals'
            raise NotImplementedError(message)

        use_sudo: Final[bool] = bool(arguments.pop('_sudo', False))
        sudo_user: Final[str | None] = arguments.pop('_sudo_user', None)
        timeout: Final[int | None] = arguments.pop('_timeout', None)
        success_exit_codes: Final[tuple[int, ...]] = tuple(arguments.pop('_success_exit_codes', None) or (0,))
        content: Final[bytes] = _encode_input(arguments.pop('_stdin', None))
        unix_command: Final[StringCommand] = make_unix_command_for_host(self.state, self.host, command, **arguments)

        if print_input:
            echo(f'{self.host.print_prefix}>>> {unix_command}', err=True)

        exit_code, output = self._execute(
            unix_command.get_raw_value(),
            content,
            sudo_user=(sudo_user or 'root') if use_sudo else None,
            timeout=timeout,
            print_output=print_output,
        )

        return exit_code in success_exit_codes, output

    @override
    def put_file(
        self,
        filename_or_io: str | IOBase,
        remote_filename: str,
        remote_temp_filename: str | None = None,
        print_output: bool = False,
        print_input: bool = False,
        **arguments: Unpack[ConnectorArguments],
    ) -> bool:
        with get_file_io(cast('str | IO[bytes]', filename_or_io)) as file:
            data = file.read()

        content: Final[bytes] = data.encode() if isinstance(data, str) else data
        # New files are private until pyinfra sets the mode that the operation asks for.
        exit_code, output = self._execute(
            shell(t'target={remote_filename}\nsize={len(content)}\n') + _WRITE_FILE,
            content,
            sudo_user=_file_user(arguments),
            print_output=print_output,
        )

        if exit_code != 0:
            message: Final[str] = f'Writing {remote_filename} failed: {output.stderr}'
            raise OSError(message)

        return True

    @override
    def get_file(
        self,
        remote_filename: str,
        filename_or_io: str | IOBase,
        remote_temp_filename: str | None = None,
        print_output: bool = False,
        print_input: bool = False,
        **arguments: Unpack[ConnectorArguments],
    ) -> bool:
        command: Final[_RemoteCommand] = self._prepare(shell(t'cat {remote_filename}'), b'', _file_user(arguments))

        with Popen(self._ssh(command.text), stdin=PIPE, stdout=PIPE, stderr=PIPE) as process:
            data, error = process.communicate(command.content)

        if process.returncode != 0:
            raise OSError(error.decode(errors='replace'))

        with get_file_io(cast('str | IO[bytes]', filename_or_io), 'wb') as file:
            file.write(data)

        return True

    def _execute(
        self,
        command: str,
        content: bytes,
        *,
        sudo_user: str | None = None,
        timeout: int | None = None,
        print_output: bool = False,
    ) -> _Result:
        remote_command: Final[_RemoteCommand] = self._prepare(command, content, sudo_user)

        with Popen(self._ssh(remote_command.text), stdin=PIPE, stdout=PIPE, stderr=PIPE) as process:
            # For the type checker.
            assert process.stdin is not None  # ruff: ignore[assert]
            assert process.stdout is not None  # ruff: ignore[assert]
            assert process.stderr is not None  # ruff: ignore[assert]
            # At the same time as the output is read, or a long input could wait for a command that waits to write.
            writer: Final[gevent.Greenlet] = gevent.spawn(_write_all, process.stdin, remote_command.content)

            try:
                output: Final[CommandOutput] = read_output_buffers(
                    _decode_lines(process.stdout),
                    _decode_lines(process.stderr),
                    timeout=timeout,
                    print_output=print_output,
                    print_prefix=self.host.print_prefix,
                )
            except TimeoutError:
                process.kill()
                raise
            finally:
                writer.join(timeout=1)

            return _Result(process.wait(), output)

    def _prepare(self, command: str, content: bytes, sudo_user: str | None) -> _RemoteCommand:
        # For the user itself, sudo would ask for no password, which would then stay in the input of the command, where
        # every program of the user could read it.
        if sudo_user is None or sudo_user == self._connection.user:
            return _RemoteCommand(command, content)

        # `-k` makes sudo read the password every time, even if it remembers it, for the same reason. sudo reads no
        # further than the end of the line.
        return _RemoteCommand(
            shell(t"sudo -k -S -p '' -u {sudo_user} sh -c {command}"),
            self._sudo_password.encode() + b'\n' + content,
        )

    def _ssh(self, *arguments: str) -> list[str]:
        return self._connection.command(
            *arguments, control_path=None if self._directory is None else self._directory / 'ssh'
        )


def _file_user(arguments: ConnectorArguments) -> str | None:
    return (arguments.get('_sudo_user') or 'root') if arguments.get('_sudo') else None


def _decode_lines(stream: Iterable[bytes]) -> Iterator[str]:
    # pyinfra would stop reading at the first byte that is not valid, and the command would wait for it forever.
    return (line.decode(errors='replace') for line in stream)


def _write_all(stream: IO[bytes], content: bytes) -> None:
    try:
        with stream:
            stream.write(content)
    except BrokenPipeError:
        # The command ended without reading all of its input. Its exit code says whether that is an error.
        pass


def _encode_input(content: object) -> bytes:
    match content:
        case None:
            return b''
        case str():
            return f'{content}\n'.encode()
        case list() | tuple():
            return ''.join(f'{line}\n' for line in content).encode()
        case _:
            message: Final[str] = f'the connector does not support input of the type {type(content).__name__}'
            raise NotImplementedError(message)
