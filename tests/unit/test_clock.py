# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from typing import Final

import re

from rpi.clock import TIME_SERVERS, render_chrony_configuration


def test_servers_that_do_not_sign_the_time_are_only_a_fallback() -> None:
    lines: Final[list[tuple[str, str]]] = re.findall(
        r'^(?:server|pool) (\S+)(.*)$', render_chrony_configuration(), re.MULTILINE
    )
    signed: Final[list[str]] = [name for name, options in lines if options == ' iburst nts prefer trust']
    unsigned: Final[list[str]] = [name for name, options in lines if not re.search(r'nts|prefer|trust|iburst', options)]

    assert (*signed, *unsigned) == TIME_SERVERS
    assert len(signed) >= 3
    # Two of these have to agree as well.
    assert len(unsigned) >= 1
