# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""What Tailscale says about a machine that is in the network, and where the owner manages it."""

from typing import Final, final

import enum


__all__ = ['MACHINES_PAGE', 'JoinedState']

MACHINES_PAGE: Final[str] = 'https://console.tailscale.com/admin/machines'


@final
class JoinedState(enum.StrEnum):
    """The values of `BackendState` for a machine that has used its key. Joining again would need a new one."""

    Running = 'Running'
    # It cannot reach anything, and nothing reaches it, until the owner approves it.
    NeedsApproval = 'NeedsMachineAuth'
