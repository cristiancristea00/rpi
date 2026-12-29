# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Shortcuts for operations that several tasks need."""

from collections.abc import Generator, Sequence
from io import StringIO
from pathlib import Path
from string.templatelib import Template
from typing import Final, NamedTuple, ReadOnly, TypedDict, final

from pyinfra import host
from pyinfra.api import operation
from pyinfra.api.operation import OperationMeta
from pyinfra.facts.server import Command
from pyinfra.operations import files

from rpi.apply import RESTART_MARKER
from rpi.quoting import shell


__all__ = [
    'DOWNLOAD_ATTEMPTS',
    'FILES',
    'install_file',
    'install_text',
    'read',
    'request_restart',
    'run_after_change',
    'run_service',
]

# Given to every operation that downloads something, because one dropped connection must not end a whole run.
DOWNLOAD_ATTEMPTS: Final[RetryArguments] = {'_retries': 4, '_retry_delay': 10}

# Laid out like the root directory of the Raspberry Pi, apart from `home`, which holds files for the user.
FILES: Final[Path] = Path(__file__).parent / 'files'

# What pyinfra calls a change is one of the current run. If a run ends between writing a file and restarting the service
# that reads it, the next run finds the right file and would never restart the service. So every command that puts files
# into effect leaves a checksum of them here, and runs again until the checksum is right. Only root may read the
# directory, because the Wi-Fi passphrase could be guessed from the checksum of its file.
_APPLIED: Final[str] = '/var/lib/rpi/applied'

# The exit codes of `rc-service <name> status`. Every other one is that of a stopped service.
_STARTED: Final[str] = '0'
_CRASHED: Final[str] = '32'


class RetryArguments(TypedDict):
    """How often pyinfra repeats an operation that failed."""

    _retries: ReadOnly[int]
    _retry_delay: ReadOnly[int]


@final
class _Stamp(NamedTuple):
    is_current: bool
    # Records that the files are in effect.
    command: str


def install_file(path: str, *, mode: str = '644') -> OperationMeta:
    """Copy the file that this package has for `path` to the Raspberry Pi."""
    return files.put(
        name=f'Install {path}',
        src=str(FILES / path.removeprefix('/')),
        dest=path,
        user='root',
        group='root',
        mode=mode,
    )


def install_text(path: str, text: str, *, owner: str = 'root', mode: str = '644') -> OperationMeta:
    """Write `text` to `path` on the Raspberry Pi, for the account `owner`, which has a group of the same name."""
    return files.put(name=f'Write {path}', src=StringIO(text), dest=path, user=owner, group=owner, mode=mode)


def read(command: str) -> str:
    """Return the output of `command`, which must not change anything on the Raspberry Pi."""
    return host.get_fact(Command, command) or ''


def run_after_change(name: str, command: Template, *paths: str) -> None:
    """Run `command` if the content of `paths` changed since it last succeeded, in this run or an earlier one.

    Args:
        name: What the command does. It also names the record of the checksum, so it must be unique.
        command: The shell command that puts the files into effect. Its values get quoted.
        paths: The files. One that does not exist counts as a content of its own.
    """
    _run_after_change(name=name, command=shell(command), stamp_name=name.lower().replace(' ', '-'), paths=paths)


def request_restart(name: str, *paths: str) -> None:
    """Tell the user after the run that the content of `paths` takes effect at the next restart."""
    # The FAT file system of the boot partition has no journal, so its files must not wait in memory for a power cut.
    run_after_change(name, t'sync && touch {RESTART_MARKER}', *paths)


def run_service(service: str, *paths: str, runlevel: str = 'default') -> None:
    """Start `service` now and at every boot, and restart it if it crashed or the content of `paths` changed."""
    _run_service(name=f'Run {service} with its configuration', service=service, runlevel=runlevel, paths=paths)


@operation()
def _run_after_change(command: str, stamp_name: str, paths: Sequence[str]) -> Generator[str]:
    stamp: Final[_Stamp] = _read_stamp(stamp_name, paths)

    if stamp.is_current:
        host.noop('the files are in effect')
    else:
        yield f'{command} && {stamp.command}'


@operation()
def _run_service(service: str, runlevel: str, paths: Sequence[str]) -> Generator[str]:
    link: Final[str] = f'/etc/runlevels/{runlevel}/{service}'
    # pyinfra's own operation takes a crashed service for a stopped one, and OpenRC does not start it again. It also
    # does nothing at all to a service of another runlevel than the one it is given.
    enabled, status = read(
        shell(
            t'if [ -L {link} ]; then echo yes; else echo no; fi; rc-service {service} status > /dev/null 2>&1; echo $?'
        )
    ).split()
    stamp: Final[_Stamp] = _read_stamp(service, paths)

    if enabled == 'no':
        yield shell(t'rc-update add {service} {runlevel}')

    if status == _STARTED and stamp.is_current:
        if enabled == 'yes':
            host.noop(f'{service} runs with its configuration')

        return

    # OpenRC keeps a list of all services and starts none at boot that is not in it. By itself, it renews the list only
    # if a file is newer by at least a second, and this run may have written the files of the service just now.
    yield 'rc-update --update'
    action: Final[str] = 'restart' if status in {_STARTED, _CRASHED} else 'start'
    yield f'{shell(t"rc-service {service} {action}")} && {stamp.command}'


def _read_stamp(name: str, paths: Sequence[str]) -> _Stamp:
    if not paths:
        return _Stamp(is_current=True, command='true')

    file: Final[str] = f'{_APPLIED}/{name}'
    # Not on the FAT file system of the boot partition, whose times depend on the time zone.
    timed: Final[tuple[str, ...]] = tuple(path for path in paths if not path.startswith('/boot/'))
    times: Final[Template] = t'stat -c %Y {timed}; ' if timed else t''
    # Of their content and of the time at which they were written. Without the time, a run that takes back a change made
    # by hand would find the checksum of its own files, although the service has read the others. The time is only
    # compared, so it does not matter whether the clock is right. The message about a missing file counts as well.
    checksum, *recorded = read(
        shell(t'{{ sha256sum {paths}; {times}}} 2>&1 | sha256sum | cut -d " " -f 1; cat {file} 2> /dev/null || true')
    ).split()

    return _Stamp(
        is_current=recorded == [checksum],
        command=shell(t'install -d -m 700 {_APPLIED} && echo {checksum} > {file}'),
    )
