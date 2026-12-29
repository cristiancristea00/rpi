# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs pyinfra with the log of this project. `apply.py` starts it as a process of its own."""

import logging

# First, because it replaces parts of the standard library that the other modules load.
from pyinfra_cli.main import main

from rpi.deploy.progress import ForwardingFilter, write_summary
from rpi.log import configure_logging


if __name__ == '__main__':
    configure_logging()
    # pyinfra adds its own output to this logger later, and a filter of the logger comes before every output.
    logging.getLogger('pyinfra').addFilter(ForwardingFilter())

    try:
        main()
    finally:
        # Also after an error, because pyinfra ends without any result if the last host fails.
        write_summary()
