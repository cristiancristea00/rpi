# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import json
import re

from rpi.deploy.common import FILES


def test_the_script_knows_every_value_of_the_configuration() -> None:
    text: Final[str] = (FILES / 'etc/fastfetch/config.jsonc').read_text(encoding='utf-8')
    configuration: Final[dict[str, list[object]]] = json.loads(re.sub(r'^\s*//.*$', '', text, flags=re.MULTILINE))
    commands: Final[list[str]] = [
        module['text']
        for module in configuration['modules']
        if isinstance(module, dict) and module['type'] == 'command'
    ]
    script: Final[str] = (FILES / 'usr/local/lib/rpi/banner').read_text(encoding='utf-8')
    names: Final[list[str]] = re.findall(r'^    ([a-z]+)\) [a-z_]+ ;;$', script, re.MULTILINE)

    assert commands == [f'/usr/local/lib/rpi/banner {name}' for name in names]
