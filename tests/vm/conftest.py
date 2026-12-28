# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Installs Alpine in a virtual machine with the project's own commands, once for all tests."""

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import os
import subprocess
import sys
import time

import pytest

from rpi.image import fetch_image
from rpi.paths import IMAGE_DIRECTORY
from rpi.release import ImageKind, find_latest_release
from rpi.remote import Connection, RemoteError
from tests.vm.machine import VIRTUAL_DISK, Network, VirtualMachine, free_port


__all__ = ['CABLE', 'CLOSED_PORT', 'OPEN_PORT', 'SERVICES', 'SSH_PORT', 'USER_PASSWORD', 'Installation']

SSH_PORT: Final[int] = 22
# The names of the network cards. The first is eth0. The second is not configured, and its network has public addresses,
# as the internet has.
CABLE: Final[str] = 'cable'
_INTERNET: Final[str] = 'internet'
# Ports for containers; the configuration lets only the first one through the firewall.
OPEN_PORT: Final[int] = 8080
CLOSED_PORT: Final[int] = 8081

# What a configured machine runs.
SERVICES: Final[tuple[str, ...]] = (
    'chronyd',
    'crond',
    'docker',
    'host-firewall',
    'rex-personal',
    'sshd',
    'tailscale',
    'zram-init',
)

# The backslash and the quotes are there because shells disagree about them.
USER_PASSWORD: Final[str] = r"""correct\\horse 'battery' "$staple" """.strip()
_COMMAND_TIMEOUT_SECONDS: Final[float] = 1800.0
_RESTART_SECONDS: Final[float] = 300.0


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Installation:
    """The installed machine and how to reach it."""

    environment: Final[frozendict[str, str]]
    connection: Final[Connection]
    machine: Final[VirtualMachine]
    # Ports of the machine, each with the one of this computer that leads to it from its home network.
    ports: Final[frozendict[int, int]]
    # The same from the internet.
    public_ports: Final[frozendict[int, int]]

    def rpi(self, *arguments: str) -> str:
        """Run one of the project's commands and return its output."""
        return _run_rpi(arguments, self.environment)

    def configure(self, old: str, new: str) -> str:
        """Change `hosts.toml`, apply it, and return the output."""
        hosts = Path(self.environment['RPI_HOSTS_FILE'])
        text = hosts.read_text()
        assert old in text
        hosts.write_text(text.replace(old, new))

        return self.rpi('apply')

    def restart(self) -> None:
        """Restart the machine and wait until every service was started."""
        before = self.shell('cat /proc/sys/kernel/random/boot_id')
        self.root_shell('(sleep 1; reboot) > /dev/null 2>&1 &')
        deadline = time.monotonic() + _RESTART_SECONDS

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

    def terminal(self, typed: str) -> str:
        """Return what appears in the terminal of an interactive login in which `typed` is entered."""
        result = subprocess.run(
            self.connection.command('-tt'), capture_output=True, check=False, input=typed.encode(), timeout=300
        )

        return result.stdout.decode(errors='replace')

    def shell(self, script: str) -> str:
        """Return the output of a script that runs as the user."""
        return self.connection.run(script)

    def root_shell(self, script: str) -> str:
        """Return the output of a script that runs as root, through sudo and the user's password."""
        return self.connection.run(
            'printf "%s\\n" "$password" | sudo -S -p "" sh -c "$script"\n',
            {'password': USER_PASSWORD, 'script': script},
        )


@pytest.fixture(scope='module', name='installation')
def fixture_installation(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Installation]:
    directory = tmp_path_factory.mktemp('vm')
    # A file of tests can ask for another kind of drive.
    disk = getattr(request.module, 'DISK', VIRTUAL_DISK)
    release = find_latest_release(ImageKind.Virtual)
    image = fetch_image(release, IMAGE_DIRECTORY)
    dotfiles = _write_dotfiles(directory / 'dotfiles')
    ports, public_ports = (
        frozendict((port, free_port()) for port in (SSH_PORT, OPEN_PORT, CLOSED_PORT)) for _network in range(2)
    )
    environment = _write_configuration(directory, port=ports[SSH_PORT], disk=disk, dotfiles=dotfiles)

    # What `rpi prepare` expects of a flashed Raspberry Pi image. The machine starts from the image next to it.
    medium = directory / 'medium'
    medium.mkdir()
    (medium / '.alpine-release').write_text(f'alpine-rpi-{release.version} test\n')
    _run_rpi(('prepare', 'vm', str(medium)), environment)

    networks = (
        Network(name=CABLE, prefix='10.0.2', ports=ports),
        Network(name=_INTERNET, prefix='198.51.100', ports=public_ports),
    )
    machine = VirtualMachine(directory, image=image, medium=medium, networks=networks, disk=disk)

    try:
        with machine.running():
            _run_rpi(('install', 'vm', '--erase', disk), environment)

            yield Installation(
                environment=environment,
                connection=Connection(
                    host_name='vm',
                    user='alice',
                    address='127.0.0.1',
                    port=ports[SSH_PORT],
                    known_hosts=directory / 'state/vm/known_hosts',
                    identity_file=directory / 'identity',
                ),
                machine=machine,
                ports=ports,
                public_ports=public_ports,
            )
    finally:
        # Shown by pytest only if a test failed.
        print(machine.console.read_text(errors='replace')[-8000:])


@pytest.fixture(scope='module', name='configured')
def fixture_configured(installation: Installation) -> Installation:
    installation.rpi('apply')

    return installation


def _write_configuration(directory: Path, *, port: int, disk: str, dotfiles: str) -> frozendict[str, str]:
    identity = directory / 'identity'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(identity)], check=True)
    hosts = directory / 'hosts.toml'
    hosts.write_text(f"""\
[user]
name = "alice"
full_name = "Alice Example"
authorized_keys = ["{identity.with_suffix('.pub').read_text().strip()}"]
identity_file = "{identity}"

[site]
time_zone = "Europe/Bucharest"

[dotfiles]
path = "{directory / 'dotfiles'}"
commit = "{dotfiles}"

[hosts.vm]
address = "127.0.0.1"
port = {port}
board = "virtual"
disk = "{disk}"
container_ports = [{OPEN_PORT}]
kernel_nights = "even"
""")

    return frozendict(
        {
            **os.environ,
            'RPI_HOSTS_FILE': str(hosts),
            'RPI_STATE_DIRECTORY': str(directory / 'state'),
            'RPI_SECRET_USER_PASSWORD': USER_PASSWORD,
            'RPI_SECRET_TAILSCALE_KEY_VM': '',
        }
    )


def _write_dotfiles(directory: Path) -> str:
    # A small stand-in, so that the tests need neither the owner's repository nor the plugins it names.
    for name, content in {
        'bat/.config/bat/config.linux': '--style=plain\n',
        'fish/.config/fish/conf.d/20-options.fish': 'set -g fish_greeting\n',
        'fish/.config/fish/functions/dotfiles_work.fish': 'function dotfiles_work; echo from the dotfiles; end\n',
        'git/.config/git/config': '[commit]\n    gpgSign = true\n',
        'nvim/.config/nvim/init.lua': (
            "package.preload['blink.cmp.fuzzy'] = function() return { implementation_type = 'rust' } end\n"
        ),
    }.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def git(*arguments: str) -> str:
        options = ('-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgSign=false')

        return subprocess.run(
            ['git', *options, *arguments], cwd=directory, capture_output=True, check=True, text=True
        ).stdout.strip()

    git('init', '--quiet')
    git('add', '.')
    git('commit', '--quiet', '--message', 'Test')

    return git('rev-parse', 'HEAD')


def _run_rpi(arguments: Sequence[str], environment: Mapping[str, str]) -> str:
    result = subprocess.run(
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
