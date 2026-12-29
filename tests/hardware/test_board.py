# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Checks what a virtual machine does not have. The tests run in this order, because the last one restarts the board."""

from collections.abc import Mapping
from itertools import count, pairwise
from typing import Final, NamedTuple, final

import copy
import socket
import subprocess
import time

import pytest

from rpi.bootloader import Bootloader, Judgement, Verdict, judge_drive
from rpi.quoting import shell
from rpi.remote import Connection, load_script, log_variables
from rpi.settings import Board, ConnectorFan, Fan, FanStep, HostSettings
from tests.hardware.conftest import RaspberryPi
from tests.system import SERVICES, require_no_change


_LOAD_SECONDS: Final[int] = 600
_SAMPLE_SECONDS: Final[int] = 5
# Wi-Fi and Tailscale connect after the last service was started.
_CONNECT_SECONDS: Final[float] = 180.0

# A fan goes back a step when it is this much colder.
_HYSTERESIS: Final[int] = 5
# The kernel and the test do not read the temperature at the same moment.
_TOLERANCE: Final[int] = 1

_FIRST_FREE_PORT: Final[int] = 49_152


@final
class _Sample(NamedTuple):
    # In degrees Celsius.
    temperature: float
    # What the kernel asks of the fan, from 0 to 255, and how fast it turns. None without such a fan.
    speed: int | None
    revolutions: int | None


@final
class _Load(NamedTuple):
    samples: tuple[_Sample, ...]
    # What the firmware has slowed down since the start, as bits.
    throttled: int


@pytest.fixture(scope='module', name='load')
def fixture_load(raspberry_pi: RaspberryPi) -> _Load:
    print(f'Keeping every core busy for {_LOAD_SECONDS // 60} minutes')
    # The time limit ends the load also if the connection is lost. Nothing else would.
    *lines, throttled = raspberry_pi.root_shell(
        shell(t"""
        set -eu
        fan=/nonexistent

        for device in /sys/class/hwmon/hwmon*; do
            [ "$(cat "$device/name")" != pwmfan ] || fan=$device
        done

        for core in $(seq "$(nproc)"); do
            timeout {_LOAD_SECONDS} sha256sum /dev/zero > /dev/null 2>&1 &
        done

        for sample in $(seq {_LOAD_SECONDS // _SAMPLE_SECONDS}); do
            sleep {_SAMPLE_SECONDS}
            echo "$(cat /sys/class/thermal/thermal_zone0/temp)" \\
                "$(cat "$fan/pwm1" 2> /dev/null || echo -)" \\
                "$(cat "$fan/fan1_input" 2> /dev/null || echo -)"
        done

        vcgencmd get_throttled
    """)
    ).splitlines()
    samples: Final[tuple[_Sample, ...]] = tuple(_parse_sample(line) for line in lines)
    print(f'The highest temperature was {max(sample.temperature for sample in samples):.1f} °C')

    return _Load(samples=samples, throttled=int(throttled.removeprefix('throttled='), base=16))


def test_the_bootloader_describes_itself(raspberry_pi: RaspberryPi) -> None:
    host: Final[HostSettings] = raspberry_pi.host
    variables: Final[str] = ''.join(
        shell(t'{name}={value}\n') for name, value in {**log_variables('describe'), 'disk': host.disk}.items()
    )
    description: Final[str] = raspberry_pi.root_shell(
        variables + load_script('bootloader.sh', 'drive.sh', 'describe.sh')
    )
    print(description)
    facts: Final[frozendict[str, str]] = frozendict(
        (name, value) for name, _, value in (line.partition('=') for line in description.splitlines())
    )
    bootloader: Final[Bootloader] = Bootloader.from_facts(facts)

    assert facts['model'].startswith('Raspberry Pi')
    assert bootloader.configuration

    if host.board is Board.Rpi5:
        # An old one of a Raspberry Pi 4 does not tell when it was built, and only a Raspberry Pi 5 asks its supply.
        assert bootloader.built is not None
        assert bootloader.supply_milliamperes is not None

    if host.boots_from_nvme:
        # An adapter for USB may have no serial number.
        assert facts['disk_serial']

    # It runs from this drive, so the installer must not say that it cannot.
    judgement: Final[Judgement] = judge_drive(
        host.disk,
        board=host.board,
        bootloader=bootloader,
        sector_bytes=int(facts['disk_sector_bytes']),
        started_from_it=False,
    )

    assert judgement.verdict is not Verdict.Impossible, judgement.explanation


def test_it_runs_from_its_drive(raspberry_pi: RaspberryPi) -> None:
    _require_own_drive(raspberry_pi)


def test_it_is_in_the_wanted_state(raspberry_pi: RaspberryPi) -> None:
    raspberry_pi.check()


def test_a_second_run_changes_nothing(raspberry_pi: RaspberryPi) -> None:
    require_no_change(raspberry_pi.apply())


def test_the_banner_knows_the_hardware(raspberry_pi: RaspberryPi) -> None:
    raspberry_pi.root_shell('/usr/local/lib/rpi/collect-status')
    names: Final[tuple[str, ...]] = ('power', 'bootloader', *(('fan',) if raspberry_pi.host.fan is not None else ()))

    for name in names:
        value = raspberry_pi.shell(shell(t'NO_COLOR=1 /usr/local/lib/rpi/banner {name}'))
        print(f'{name}: {value}', end='')

        # An old bootloader of a Raspberry Pi 4 does not tell when it was built.
        assert value or (name == 'bootloader' and raspberry_pi.host.board is Board.Rpi4)
        assert 'not' not in value


def test_the_memory_of_containers_is_limited(raspberry_pi: RaspberryPi) -> None:
    limit: Final[str] = raspberry_pi.root_shell('docker run --rm --memory 64m busybox cat /sys/fs/cgroup/memory.max')

    assert int(limit) == 64 * 1024 * 1024


def test_an_unlisted_port_is_closed(raspberry_pi: RaspberryPi) -> None:
    port: Final[int] = next(port for port in count(_FIRST_FREE_PORT) if port not in raspberry_pi.host.container_ports)
    container: Final[str] = raspberry_pi.root_shell(
        shell(t'docker run --detach --rm --publish {port}:80 busybox ')
        + "sh -c 'echo reached > /tmp/index.html; exec httpd -f -h /tmp'"
    ).strip()

    try:
        # Without this, a container that did not start would look like a closed port.
        page: Final[str] = raspberry_pi.root_shell(
            shell(t"""
            address=$(docker inspect --format '{{{{.NetworkSettings.Networks.bridge.IPAddress}}}}' {container})
            timeout 30 sh -c "until wget -q -O - http://$address/; do sleep 1; done"
        """)
        )

        assert page == 'reached\n'

        with pytest.raises(OSError):
            socket.create_connection((raspberry_pi.host.address, port), timeout=5)
    finally:
        raspberry_pi.root_shell(shell(t'docker kill {container}'))


def test_ssh_answers_on_the_address_of_the_wifi(raspberry_pi: RaspberryPi) -> None:
    if not raspberry_pi.host.wifi:
        pytest.skip('hosts.toml turns Wi-Fi off')

    # This does not prove that the packets go over Wi-Fi: while the cable is connected, Linux may answer over that.
    address: Final[str] = raspberry_pi.shell(
        # It can take some time after a start until WPA3 works and the router answers.
        shell(t'end=$(($(date +%s) + {int(_CONNECT_SECONDS)}))\n')
        + r"""
        address() { ip -4 -o address show dev wlan0 | awk '{ split($4, parts, "/"); print parts[1]; exit }'; }

        while [ -z "$(address)" ] && [ "$(date +%s)" -lt "$end" ]; do sleep 1; done

        address
        """
    ).strip()
    connection: Final[Connection] = copy.replace(raspberry_pi.connection, address=address)

    assert address
    assert raspberry_pi.host.wifi_address in {None, address}
    assert connection.find_problem() is None


def test_it_is_not_slowed_down_under_load(load: _Load) -> None:
    assert load.throttled == 0, f'the command health explains {load.throttled:#x}'


def test_the_fan_follows_the_temperature(raspberry_pi: RaspberryPi, load: _Load) -> None:
    fan: Final[Fan | None] = raspberry_pi.host.fan

    if not isinstance(fan, ConnectorFan) or not fan.curve:
        pytest.skip('hosts.toml has no curve for a fan on the fan connector')

    for before, sample in pairwise(load.samples):
        # The kernel may not have reacted yet to what has changed since the sample before.
        coldest = min(before.temperature, sample.temperature) - _TOLERANCE
        hottest = max(before.temperature, sample.temperature) + _TOLERANCE + _HYSTERESIS

        assert sample.speed is not None
        assert _speed_at(coldest, curve=fan.curve) <= sample.speed <= _speed_at(hottest, curve=fan.curve), (
            before,
            sample,
        )

        if before.speed and sample.speed:
            assert sample.revolutions, (before, sample)


def test_everything_comes_back_after_a_restart(raspberry_pi: RaspberryPi) -> None:
    raspberry_pi.restart()
    raspberry_pi.root_shell('chronyc waitsync 60 0 0 1')

    assert int(raspberry_pi.shell('date +%s')) == pytest.approx(time.time(), abs=5)

    for service in SERVICES:
        raspberry_pi.root_shell(shell(t'rc-service {service} status'))

    _require_own_drive(raspberry_pi)
    _wait_for_wanted_state(raspberry_pi)
    require_no_change(raspberry_pi.apply())


def _require_own_drive(raspberry_pi: RaspberryPi) -> None:
    mounts: Final[str] = raspberry_pi.shell('awk \'$2 == "/" || $2 == "/boot" { print $2, $1 }\' /proc/mounts')
    devices: Final[Mapping[str, str]] = dict(line.split() for line in mounts.splitlines())

    assert devices.keys() == {'/', '/boot'}
    assert all(device.startswith(raspberry_pi.host.disk) for device in devices.values()), devices


def _wait_for_wanted_state(raspberry_pi: RaspberryPi) -> None:
    deadline: Final[float] = time.monotonic() + _CONNECT_SECONDS

    while True:
        try:
            raspberry_pi.check()
        except subprocess.CalledProcessError:
            if time.monotonic() > deadline:
                raise

            time.sleep(_SAMPLE_SECONDS)
        else:
            return


def _parse_sample(line: str) -> _Sample:
    temperature, speed, revolutions = line.split()

    return _Sample(
        temperature=int(temperature) / 1000,
        speed=None if speed == '-' else int(speed),
        revolutions=None if revolutions == '-' else int(revolutions),
    )


def _speed_at(temperature: float, *, curve: tuple[FanStep, ...]) -> int:
    percentages: Final[tuple[int, ...]] = tuple(step.speed for step in curve if step.temperature <= temperature)

    return round(percentages[-1] * 255 / 100) if percentages else 0
