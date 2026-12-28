# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where the project keeps its files on the Mac."""

from pathlib import Path
from typing import Final

import os


__all__ = ['HOSTS_FILE', 'IMAGE_DIRECTORY', 'SSH_CONFIGURATION_FILE', 'host_state_directory']

# The package runs from its checkout, where uv installs it as editable.
_PROJECT_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[2]

# The variables let the tests use files of their own.
HOSTS_FILE: Final[Path] = Path(os.environ.get('RPI_HOSTS_FILE', _PROJECT_DIRECTORY / 'hosts.toml'))
_STATE_DIRECTORY: Final[Path] = Path(os.environ.get('RPI_STATE_DIRECTORY', _PROJECT_DIRECTORY / 'state'))
IMAGE_DIRECTORY: Final[Path] = _STATE_DIRECTORY / 'images'
SSH_CONFIGURATION_FILE: Final[Path] = _STATE_DIRECTORY / 'ssh_config'


def host_state_directory(host_name: str) -> Path:
    """Return the directory for the files of one host, such as its pinned host keys, creating it if needed."""
    directory: Final[Path] = _STATE_DIRECTORY / host_name
    directory.mkdir(parents=True, exist_ok=True)

    return directory
