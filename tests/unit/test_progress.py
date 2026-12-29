# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs pyinfra on this computer, through the project's connector and a stand-in for `ssh`."""

from pathlib import Path
from typing import Final, NamedTuple, final

import os
import re
import subprocess
import sys


# The last two arguments are the address, which is the name of the host here, and the command.
_SSH: Final[tuple[str, ...]] = (
    '#!/bin/sh',
    '[ "$1" != -Q ] || exec echo ssh-ed25519',
    'while [ $# -gt 2 ]; do shift; done',
    '[ "$1" != unreachable ] || { echo "Operation timed out" >&2; exit 255; }',
    '[ "$1" != exit ] || exit 0',
    'exec sh -c "$2"',
)
_INVENTORY: Final[str] = """\
from pathlib import Path

from rpi.keychain import KeychainError
from rpi.remote import Connection


def read_password(name):
    if name == 'forgotten':
        raise KeychainError('The Keychain does not have its password')

    return ''


everyone = [
    (
        f'@openssh/{{name}}',
        {{
            'connection': Connection(
                host_name=name, user='test', address=name, port=22, known_hosts=Path('none'), identity_file=None
            ),
            # With a space, as the names of the models have.
            'label': f'Machine {{name}}',
            'read_sudo_password': lambda name=name: read_password(name),
        }},
    )
    for name in {names!r}
]
"""
_DEPLOY: Final[str] = """\
from pyinfra import host
from pyinfra.api import deploy, operation
from pyinfra.context import ctx_state
from pyinfra.facts.server import Command
from pyinfra.operations import files, server

from rpi.deploy import progress

progress._SLOW_SECONDS = {slow_seconds}
progress.ProgressLog.register(ctx_state.get())


@operation()
def explode():
    if host.name == 'one':
        raise RuntimeError('an unexpected error')

    yield 'echo survived'


@operation()
def ask():
    host.get_fact(Command, 'echo no answer >&2; exit 1')
    yield 'echo survived'


@deploy('Greetings')
def greet():
    files.directory(name='Keep the directory', path='.')
{operations}


greet()
"""


@final
class _Run(NamedTuple):
    exit_code: int
    # Without the times and the durations.
    lines: tuple[str, ...]

    def of(self, host: str) -> tuple[str, ...]:
        """Return the lines of one host, each without its name."""
        return tuple(
            line.replace(f'[apply] Machine {host}: ', '', count=1)
            for line in self.lines
            if f'[apply] Machine {host}: ' in line
        )


def _run(
    directory: Path,
    *operations: str,
    hosts: tuple[str, ...] = ('one',),
    option: str = '--yes',
    # More than any operation here takes, also on a slow computer.
    slow_seconds: float = 60.0,
) -> _Run:
    ssh: Final[Path] = directory / 'ssh'
    ssh.write_text(''.join(f'{line}\n' for line in _SSH))
    ssh.chmod(0o755)
    (directory / 'inventory.py').write_text(_INVENTORY.format(names=hosts))
    (directory / 'deploy.py').write_text(
        _DEPLOY.format(operations='\n'.join(f'    {operation}' for operation in operations), slow_seconds=slow_seconds)
    )
    result: Final[subprocess.CompletedProcess[str]] = subprocess.run(
        [sys.executable, '-m', 'rpi.deploy', '--json', option, 'inventory.py', 'deploy.py'],
        check=False,
        cwd=directory,
        env={**os.environ, 'NO_COLOR': '1', 'PATH': f'{directory}:{os.environ["PATH"]}'},
        stderr=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        text=True,
        timeout=60,
    )

    return _Run(
        exit_code=result.returncode,
        lines=tuple(
            re.sub(r'^\[[^]]*\] | \(\d+\.\d s\)$|, in \d+ s$', '', line) for line in result.stderr.splitlines()
        ),
    )


def test_every_operation_has_one_line(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        r"server.shell(name='Say hello', commands=['printf \"0%%\\r100%%\\n\"; echo hello >&2'])",
        "server.shell(name='Say goodbye', commands=['true'])",
    )

    assert run.exit_code == 0
    # Those of pyinfra have the common form too.
    assert all(re.match(r'\[[A-Z]+\] \[apply\] ', line) for line in run.lines), run.lines
    assert run.of('one') == (
        '[INFO] Connected',
        '[INFO] [1/3] Unchanged  Greetings: Keep the directory',
        '[INFO] [2/3] Changed    Greetings: Say hello',
        # Only the last state of a progress bar.
        '[INFO]     100%',
        '[INFO]     hello',
        '[INFO] [3/3] Changed    Greetings: Say goodbye',
        '[INFO] 1 unchanged, 2 changed, 0 failed',
    )


def test_a_failure_says_why_and_what_did_not_run(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "server.shell(name='Try something', commands=['echo no space left >&2; exit 1'])",
        "server.shell(name='Say goodbye', commands=['true'])",
    )

    assert run.exit_code == 1
    assert run.of('one')[2:] == (
        '[ERROR] no space left',
        '[ERROR] [2/3] Failed     Greetings: Try something',
        '[ERROR] 1 unchanged, 0 changed, 1 failed, 1 not run',
        '[ERROR] Failed: Greetings: Try something',
    )


def test_hosts_are_counted_apart(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "server.shell(name='Try something', commands=['false' if host.name == 'one' else 'true'])",
        "if host.name != 'one': server.shell(name='Only here', commands=['true'])",
        hosts=('one', 'another'),
    )

    assert run.exit_code == 1
    assert '[ERROR] 1 unchanged, 0 changed, 1 failed' in run.of('one')
    # pyinfra says that without a name when an operation is only for another host.
    assert not any('Skipped' in line for line in run.lines)
    assert '[INFO] [3/3] Changed    Greetings: Only here' in run.of('another')
    assert '[INFO] 1 unchanged, 2 changed, 0 failed' in run.of('another')


def test_an_exception_hides_no_result(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "explode(name='Explode')",
        "server.shell(name='Say goodbye', commands=['true'])",
        hosts=('one', 'another'),
    )

    assert run.exit_code != 0
    assert run.of('one')[-2:] == (
        '[ERROR] 1 unchanged, 0 changed, 1 failed, 1 not run',
        '[ERROR] Failed: Greetings: Explode',
    )
    # It finished the same operation, but pyinfra did not come to report that.
    assert '[INFO] [2/3] Changed    Greetings: Explode' in run.of('another')
    assert run.of('another')[-1] == '[ERROR] 1 unchanged, 1 changed, 0 failed, 1 not run'


def test_a_host_without_a_password_does_not_stop_the_others(tmp_path: Path) -> None:
    run: Final[_Run] = _run(tmp_path, hosts=('one', 'forgotten'))

    assert run.exit_code == 1
    assert run.of('forgotten') == ('[ERROR] The Keychain does not have its password',)
    assert run.of('one')[-1] == '[INFO] 1 unchanged, 0 changed, 0 failed'


def test_a_slow_operation_says_what_it_is(tmp_path: Path) -> None:
    run: Final[_Run] = _run(tmp_path, "server.shell(name='Take a nap', commands=['sleep 1'])", slow_seconds=0.5)

    assert '[INFO] [2/2] Running    Greetings: Take a nap' in run.of('one')
    assert not any('Running    Greetings: Keep' in line for line in run.lines)


def test_a_repeated_attempt_is_a_warning(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "server.shell(name='Try twice', commands=['mkdir twice || exit 0; echo busy >&2; exit 1'], _retries=1, "
        '_retry_delay=0)',
    )

    assert run.exit_code == 0
    assert run.of('one')[2:] == (
        '[WARNING] busy',
        '[INFO] Retrying Greetings | Try twice (attempt 1/1) after 0s...',
        '[INFO] [2/2] Changed    Greetings: Try twice',
        # What the attempt that worked has written.
        '[INFO]     mkdir: twice: File exists',
        '[INFO] 1 unchanged, 1 changed, 0 failed',
    )


def test_only_the_last_failed_attempt_is_an_error(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "server.shell(name='Try twice', commands=['echo busy >&2; exit 1'], _retries=1, _retry_delay=0)",
    )

    assert run.exit_code == 1
    assert [line for line in run.of('one') if line.endswith('busy')] == ['[WARNING] busy', '[ERROR] busy']


def test_what_is_not_repeated_stays_an_error(tmp_path: Path) -> None:
    # A question to the machine that fails ends the run for it, although the operation could be repeated.
    run: Final[_Run] = _run(tmp_path, "ask(name='Ask', _retries=2, _retry_delay=0)")

    assert run.exit_code == 1
    assert '[ERROR] no answer' in run.of('one')
    assert not any(line.startswith('[WARNING]') for line in run.of('one')), run.lines


def test_a_dry_run_does_not_judge_a_host_that_it_did_not_see(tmp_path: Path) -> None:
    run: Final[_Run] = _run(
        tmp_path,
        "files.directory(name='Create another', path='another')",
        hosts=('one', 'unreachable'),
        option='--dry',
    )

    assert run.exit_code == 1
    assert run.of('one')[-2:] == (
        '[INFO] Would change: Greetings: Create another',
        '[INFO] 1 of 2 operations would change something',
    )
    assert run.of('unreachable') == ('[ERROR] Operation timed out',)
    assert not (tmp_path / 'another').exists()
