# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the configuration of chrony, which sets the clock of a Raspberry Pi from servers on the internet."""

from typing import Final


__all__ = ['TIME_SERVERS', 'render_chrony_configuration']

# They sign the time (NTS), so nobody on the way can change it. The most accurate come first, for the reader: chrony
# measures them all, and combines the best.
_SIGNED_SERVERS: Final[tuple[str, ...]] = (
    'ptbtime1.ptb.de',  # The national institute of Germany.
    'ntppool1.time.nl',  # The operator of the domain .nl.
    'nts.netnod.se',  # The operator of the exchange points in Sweden.
    'time.cloudflare.com',
)
# They do not sign it. Only the names of the pool that start with 2 have IPv6 addresses. time.google.com is not among
# them, because it spreads leap seconds over a day, and Google asks not to mix it with others.
_UNSIGNED_POOL: Final[str] = '2.pool.ntp.org'
_UNSIGNED_SERVER: Final[str] = 'time.nist.gov'

TIME_SERVERS: Final[tuple[str, ...]] = (*_SIGNED_SERVERS, _UNSIGNED_POOL, _UNSIGNED_SERVER)


def render_chrony_configuration() -> str:
    """Return `/etc/chrony/chrony.conf`."""
    signed: Final[str] = ''.join(f'server {name} iburst nts prefer trust\n' for name in _SIGNED_SERVERS)

    return f"""\
# Written by "rpi apply". Changes are lost.

# Servers that sign the time. As long as one of them can be reached, they decide.
{signed}
# Servers that do not, for the time when none of the others can be reached. They are
# asked slowly from the start (no iburst), so that they never answer first.
pool {_UNSIGNED_POOL} maxsources 2
server {_UNSIGNED_SERVER}

# The options "prefer" and "trust" above make the difference between the two. The
# default would never use the second group alone.
authselectmode ignore
# Two have to agree before the clock is set.
minsources 2

# A Raspberry Pi without a clock battery can start with a date at which the
# certificates for NTS are not valid. The first update may ignore the date.
nocerttimecheck 1

driftfile /var/lib/chrony/chrony.drift
ntsdumpdir /var/lib/chrony
# Correct a wrong clock at once after the start, and gradually later. If the second
# group was wrong at the start, the first one also corrects that only gradually.
makestep 1.0 3
rtcsync
# No commands over the network.
cmdport 0
"""
