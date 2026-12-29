# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
import contextlib
import socket
import urllib.request

import pytest

from rpi.resolver import CONTAINER_RESOLVER
from tests.vm.conftest import CLOSED_PORT, OPEN_PORT, SSH_PORT, Installation


def _fetch(port: int) -> str:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=10) as response:
        return response.read().decode()


def test_docker_has_no_warnings(configured: Installation) -> None:
    assert 'WARNING' not in configured.root_shell('docker info 2>&1')


def test_only_listed_container_ports_can_be_reached(configured: Installation) -> None:
    for port in (OPEN_PORT, CLOSED_PORT):
        configured.root_shell(
            f'docker run --detach --publish {port}:80 busybox '
            "sh -c 'echo reached > /tmp/index.html; httpd -f -h /tmp' && sleep 1"
        )

    assert _fetch(configured.ports[OPEN_PORT]) == 'reached\n'

    with pytest.raises(OSError):
        _fetch(configured.ports[CLOSED_PORT])


def test_the_banner_names_the_containers(configured: Installation) -> None:
    names = configured.root_shell("/usr/local/lib/rpi/collect-status; docker ps --format '{{.Names}}'").split()

    assert configured.shell('/usr/local/lib/rpi/banner containers') == f'{", ".join(sorted(names))}\n'
    assert configured.shell('/usr/local/lib/rpi/banner ports') == f'{OPEN_PORT}\n'


def test_nobody_from_the_internet_gets_in(configured: Installation) -> None:
    configured.root_shell('ip link set eth1 up; udhcpc -q -n -i eth1')

    # QEMU accepts every connection itself, so an answer has to come.
    with pytest.raises(OSError):
        _fetch(configured.public_ports[OPEN_PORT])

    # As if it were the Wi-Fi, from which the home network may connect to SSH.
    configured.root_shell(
        'ip link set eth1 down; ip link set eth1 name wlan0; ip link set wlan0 up; udhcpc -q -n -i wlan0'
    )

    with (
        socket.create_connection(('127.0.0.1', configured.public_ports[SSH_PORT]), timeout=5) as connection,
        contextlib.suppress(TimeoutError, ConnectionResetError),
    ):
        assert connection.recv(8) == b''


def test_a_new_port_does_not_restart_the_containers(configured: Installation) -> None:
    started = "docker ps --quiet | xargs docker inspect --format '{{.Id}} {{.State.StartedAt}}'"
    before = configured.root_shell(started)
    configured.configure(f'container_ports = [{OPEN_PORT}]', f'container_ports = [{OPEN_PORT}, {CLOSED_PORT}]')

    assert _fetch(configured.ports[CLOSED_PORT]) == 'reached\n'
    assert configured.root_shell(started) == before


def test_containers_cannot_reach_the_ssh_server(configured: Installation) -> None:
    gateway = "$(ip -4 addr show docker0 | sed -n 's|.* inet \\([^/]*\\)/.*|\\1|p')"

    assert 'SSH-2.0' in configured.root_shell(f'nc -w 10 {gateway} 22 < /dev/null')

    # The answer to a ping proves that the container ran and could reach the address.
    output = configured.root_shell(
        f'docker run --rm --env gateway={gateway} busybox '
        'sh -c \'ping -c 1 "$gateway"; nc -w 10 "$gateway" 22 < /dev/null || true\''
    )
    assert '1 packets received' in output
    assert 'SSH-2.0' not in output


def test_containers_reach_only_names_on_the_resolver(configured: Installation) -> None:
    # The SSH server listens at every address of the machine, so it would answer here too.
    assert 'SSH-2.0' in configured.root_shell(f'nc -w 10 {CONTAINER_RESOLVER} 22 < /dev/null')

    gateway = "$(ip -6 -o addr show docker0 scope global | sed -n 's|.* inet6 \\([^/]*\\)/.*|\\1|p' | head -n 1)"
    output = configured.root_shell(
        f'docker run --rm --env gateway={gateway} busybox '
        f'sh -c \'nslookup alpinelinux.org; ping -6 -c 1 "$gateway"; '
        f'for address in {CONTAINER_RESOLVER} "$gateway"; do nc -w 5 "$address" 22 < /dev/null; done; true\''
    )
    assert 'Name:' in output
    assert '1 packets received' in output
    assert 'SSH-2.0' not in output


def test_containers_are_limited(configured: Installation) -> None:
    run = 'docker run --rm --memory 64m busybox'

    assert configured.root_shell(f'{run} cat /sys/fs/cgroup/memory.max').strip() == str(64 * 1024 * 1024)
    assert configured.root_shell(f'{run} grep NoNewPrivs /proc/self/status').split() == ['NoNewPrivs:', '1']
