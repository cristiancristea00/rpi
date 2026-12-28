# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The base class of every error this package reports to the user."""

__all__ = ['RpiError']


class RpiError(Exception):
    """A problem the user can act on; the command line prints its message without a traceback."""
