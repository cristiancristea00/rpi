# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Final

import copy
import subprocess
import sys

import pytest

from rpi.boot import render_firmware_settings
from rpi.bootloader import set_wanted_settings
from rpi.quoting import shell
from rpi.remote import RemoteError
from rpi.settings import (
    Board,
    ConnectorFan,
    Fan,
    FanStep,
    HostSettings,
    KernelNights,
    PoeFan,
    PwmFan,
    SwitchedFan,
)
from tests.vm.conftest import Installation
from tests.vm.machine import NVME


# Its partitions have other names than those of an SD card or a USB drive.
DISK: Final[str] = NVME

_DEVICE_TREES: Final[str] = '/root/device-trees/boot'
_TRIPS: Final[str] = '/thermal-zones/cpu-thermal/trips'
_SWITCHED: Final[Fan] = SwitchedFan(pin=14, temperature=60)
_SWITCHED_VALUES: Final[frozendict[str, str]] = frozendict(
    {'/gpio-fan@0 brcm,pins': '14', f'{_TRIPS}/trip-point@0 temperature': '60000'}
)


@pytest.fixture(scope='module', name='device_trees')
def fixture_device_trees(installation: Installation) -> Installation:
    # Without installing the kernel, which would replace the one of the virtual machine.
    installation.root_shell("""
        set -eu -o pipefail
        apk add --quiet dtc raspberrypi-utils-dtmerge
        mkdir /root/device-trees
        apk fetch --quiet --stdout linux-rpi | tar -xz -C /root/device-trees boot
    """)

    return installation


def test_the_system_runs_from_the_drive(installation: Installation) -> None:
    assert installation.shell('awk \'$2 == "/" { print $3 }\' /proc/mounts').strip() == 'ext4'


def test_sudo_asks_for_the_password(installation: Installation) -> None:
    assert installation.root_shell('id -u').strip() == '0'

    with pytest.raises(RemoteError):
        installation.shell('sudo -n true')


def test_root_cannot_log_in(installation: Installation) -> None:
    root = copy.replace(installation.connection, user='root')

    assert 'Permission denied' in (root.find_problem() or '')
    assert installation.root_shell('grep ^root: /etc/shadow').startswith('root:!')


def test_other_host_keys_are_not_trusted(installation: Installation) -> None:
    recorded = installation.connection.known_hosts
    # Those of the installer, which answered at the same address until the restart, and none.
    other = copy.replace(installation.connection, known_hosts=recorded.with_name('installer_known_hosts'))
    missing = copy.replace(installation.connection, known_hosts=recorded.with_name('missing'))

    assert other.find_problem() == 'What answers at 127.0.0.1 does not have the recorded host keys of vm'
    assert missing.find_problem() == f'The file {missing.known_hosts} has no host keys of vm'


def test_only_keys_are_accepted(installation: Installation) -> None:
    settings = installation.root_shell('sshd -T').lower().splitlines()

    assert 'passwordauthentication no' in settings
    assert 'kbdinteractiveauthentication no' in settings
    assert 'permitrootlogin no' in settings
    assert 'authenticationmethods publickey' in settings


def test_nothing_of_the_installer_is_left(installation: Installation) -> None:
    listing = installation.root_shell('ls -A /root /root/.ssh /etc/apk/protected_paths.d 2>/dev/null || true')

    assert 'authorized_keys' not in listing
    assert 'lbu.list' not in listing


@pytest.mark.parametrize(
    ('board', 'chip', 'revision'), [(Board.Rpi4, 'bcm2711', '00c03114'), (Board.Rpi5, 'bcm2712', '00d04170')]
)
def test_the_tools_of_alpine_accept_the_settings(
    installation: Installation, board: Board, chip: str, revision: str
) -> None:
    # Everything is real but the chip and the board, whose files the tools find in another place.
    configuration = set_wanted_settings('[all]\nBOOT_UART=1\nBOOT_ORDER=0xf1\nPCIE_PROBE=1\n', board)
    files = resources.files('rpi') / 'deploy/files/usr/local/lib/rpi'
    # Alpine names the packages with a shorter name of the board.
    package = f'raspberrypi-eeprom-{board.removeprefix("r")}'
    output = installation.root_shell(
        shell(
            t'configuration={configuration} chip={chip} revision={revision} package={package} '
            t'log={(files / "log.sh").read_text()} writer={(files / "write-bootloader").read_text()}\n'
        )
        + r"""
        set -eu
        apk add --quiet --virtual .test "$package"
        directory=$(mktemp -d)
        cd "$directory"
        mkdir -p bin boot /usr/local/lib/rpi
        printf '%s' "$log" > /usr/local/lib/rpi/log.sh
        printf '%s' "$writer" | sed "s|^timestamp=.*|timestamp=$directory/timestamp|" > write
        touch boot/config.txt boot/start4.elf
        echo "brcm,$chip" > compatible
        echo "$revision" | xxd -r -p > revision

        for tool in rpi-eeprom-update rpi-eeprom-config; do
            sed "s|/sys/firmware/devicetree/base/system/linux,revision|$directory/revision|
                s|/sys/firmware/devicetree/base/compatible|$directory/compatible|" "/usr/bin/$tool" > "bin/$tool"
        done

        printf '#!/bin/sh\necho BOOT_ORDER=0xf1\n' > bin/vcgencmd
        chmod +x bin/*
        export BOOTFS="$directory/boot" DT_BOOTLOADER_TS="$directory/timestamp" PATH="$directory/bin:$PATH"

        # From 1970, and from 2038.
        for age in 00000001 7fffffff; do
            echo "$age" | xxd -r -p > timestamp
            printf '%s' "$configuration" | sh write note marker > log 2>&1 || cat log
            cat note
            ls marker 2> /dev/null || true
            rm -f marker
        done

        rpi-eeprom-config boot/pieeprom.upd
        apk del --quiet .test
        rm -r "$directory" /usr/local/lib/rpi/log.sh
        """
    )

    assert output.rstrip('\n') == f'written\nmarker\nnewer\n{configuration}'.rstrip('\n')


def test_a_bootloader_without_a_date_is_not_written(installation: Installation) -> None:
    files: Final[Traversable] = resources.files('rpi') / 'deploy/files/usr/local/lib/rpi'
    output: Final[str] = installation.root_shell(
        shell(t'log={(files / "log.sh").read_text()} writer={(files / "write-bootloader").read_text()}\n')
        + r"""
        set -eu
        directory=$(mktemp -d)
        cd "$directory"
        mkdir -p bin /usr/local/lib/rpi
        printf '%s' "$log" > /usr/local/lib/rpi/log.sh
        echo 'an image without a date' > image
        printf '#!/bin/sh\necho %s/image\n' "$directory" > bin/rpi-eeprom-update
        printf '#!/bin/sh\ntouch %s/written\n' "$directory" > bin/rpi-eeprom-config
        chmod +x bin/*

        if echo BOOT_ORDER=0xf41 | PATH="$directory/bin:$PATH" sh -c "$writer" write note marker > /dev/null 2>&1; then
            echo succeeded
        fi

        ls
        rm -r "$directory" /usr/local/lib/rpi/log.sh
        """
    )

    assert output.split() == ['bin', 'image']


def test_the_bootloader_is_written_once(installation: Installation, tmp_path: Path) -> None:
    # What `rpi apply` does on a Raspberry Pi 5, whose identity and old settings the programs find in /root.
    installation.root_shell(r"""
        set -eu
        apk add --quiet --virtual .test raspberrypi-eeprom-pi5
        cd /root
        echo brcm,bcm2712 > compatible
        echo 00d04170 | xxd -r -p > revision
        printf '[all]\nBOOT_ORDER=0xf461\nPCIE_PROBE=1\n' > settings

        for tool in rpi-eeprom-update rpi-eeprom-config; do
            sed 's|/sys/firmware/devicetree/base/system/linux,revision|/root/revision|
                s|/sys/firmware/devicetree/base/compatible|/root/compatible|' "/usr/bin/$tool" > "/usr/local/bin/$tool"
        done

        # It answers a question for the version with a time as well.
        printf '%s\n' '#!/bin/sh' 'case $1 in' 'bootloader_config) cat /root/settings ;;' \
            '*) echo timestamp 1694498816 ;;' esac > /usr/local/bin/vcgencmd
        chmod +x /usr/local/bin/*
        touch /boot/config.txt
        apk del --quiet .test
    """)
    deploy = tmp_path / 'deploy.py'
    deploy.write_text("""\
import copy

from pyinfra import config, host

from rpi.deploy.common import install_file
from rpi.deploy.tasks.bootloader import configure_bootloader
from rpi.settings import Board

config.SUDO = True
install_file('/usr/local/lib/rpi/log.sh')
configure_bootloader(copy.replace(host.data.host_settings, board=Board.Rpi5))
""")

    def apply() -> str:
        inventory = resources.files('rpi') / 'deploy/inventory.py'
        result = subprocess.run(
            [sys.executable, '-m', 'pyinfra', '--yes', str(inventory), str(deploy)],
            check=False,
            cwd=tmp_path,
            env=installation.environment,
            stderr=subprocess.STDOUT,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert result.returncode == 0, result.stdout

        return result.stdout

    assert 'Write the bootloader' in apply()
    assert installation.root_shell('cat /run/rpi-bootloader; ls /run/rpi-restart-required').split() == [
        'written',
        '/run/rpi-restart-required',
    ]
    written = installation.root_shell('strings /boot/pieeprom.upd | grep -A 3 ^BOOT_ORDER=0xf641')
    assert written.splitlines()[:4] == ['BOOT_ORDER=0xf641', 'POWER_OFF_ON_HALT=1', '[all]', 'PCIE_PROBE=1']
    # The tools do not stay.
    assert not installation.root_shell('command -v python3 || true')

    # Until the restart, the old settings are still the ones in use.
    assert '✓' not in apply()

    installation.root_shell("""
        rm /run/rpi-bootloader /run/rpi-restart-required
        mv /boot/recovery.bin /boot/RECOVERY.000
        sed -i 's/0xf461/0xf641/; $ a POWER_OFF_ON_HALT=1' /root/settings
    """)

    assert 'Remove what the change of the bootloader has left' in apply()
    assert not installation.root_shell('ls /boot | grep -iE "^(recovery|pieeprom)" || true')
    assert '✓' not in apply()

    # A bootloader that does not tell its settings is left alone, and that is no error.
    installation.root_shell('echo "error=1 error_msg=\\"Command not registered\\"" > /root/settings')

    assert 'Note that the bootloader stays as it is' in apply()
    assert installation.root_shell('cat /run/rpi-bootloader').strip() == 'unreadable'
    assert '✓' not in apply()


@pytest.mark.parametrize(
    ('board', 'fan', 'expected'),
    [
        (
            Board.Rpi5,
            ConnectorFan(curve=(FanStep(temperature=50, speed=30), FanStep(temperature=70, speed=100))),
            {
                '/cooling_fan status': 'okay',
                '/cooling_fan cooling-levels': '0 76 255 255 255',
                f'{_TRIPS}/cpu-tepid temperature': '50000',
                f'{_TRIPS}/cpu-vhot temperature': '70000',
            },
        ),
        (Board.Rpi4, _SWITCHED, _SWITCHED_VALUES),
        (Board.Rpi5, _SWITCHED, _SWITCHED_VALUES),
        (
            Board.Rpi4,
            PwmFan(pin=13, curve=(FanStep(temperature=45, speed=40),)),
            {
                '/soc/gpio@7e200000/pwm_pins brcm,pins': '13',
                '/pwm-fan cooling-levels': '0 102 102 102 102',
                f'{_TRIPS}/cpu-tepid temperature': '45000',
                f'{_TRIPS}/cpu-vhot temperature': '45000',
            },
        ),
        (
            Board.Rpi4,
            PoeFan(temperatures=(41, 46, 51, 56)),
            {f'{_TRIPS}/trip0 temperature': '41000', f'{_TRIPS}/trip3 temperature': '56000'},
        ),
    ],
)
def test_the_device_tree_of_alpine_knows_the_fans(
    device_trees: Installation, board: Board, fan: Fan, expected: dict[str, str]
) -> None:
    host = HostSettings(
        name='test',
        enabled=True,
        address='test',
        port=22,
        board=board,
        disk='/dev/sda',
        container_ports=(),
        kernel_nights=KernelNights.Even,
        clock_battery=board is Board.Rpi5,
        wifi=False,
        fan=fan,
        wifi_address=None,
        tailscale_address=None,
        router_name=None,
        wifi_router_name=None,
    )
    # The firmware starts with the overlay that a HAT has in its memory.
    overlays = [['overlays/rpi-poe-plus.dtbo' if isinstance(fan, PoeFan) else '-']]

    for line in render_firmware_settings(host).splitlines():
        name, _, value = line.partition('=')

        if name == 'dtparam':
            overlays[-1].append(value)
        elif name == 'dtoverlay':
            overlay, *parameters = value.split(',')
            overlays.append([f'overlays/{overlay}.dtbo', *parameters])

    tree = 'bcm2711-rpi-4-b.dtb' if board is Board.Rpi4 else 'bcm2712-rpi-5-b.dtb'
    merges = ''.join(shell(t'dtmerge tree.dtb new.dtb {words}; mv new.dtb tree.dtb\n') for words in overlays)
    values = ''.join(shell(t'fdtget tree.dtb {query.split()}\n') for query in expected)
    output = device_trees.root_shell(shell(t'set -e; cd {_DEVICE_TREES}; cp {tree} tree.dtb\n') + merges + values)

    assert output.splitlines() == list(expected.values())
