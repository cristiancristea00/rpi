# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns what pyinfra does into log lines of this project.

pyinfra draws a table of its own for every operation, so the columns of two operations never line up, and it does not
explain the symbols in its results.
"""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, NamedTuple, final, override

import logging
import re
import time

from pyinfra.api.host import Host
from pyinfra.api.operation import OperationMeta
from pyinfra.api.state import BaseStateCallback, State
from pyinfra.context import ctx_state

import gevent


__all__ = ['ForwardingFilter', 'ProgressLog', 'write_summary']

# The lines belong to the command `rpi apply`, so they carry its tag.
_LOGGER: Final[logging.Logger] = logging.getLogger('rpi.apply')

# After this time, a line says what the run is waiting for.
_SLOW_SECONDS: Final[float] = 10.0
# An unchanged operation that took at least this long shows its duration too.
_NOTABLE_SECONDS: Final[float] = 1.0

_ESCAPE_SEQUENCE: Final[re.Pattern[str]] = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')

# What pyinfra says about a whole run, and what this project says instead. None drops a line that adds nothing.
_STAGES: Final[Mapping[str, str | None]] = frozendict(
    {
        'Loading config...': None,
        'Loading inventory...': None,
        'Connecting to hosts...': 'Connecting',
        'Connected': 'Connected',
        'Preparing operation files...': 'Comparing the current state with the wanted one',
        'Skipping change detection': None,
        # An operation that only another host needs. The line does not name it.
        'Skipped': None,
        'Beginning operation run...': 'Making the changes',
        'Disconnecting from hosts...': None,
        # The reason was logged for each host.
        'pyinfra error: No hosts remaining!': None,
    }
)
# The starts of lines that `ProgressLog` replaces, or that only name files of this package.
_REPLACED: Final[tuple[str, ...]] = ('Starting operation:', 'Error: executed ', 'Loading: ', 'Ready: ', 'noop: ')


@final
class _Running(NamedTuple):
    position: int
    began: float
    reminder: gevent.Greenlet


@final
@dataclass(slots=True, kw_only=True)
class _HostProgress:
    """How far the run is on one host."""

    total: Final[int]
    position: int = 0
    unchanged: int = 0
    changed: int = 0
    failed: Final[list[str]] = field(default_factory=list)
    running: Final[dict[str, _Running]] = field(default_factory=dict)
    # What pyinfra wrote about a failed attempt, until it is known whether it repeats the operation.
    problems: Final[list[str]] = field(default_factory=list)
    # In seconds, by the hash of the operation, from its end until its result is known.
    durations: Final[dict[str, float]] = field(default_factory=dict)


@final
class ForwardingFilter(logging.Filter):
    """Passes the lines of pyinfra's logger on to the log of this project and keeps them from pyinfra's own output."""

    @override
    def filter(self, record: logging.LogRecord) -> bool:
        # pyinfra marks the result of an operation, which `ProgressLog` reports together with its name.
        if not hasattr(record, 'pyinfra_status_changed'):
            _forward(record.levelno, _ESCAPE_SEQUENCE.sub('', record.getMessage()).strip())

        return False


@final
class ProgressLog(BaseStateCallback):
    """Writes a line for every operation on every host, and counts the results."""

    def __init__(self) -> None:
        """Start the clock of the run."""
        self._began: Final[float] = time.monotonic()
        self._hosts: Final[dict[str, _HostProgress]] = {}

    @staticmethod
    def register(state: State) -> None:
        """Add a log to `state` unless it has one, because pyinfra runs the caller once for every host."""
        if next(_progress_logs(state), None) is None:
            state.add_callback_handler(ProgressLog())

    # pyinfra declares its hooks as static methods and calls them on the instance.
    @override
    def operation_host_start(self, state: State, host: Host, op_hash: str) -> None:
        if not _is_own_operation(state, host, op_hash):
            return

        progress: Final[_HostProgress] = self._hosts.setdefault(host.name, _HostProgress(total=len(state.ops[host])))
        progress.position += 1
        place: Final[str] = _render_place(host, position=progress.position, total=progress.total)
        progress.running[op_hash] = _Running(
            position=progress.position,
            began=time.monotonic(),
            reminder=gevent.spawn_later(
                _SLOW_SECONDS, _LOGGER.info, '%s Running    %s', place, _operation_name(state, op_hash)
            ),
        )

    @override
    def operation_host_success(self, state: State, host: Host, op_hash: str, retry_count: int = 0) -> None:
        # pyinfra stores the result only after this call, so `operation_end` reports it.
        progress: Final[_HostProgress | None] = self._hosts.get(host.name)

        if progress is not None and op_hash in progress.running:
            running: Final[_Running] = progress.running[op_hash]
            running.reminder.kill()
            progress.durations[op_hash] = time.monotonic() - running.began
            self._write_problems(host, progress, level=logging.ERROR)

    @override
    def operation_host_retry(self, state: State, host: Host, op_hash: str, retry_num: int, max_retries: int) -> None:
        progress: Final[_HostProgress | None] = self._hosts.get(host.name)

        if progress is not None and op_hash in progress.running:
            self._write_problems(host, progress, level=logging.WARNING)

    def keep_problem(self, host: Host, text: str) -> bool:
        """Keep `text` until the end of the attempt, and return False if no operation runs on `host`."""
        progress: Final[_HostProgress | None] = self._hosts.get(host.name)

        if progress is None or not progress.running:
            return False

        progress.problems.append(text)

        return True

    @staticmethod
    def _write_problems(host: Host, progress: _HostProgress, *, level: int) -> None:
        for problem in progress.problems:
            _LOGGER.log(level, '%s: %s', _label(host), problem)

        progress.problems.clear()

    @override
    def operation_host_error(
        self, state: State, host: Host, op_hash: str, retry_count: int = 0, max_retries: int = 0
    ) -> None:
        # Here, because pyinfra does not call `operation_end` if no host is left.
        progress: Final[_HostProgress | None] = self._hosts.get(host.name)

        if progress is None or op_hash not in progress.running:
            return

        running: Final[_Running] = progress.running.pop(op_hash)
        running.reminder.kill()
        self._write_problems(host, progress, level=logging.ERROR)
        name: Final[str] = _operation_name(state, op_hash)
        progress.failed.append(name)
        _LOGGER.error(
            '%s Failed     %s (%.1f s)',
            _render_place(host, position=running.position, total=progress.total),
            name,
            time.monotonic() - running.began,
        )

    @override
    def operation_end(self, state: State, op_hash: str) -> None:
        for host in state.inventory:
            progress = self._hosts.get(host.name)

            if progress is not None and op_hash in progress.durations:
                self._report_result(state, host, op_hash, progress=progress)

    def write_results(self, state: State) -> None:
        """Write how many operations changed something, failed, or never ran, for every host."""
        seconds: Final[float] = time.monotonic() - self._began

        for name, progress in self._hosts.items():
            host = state.inventory.get_host(name)
            self._finish_interrupted(state, host, progress=progress)
            done = progress.unchanged + progress.changed + len(progress.failed)
            missing = f', {progress.total - done} not run' if done < progress.total else ''
            _LOGGER.log(
                logging.ERROR if progress.failed or missing else logging.INFO,
                '%s: %d unchanged, %d changed, %d failed%s, in %.0f s',
                *(_label(host), progress.unchanged, progress.changed, len(progress.failed), missing, seconds),
            )

            for operation in progress.failed:
                _LOGGER.error('%s: Failed: %s', _label(host), operation)

    def _finish_interrupted(self, state: State, host: Host, *, progress: _HostProgress) -> None:
        # An exception on one host ends the run for all, and pyinfra then calls none of the hooks that report a result.
        for op_hash in tuple(progress.running):
            if op_hash in progress.durations and state.ops[host][op_hash].operation_meta.is_complete():
                self._report_result(state, host, op_hash, progress=progress)
            else:
                self.operation_host_error(state, host, op_hash)

    @staticmethod
    def _report_result(state: State, host: Host, op_hash: str, *, progress: _HostProgress) -> None:
        seconds: Final[float] = progress.durations.pop(op_hash)
        running: Final[_Running] = progress.running.pop(op_hash)
        result: Final[OperationMeta] = state.ops[host][op_hash].operation_meta
        name: Final[str] = _operation_name(state, op_hash)
        has_changed: Final[bool] = result.did_change()

        if has_changed:
            progress.changed += 1
        else:
            progress.unchanged += 1

        _LOGGER.info(
            '%s %-10s %s%s',
            _render_place(host, position=running.position, total=progress.total),
            'Changed' if has_changed else 'Unchanged',
            name,
            f' ({seconds:.1f} s)' if has_changed or seconds >= _NOTABLE_SECONDS else '',
        )

        if has_changed:
            for line in _readable_lines((*result.stdout_lines, *result.stderr_lines)):
                _LOGGER.info('%s:     %s', _label(host), line)


def write_summary() -> None:
    """Write what the run in this process has done, or what it would do, if it came as far as the operations."""
    if not ctx_state.isset() or not ctx_state.get().initialised:
        return

    state: Final[State] = ctx_state.get()

    # pyinfra looks for changes in advance only in a dry run, because the other one is started with --yes.
    if state.should_check_for_changes():
        _write_plan(state)
    else:
        for log in _progress_logs(state):
            log.write_results(state)


def _write_plan(state: State) -> None:
    for host in state.inventory:
        # One that failed was not compared, or not completely, and its error is in the log.
        if host not in state.active_hosts:
            continue

        operations = state.ops[host]
        changes = [
            _operation_name(state, op_hash)
            for op_hash in state.get_op_order()
            if op_hash in operations and operations[op_hash].operation_meta.will_change
        ]

        for change in changes:
            _LOGGER.info('%s: Would change: %s', _label(host), change)

        _LOGGER.info('%s: %d of %d operations would change something', _label(host), len(changes), len(operations))


def _progress_logs(state: State) -> Iterator[ProgressLog]:
    return (handler for handler in state.callback_handlers if isinstance(handler, ProgressLog))


def _is_own_operation(state: State, host: Host, op_hash: str) -> bool:
    # One that another operation starts belongs to that one, and one that is not for this host is only skipped.
    return op_hash in state.ops[host] and state.ops[host][op_hash].parent_op_hash is None


def _operation_name(state: State, op_hash: str) -> str:
    # pyinfra writes it as `Group | Operation`.
    return ', '.join(sorted(state.get_op_meta(op_hash).names)).replace(' | ', ': ')


def _render_place(host: Host, *, position: int, total: int) -> str:
    return f'{_label(host)}: [{position:{len(str(total))}}/{total}]'


def _label(host: Host) -> str:
    # The inventory of this project has one, which starts with the model.
    return host.data.get('label') or host.name


def _readable_lines(lines: Sequence[str]) -> Iterator[str]:
    for line in lines:
        # A progress bar writes over its line again and again, and only its last state is of interest.
        text = _ESCAPE_SEQUENCE.sub('', line).rstrip().rpartition('\r')[2].strip()

        if text:
            yield text


def _forward(level: int, text: str) -> None:
    # pyinfra puts the name of the host in front of a line, without a mark that tells it from the text.
    first, _, rest = text.partition(' ')
    host: Final[Host | None] = _hosts().get(first)
    message: Final[str] = text if host is None else rest.strip()

    replacement: Final[str | None] = None if message.startswith(_REPLACED) else _STAGES.get(message, message)

    if not replacement:
        return

    # pyinfra reports a failed attempt as an error, before it says whether it will repeat it.
    if level == logging.ERROR and host is not None:
        for log in _progress_logs(ctx_state.get()):
            if log.keep_problem(host, replacement):
                return

    _LOGGER.log(level, '%s%s', '' if host is None else f'{_label(host)}: ', replacement)


def _hosts() -> Mapping[str, Host]:
    if not ctx_state.isset() or not ctx_state.get().initialised:
        return {}

    return {host.name: host for host in ctx_state.get().inventory}
