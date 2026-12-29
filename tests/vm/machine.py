# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs an Alpine virtual machine in QEMU, started from the same kind of medium as a Raspberry Pi."""

from collections.abc import Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, final

import contextlib
import json
import os
import platform
import shutil
import socket
import subprocess


__all__ = ['NVME', 'VIRTUAL_DISK', 'Network', 'VirtualMachine', 'free_port']

# The drive that the system is installed on, by its name in the machine.
NVME: Final[str] = '/dev/nvme0n1'
VIRTUAL_DISK: Final[str] = '/dev/vda'

_QEMU: Final[str] = 'qemu-system-aarch64'
_STOP_TIMEOUT_SECONDS: Final[float] = 10.0
_FIRMWARE_CODE: Final[tuple[Path, ...]] = (
    Path('/usr/share/AAVMF/AAVMF_CODE.no-secboot.fd'),
    Path('/usr/share/AAVMF/AAVMF_CODE.fd'),
)
_FIRMWARE_BYTES: Final[int] = 64 * 1024 * 1024


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class Network:
    """A network card of the machine, and the network that QEMU imitates behind it."""

    name: Final[str]
    # The first part of its addresses. Connections come from the second address in it.
    prefix: Final[str]
    # Ports of the machine, each with the port of this computer through which it can be reached.
    ports: Final[frozendict[int, int]]


@final
@dataclass(frozen=True, slots=True, kw_only=True)
class _Accelerator:
    name: Final[str]
    processor: Final[str]


@final
class VirtualMachine:
    """An arm64 machine with an empty drive, the Alpine image, and a prepared boot partition.

    The firmware prefers the empty drive, so the machine starts from the image first and from the drive once a system is
    installed on it, as a Raspberry Pi does after its SD card is removed.
    """

    def __init__(
        self, directory: Path, *, image: Path, medium: Path, networks: Sequence[Network], disk: str = VIRTUAL_DISK
    ) -> None:
        """Create the machine's files in `directory`, without starting it.

        Args:
            directory: Where to keep the drive and the log of the console.
            image: The Alpine image to start from while the drive is empty.
            medium: A directory that the machine sees as the prepared boot partition.
            networks: The network cards, which the machine calls eth0, eth1, and so on.
            disk: The kind of the empty drive, as the name it gets in the machine.
        """
        self._control_port: Final[int] = free_port()
        self._process: subprocess.Popen[bytes] | None = None
        self.console: Final[Path] = directory / 'console.log'
        self._command: Final[Sequence[str]] = (
            *_build_command(directory, image=image, medium=medium, networks=networks, disk=disk),
            *('-serial', f'file:{self.console}'),
            *('-qmp', f'tcp:127.0.0.1:{self._control_port},server=on,wait=off'),
        )

        subprocess.run(['qemu-img', 'create', '-q', '-f', 'qcow2', str(directory / 'system.qcow2'), '16G'], check=True)

        with (directory / 'variables.fd').open('wb') as variables:
            variables.truncate(_FIRMWARE_BYTES)

    @contextlib.contextmanager
    def running(self) -> Generator[None]:
        """Run the machine for the duration of the context."""
        with subprocess.Popen(self._command, stdin=subprocess.DEVNULL) as process:
            self._process = process

            try:
                yield
            finally:
                process.terminate()

                try:
                    process.wait(_STOP_TIMEOUT_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()

    def connect_cable(self, network: str, *, connected: bool) -> None:
        """Plug in or unplug the cable of the network card called `network`."""
        self._control('set_link', {'name': network, 'up': connected})

    def press_power_button(self) -> None:
        """Press the power button for a moment. What happens then is up to the system."""
        self._control('system_powerdown', {})

    def wait_until_off(self, *, timeout: float) -> None:
        """Wait until the system has shut down, after which the machine cannot be used any more.

        Raises:
            subprocess.TimeoutExpired: It still runs after `timeout` seconds.
        """
        assert self._process is not None, 'the machine was not started'
        self._process.wait(timeout)

    def _control(self, command: str, arguments: Mapping[str, object]) -> None:
        with (
            socket.create_connection(('127.0.0.1', self._control_port), timeout=10) as connection,
            connection.makefile('rw') as control,
        ):
            # QEMU greets first, and it accepts commands only after this one.
            control.readline()

            for request in ({'execute': 'qmp_capabilities'}, {'execute': command, 'arguments': dict(arguments)}):
                control.write(json.dumps(request) + '\n')
                control.flush()

                # It also reports events of the machine, at any time.
                while 'return' not in (answer := json.loads(control.readline())):
                    assert 'event' in answer, answer


def free_port() -> int:
    """Return a TCP port on which nothing listens."""
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))

        return int(listener.getsockname()[1])


def _build_command(
    directory: Path, *, image: Path, medium: Path, networks: Sequence[Network], disk: str
) -> Sequence[str]:
    accelerator: Final[_Accelerator] = _find_accelerator()
    drives: Final[tuple[str, ...]] = (
        f'id=system,if=none,format=qcow2,file={directory / "system.qcow2"}',
        f'id=image,if=none,format=raw,readonly=on,file={image}',
        # QEMU presents a directory as a drive with a FAT partition.
        f'id=medium,if=none,format=raw,readonly=on,file=fat:{medium}',
    )
    devices: Final[tuple[str, ...]] = (
        f'{"nvme,serial=RPI-TEST" if disk == NVME else "virtio-blk-pci"},drive=system,bootindex=0',
        'virtio-blk-pci,drive=image,bootindex=1',
        'virtio-blk-pci,drive=medium',
        *(f'virtio-net-pci,netdev=network-{network.name},id={network.name}' for network in networks),
        'virtio-rng-pci',
    )

    return (
        *(_QEMU, '-machine', 'virt', '-smp', '4', '-m', '2048'),
        *('-accel', accelerator.name, '-cpu', accelerator.processor),
        *('-drive', f'if=pflash,format=raw,readonly=on,file={_find_firmware()}'),
        *('-drive', f'if=pflash,format=raw,file={directory / "variables.fd"}'),
        *(*('-drive', drive) for drive in drives),
        *(*('-netdev', _render_network(network)) for network in networks),
        *(*('-device', device) for device in devices),
        *('-display', 'none', '-monitor', 'none'),
    )


def _render_network(network: Network) -> str:
    forwards: Final[str] = ''.join(
        f',hostfwd=tcp:127.0.0.1:{local}-:{remote}' for remote, local in network.ports.items()
    )

    return f'user,id=network-{network.name},net={network.prefix}.0/24{forwards}'


def _find_accelerator() -> _Accelerator:
    if platform.system() == 'Darwin':
        return _Accelerator(name='hvf', processor='host')

    if os.access('/dev/kvm', os.R_OK | os.W_OK):
        return _Accelerator(name='kvm', processor='host')

    # Emulation, which works everywhere and is many times slower. The processor is the one of a Raspberry Pi 4, because
    # signed pointers, which newer ones have, are especially slow to emulate.
    return _Accelerator(name='tcg,thread=multi', processor='cortex-a72')


def _find_firmware() -> Path:
    qemu: Final[str | None] = shutil.which(_QEMU)
    bundled: Final[tuple[Path, ...]] = (
        () if qemu is None else (Path(qemu).resolve().parents[1] / 'share/qemu/edk2-aarch64-code.fd',)
    )

    for candidate in (*bundled, *_FIRMWARE_CODE):
        if candidate.exists():
            return candidate

    message: Final[str] = 'no UEFI firmware for arm64 was found; install QEMU with its firmware'
    raise FileNotFoundError(message)
