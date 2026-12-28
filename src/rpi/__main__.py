# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lets the package run as `python -m rpi`."""

import sys

from rpi.cli import main


sys.exit(main())
