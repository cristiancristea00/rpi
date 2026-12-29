# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Package repositories and packages."""

from typing import Final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.api.operation import OperationMeta
from pyinfra.facts.apk import ApkPackages
from pyinfra.facts.server import Command
from pyinfra.operations import apk, server

from rpi.deploy.common import DOWNLOAD_ATTEMPTS, install_file, install_text
from rpi.overlay import render_repositories
from rpi.settings import Board, HostSettings


__all__ = ['configure_packages']

_REX_KEY: Final[str] = '/etc/apk/keys/hello@superlogical.com-33cd23a8.rsa.pub'
# With a tag, apk takes only packages that are asked for with the tag from the repository, and what those depend on, so
# it does not replace others of Alpine's.
_REX_REPOSITORY: Final[str] = '@rex https://pkgs.superlogical.com/rex/apk/stable\n'

_SYSTEM: Final[tuple[str, ...]] = ('chrony-nts', 'coredns', 'iproute2-ss', 'nftables', 'tzdata', 'zram-init')
_DOCKER: Final[tuple[str, ...]] = ('apparmor', 'docker-cli', 'docker-cli-compose', 'docker-engine', 'iptables')
_SERVICES: Final[tuple[str, ...]] = ('tailscale',)
_SHELL: Final[tuple[str, ...]] = (
    'bat',
    'btop',
    'curl',
    'delta',
    'eza',
    'fastfetch',
    'fd',
    'fish',
    'fzf',
    'git',
    'lazydocker',
    'neovim',
    'ripgrep',
)
# Neovim would otherwise need a C compiler to highlight these.
_GRAMMARS: Final[tuple[str, ...]] = tuple(
    f'tree-sitter-{language}' for language in ('bash', 'json', 'python', 'toml', 'yaml')
)
_RASPBERRY_PI: Final[tuple[str, ...]] = ('raspberrypi-bootloader-cutdown', 'raspberrypi-utils-vcgencmd')
_WIFI: Final[tuple[str, ...]] = ('wireless-regdb', 'wpa_supplicant')


@deploy('Packages')
def configure_packages(settings: HostSettings) -> None:
    """Install every package that the other tasks need."""
    install_file(_REX_KEY)
    repositories: Final[OperationMeta] = install_text(
        '/etc/apk/repositories', f'{render_repositories()}{_REX_REPOSITORY}'
    )
    recent_index: Final[str | None] = host.get_fact(
        Command, "find /var/cache/apk -name 'APKINDEX.*' -mtime -1 | head -n 1"
    )

    # The index ages, but refreshing it on every run would report a change every time.
    if repositories.will_change or not recent_index:
        apk.update(name='Refresh the package index', **DOWNLOAD_ATTEMPTS)

    # The variant with NTS has the same files, so the plain one has to go first.
    apk.packages(name='Remove the time service without NTS', packages=['chrony'], present=False)
    apk.packages(name='Install the packages', packages=_select_packages(settings), **DOWNLOAD_ATTEMPTS)

    # pyinfra does not know tags and would install the package again on every run.
    if 'rex' not in host.get_fact(ApkPackages):
        server.shell(name='Install Rex from its own repository', commands=['apk add rex@rex'], **DOWNLOAD_ATTEMPTS)


def _select_packages(settings: HostSettings) -> list[str]:
    return [
        *_SYSTEM,
        *_DOCKER,
        *_SERVICES,
        *_SHELL,
        *_GRAMMARS,
        *(() if settings.board is Board.Virtual else _RASPBERRY_PI),
        *(_WIFI if settings.wifi else ()),
    ]
