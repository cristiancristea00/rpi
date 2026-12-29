# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""fish, the owner's dotfiles, the banner, and the shortcuts."""

from io import BytesIO
from pathlib import PurePosixPath
from typing import Final, NamedTuple, final

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.facts.server import Command
from pyinfra.operations import files, server

from rpi.deploy.common import DOWNLOAD_ATTEMPTS, FILES, install_file, install_text, run_after_change
from rpi.dotfiles import pack_dotfiles
from rpi.logo import render_logo
from rpi.quoting import shell
from rpi.settings import Board, DotfilesSettings, HostSettings, UserSettings


__all__ = ['configure_shell']

_FUNCTIONS: Final[tuple[str, ...]] = ('compose', 'fish_greeting', 'logs', 'svc', 'update-now')
_COMPLETIONS: Final[tuple[str, ...]] = ('compose', 'logs', 'svc')

# Finds out for the banner what only root can.
_COLLECTOR: Final[str] = '/usr/local/lib/rpi/collect-status'
_CRON_TABLE: Final[str] = '/etc/crontabs/root'


@final
class _Theme(NamedTuple):
    url: str
    path: str
    sha256: str


_CATPPUCCIN: Final[str] = 'https://raw.githubusercontent.com/catppuccin'
_EZA: Final[str] = f'{_CATPPUCCIN}/eza/70f805f6cc27fa5b91750b75afb4296a0ec7fec9/themes'
# The dotfiles name these files but leave it to their installer to download them.
_THEMES: Final[tuple[_Theme, ...]] = (
    _Theme(
        f'{_CATPPUCCIN}/delta/011516f5d14f66b771b3e716f29c77231e008c74/catppuccin.gitconfig',
        '.config/git/catppuccin.gitconfig',
        'f0580ada6b1e3767b718b25116a2ababec314474a12d1a796c917ef93d63b455',
    ),
    _Theme(
        f'{_EZA}/mocha/catppuccin-mocha-mauve.yml',
        '.config/eza-mocha/theme.yml',
        '4870baf68074aab617a51148f758a22d33235f814135d243615e402d2eb0fdb7',
    ),
    _Theme(
        f'{_EZA}/latte/catppuccin-latte-mauve.yml',
        '.config/eza-latte/theme.yml',
        '76b4df61bbcc83e0c40f5a7e121aab4641aaa8f7f0932a04cce03237a7d41d12',
    ),
    _Theme(
        f'{_CATPPUCCIN}/btop/f437574b600f1c6d932627050b15ff5153b58fa3/themes/catppuccin_mocha.theme',
        '.config/btop/themes/catppuccin_mocha.theme',
        '4c7469ab9bda282c1ff606aca37c9c0b84cd0cb66d041e4e7e1fed39791f4644',
    ),
)


@deploy('Shell')
def configure_shell(settings: HostSettings, user: UserSettings, dotfiles: DotfilesSettings | None) -> None:
    """Set up fish for everyone, and the owner's own configuration for the user."""
    install_file('/etc/profile.d/zz-fish.sh')
    install_file('/etc/fish/conf.d/rpi.fish')

    for name in _FUNCTIONS:
        install_file(f'/etc/fish/functions/{name}.fish')

    for name in _COMPLETIONS:
        install_file(f'/etc/fish/completions/{name}.fish')

    _install_banner(settings.board)

    if dotfiles is not None:
        _install_dotfiles(user, dotfiles)


def _install_banner(board: Board) -> None:
    install_file('/etc/fastfetch/config.jsonc')
    install_text('/etc/rpi/logo.txt', render_logo(board))
    install_file('/usr/local/lib/rpi/banner', mode='755')
    install_file(_COLLECTOR, mode='755')

    _schedule_collector('every five minutes', pattern=r'\*/5', when='*/5 * * * *')
    # The file with the values is gone after a start, and Docker needs a moment until it answers.
    _schedule_collector('after a start', pattern='@reboot', when='@reboot sleep 30;')
    # crond looks only at the time of the directory, which a new line in the file does not change. Otherwise, it reads
    # the file again once an hour.
    run_after_change('Tell crond about the new jobs', t'touch /etc/crontabs', _CRON_TABLE)
    run_after_change('Collect the values for the banner now', t'{_COLLECTOR}', _COLLECTOR)


def _schedule_collector(name: str, *, pattern: str, when: str) -> None:
    files.line(
        name=f'Collect the values for the banner {name}',
        path=_CRON_TABLE,
        line=f'^{pattern} .*{_COLLECTOR}$',
        replace=f'{when} {_COLLECTOR}',
        ensure_newline=True,
    )


def _install_dotfiles(user: UserSettings, dotfiles: DotfilesSettings) -> None:
    home: Final[PurePosixPath] = PurePosixPath('/home') / user.name
    installed: Final[str | None] = host.get_fact(
        Command, shell(t'cat {home}/.local/state/rpi/dotfiles-commit 2> /dev/null || true')
    )

    for directory in sorted({(home / theme.path).parent for theme in _THEMES}):
        files.directory(name=f'Create {directory}', path=str(directory), _sudo_user=user.name)

    for theme in _THEMES:
        files.download(
            name=f'Download the theme {theme.path}',
            src=theme.url,
            dest=str(home / theme.path),
            sha256sum=theme.sha256,
            _sudo_user=user.name,
            **DOWNLOAD_ATTEMPTS,
        )

    for source, target in (('btop.conf', '.config/btop/btop.conf'), ('gitconfig', '.gitconfig')):
        files.put(
            name=f'Install {target}',
            src=str(FILES / 'home' / source),
            dest=str(home / target),
            mode='644',
            # Not as root, whom a link in the user's own directory could lead to any other file.
            _sudo_user=user.name,
        )

    # The files are replaced only for a new commit. Neovim writes into its own directory, which would otherwise look
    # like a difference on every run.
    if installed == dotfiles.commit:
        return

    archive: Final[str] = f'/tmp/dotfiles-{dotfiles.commit}.tar'  # ruff: ignore[hardcoded-temp-file] (removed by the script)
    files.put(
        name='Copy the dotfiles',
        src=BytesIO(pack_dotfiles(dotfiles)),
        dest=archive,
        mode='600',
        _sudo_user=user.name,
    )
    install_file('/usr/local/lib/rpi/install-dotfiles', mode='755')
    server.shell(
        name='Install the dotfiles and the plugins of Neovim',
        commands=[shell(t'/usr/local/lib/rpi/install-dotfiles {archive} {dotfiles.commit}')],
        _sudo_user=user.name,
        _env={'HOME': str(home)},
    )
