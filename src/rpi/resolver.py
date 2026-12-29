# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Writes the configuration of CoreDNS, which looks up every name for a Raspberry Pi and its containers."""

from typing import Final, NamedTuple, final

from rpi.clock import TIME_SERVERS


__all__ = [
    'CONTAINER_RESOLVER',
    'HOST_RESOLVER',
    'REPLACEMENTS',
    'SYSTEM_CONFIGURATION',
    'USES_RESOLVER',
    'render_corefile',
    'render_replacement',
]

# Where CoreDNS answers the programs of the Raspberry Pi.
HOST_RESOLVER: Final[str] = '127.0.0.1'
# Where it answers containers, for which 127.0.0.1 is the container itself. No other machine can use such an address,
# and it exists before Docker creates its networks. /etc/docker/daemon.json names it too.
CONTAINER_RESOLVER: Final[str] = '169.254.53.53'

# Which resolver the programs of the Raspberry Pi ask, and its content if that is CoreDNS.
SYSTEM_CONFIGURATION: Final[str] = '/etc/resolv.conf'
USES_RESOLVER: Final[str] = f'nameserver {HOST_RESOLVER}\n'
# Those that they ask while CoreDNS does not work.
REPLACEMENTS: Final[tuple[str, ...]] = ('1.1.1.2', '2606:4700:4700::1112', '9.9.9.9')

# The resolver inside Tailscale. It knows the machines there, and nothing else as long as it may not take over.
_TAILSCALE_RESOLVER: Final[str] = '100.100.100.100'


@final
class _Provider(NamedTuple):
    # The name in its certificate, which proves that nobody else answers.
    server_name: str
    addresses: tuple[str, ...]


# In the order in which they are asked: the next one only if no address of those before it answers. IPv6 comes first,
# but not twice in a row: a question has time for two attempts, and the second must succeed if only IPv6 is broken.
_PROVIDERS: Final[tuple[_Provider, ...]] = (
    # These two do not find names that are known for malware.
    _Provider(
        server_name='security.cloudflare-dns.com',
        addresses=('2606:4700:4700::1112', '1.1.1.2', '2606:4700:4700::1002', '1.0.0.2'),
    ),
    _Provider(
        server_name='dns.quad9.net',
        addresses=('2620:fe::fe', '9.9.9.9', '2620:fe::9', '149.112.112.112'),
    ),
    # This one finds every name, so it must stay the last.
    _Provider(
        server_name='dns.google',
        addresses=('2001:4860:4860::8888', '8.8.8.8', '2001:4860:4860::8844', '8.8.4.4'),
    ),
)
# For the names of the time servers only. The last three are asked in the clear. The list is short, and has only one
# address before them that can be slow to fail, so that a question reaches them in time.
_SERVERS_FOR_TIME: Final[tuple[str, ...]] = (
    'tls://2606:4700:4700::1112%security.cloudflare-dns.com',
    'tls://1.1.1.2%security.cloudflare-dns.com',
    'tls://9.9.9.9%dns.quad9.net',
    '1.1.1.2',
    '9.9.9.9',
    '2606:4700:4700::1112',
)


def render_corefile() -> str:
    """Return `/etc/coredns/Corefile`."""
    servers: Final[str] = ' '.join(
        f'tls://{address}%{provider.server_name}' for provider in _PROVIDERS for address in provider.addresses
    )

    return f"""\
# Written by "rpi apply". Changes are lost.

# How to choose a server. One that does not answer is left out until it does.
(order) {{
    policy sequential
    read_timeout 1s
    # Leave a server out after two failed checks, which take about five seconds.
    max_fails 1
    # Without this, CoreDNS would choose at random when none answers.
    failfast_all_unhealthy_upstreams
}}

# The machines in Tailscale. Containers do not get to know them.
ts.net {{
    bind {HOST_RESOLVER}
    errors
    cache 30
    forward . {_TAILSCALE_RESOLVER}
}}

. {{
    bind {HOST_RESOLVER} {CONTAINER_RESOLVER}
    errors
    cache {{
        # An old answer is better than none, but only if no server has a new one.
        serve_stale 1h verify
    }}
    # Encrypted, and in this order.
    forward . {servers} {{
        import order
    }}
}}

# The time servers have to be found also with a wrong date, with which no certificate
# seems valid. So if no encrypted server can be used, the last ones here are asked in
# the clear. Who changes their answers still cannot sign the time.
{' '.join(TIME_SERVERS)} {{
    bind {HOST_RESOLVER}
    errors
    cache
    forward . {' '.join(_SERVERS_FOR_TIME)} {{
        import order
    }}
}}
"""


def render_replacement() -> str:
    """Return the content of `SYSTEM_CONFIGURATION` for the time in which CoreDNS does not work.

    The questions are not encrypted then, but these servers block malware too.
    """
    return ''.join(f'nameserver {address}\n' for address in REPLACEMENTS)
