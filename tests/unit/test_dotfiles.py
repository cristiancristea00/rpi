# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path

import io
import subprocess
import tarfile

import pytest

from rpi.dotfiles import DotfilesError, pack_dotfiles
from rpi.settings import DotfilesSettings


@pytest.fixture(name='dotfiles')
def fixture_dotfiles(tmp_path: Path) -> DotfilesSettings:
    files = {
        'bat/.config/bat/config.darwin': 'macOS',
        'bat/.config/bat/config.linux': 'Linux',
        'bat/README.md': 'not deployed',
        'fish/.config/fish/functions/ll.fish': 'function ll; end',
        'git/.config/git/config': '[user]',
        'git/.config/git/config.work': 'work',
        'nvim/.config/nvim/init.lua': '',
        'zed/.config/zed/settings.json': '{}',
    }

    for name, content in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def git(*arguments: str) -> str:
        identity = ('-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'commit.gpgSign=false')

        return subprocess.run(
            ['git', *identity, *arguments], cwd=tmp_path, capture_output=True, check=True, text=True
        ).stdout.strip()

    git('init', '--quiet')
    git('add', '.')
    git('commit', '--quiet', '--message', 'Test')

    return DotfilesSettings(path=tmp_path, commit=git('rev-parse', 'HEAD'))


def test_only_what_a_server_needs_is_packed(dotfiles: DotfilesSettings) -> None:
    # Not committed, so it must not be deployed.
    (dotfiles.path / 'fish/.config/fish/functions/ll.fish').write_text('changed')

    with tarfile.open(fileobj=io.BytesIO(pack_dotfiles(dotfiles))) as archive:
        assert sorted(archive.getnames()) == [
            '.config/bat/config',
            '.config/bat/config.linux',
            '.config/fish/functions/ll.fish',
            '.config/git/config',
            '.config/nvim/init.lua',
        ]
        assert archive.getmember('.config/bat/config').linkname == 'config.linux'
        content = archive.extractfile('.config/fish/functions/ll.fish')
        assert content is not None
        assert content.read() == b'function ll; end'


def test_an_unknown_commit_is_reported(dotfiles: DotfilesSettings) -> None:
    with pytest.raises(DotfilesError, match='has no 0000'):
        pack_dotfiles(DotfilesSettings(path=dotfiles.path, commit='0' * 40))
