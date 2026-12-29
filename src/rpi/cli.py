# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
"""The command line: `uv run rpi <command>`."""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

import argparse
import logging
import sys

from rpi.errors import RpiError
from rpi.log import configure_logging
from rpi.paths import HOSTS_FILE, IMAGE_DIRECTORY

# A command needs only some of these, and loading all of them would nearly double the time until it starts.
lazy from rpi.apply import apply
lazy from rpi.image import fetch_image
lazy from rpi.inspection import check, measure
lazy from rpi.installer import Target, install
lazy from rpi.keychain import (
    WIFI_PASSPHRASE,
    has_secret,
    read_secret,
    user_password,
)
lazy from rpi.medium import prepare_medium
lazy from rpi.release import ImageKind, find_latest_release
lazy from rpi.secrets import enter_secrets
lazy from rpi.settings import Board, HostSettings, Settings, load_settings


__all__ = ['main']

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)
# What a shell returns for a program that Ctrl-C ended.
_INTERRUPTED: Final[int] = 130


def main(arguments: Sequence[str] | None = None) -> int:
    """Run the command given by `arguments`, or by the process's own, and return its exit code."""
    configure_logging()
    options: Final[argparse.Namespace] = _build_parser().parse_args(arguments)

    try:
        options.run(options)
    except (RpiError, OSError) as error:
        _LOGGER.error('%s', error)

        return 1
    except EOFError, KeyboardInterrupt:
        # The terminal still shows the question or the ^C.
        sys.stderr.write('\n')
        _LOGGER.error('Stopped')

        return _INTERRUPTED

    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser: Final[argparse.ArgumentParser] = argparse.ArgumentParser(
        prog='rpi', description='Install and configure Alpine Linux on Raspberry Pi 4 and 5.'
    )
    # argparse has no public name for the type.
    commands: Final[argparse._SubParsersAction[argparse.ArgumentParser]] = parser.add_subparsers(
        title='commands', required=True, metavar='<command>'
    )

    secrets: Final[argparse.ArgumentParser] = commands.add_parser(
        'secrets', help='store the passwords and keys in the macOS Keychain, or replace them'
    )
    secrets.add_argument(
        'hosts', nargs='*', help='names from `hosts.toml`, to ask only for theirs; by default, all that are switched on'
    )
    secrets.set_defaults(run=_run_secrets)

    image: Final[argparse.ArgumentParser] = commands.add_parser(
        'image', help='download and verify the latest Alpine image'
    )
    image.set_defaults(run=_run_image)

    prepare: Final[argparse.ArgumentParser] = commands.add_parser(
        'prepare', help='make a flashed image reachable over SSH'
    )
    prepare.add_argument('host', help='the name of the Raspberry Pi in `hosts.toml`')
    prepare.add_argument('volume', type=Path, help='the mounted boot partition, such as `/Volumes/PIBOOT`')
    prepare.add_argument('--wifi', action='store_true', help='let the installer use Wi-Fi as well as the cable')
    prepare.set_defaults(run=_run_prepare)

    install_command: Final[argparse.ArgumentParser] = commands.add_parser(
        'install', help='install Alpine onto the drive of a Raspberry Pi that was started from a prepared image'
    )
    install_command.add_argument('host', help='the name of the Raspberry Pi in `hosts.toml`')
    install_command.add_argument(
        '--erase', metavar='DRIVE', help='erase this drive without asking, which must be the one in `hosts.toml`'
    )
    install_command.set_defaults(run=_run_install)

    apply_command: Final[argparse.ArgumentParser] = commands.add_parser(
        'apply', help='configure the installed Raspberry Pis; safe to repeat'
    )
    apply_command.add_argument('hosts', nargs='*', help='names from `hosts.toml`; by default, all that are switched on')
    apply_command.add_argument('--dry-run', action='store_true', help='only show which files would change')
    apply_command.set_defaults(run=_run_apply)

    for name, run, text in (
        ('check', _run_check, 'check running Raspberry Pis without changing them'),
        ('measure', _run_measure, 'show how much memory they use, and for what'),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument('hosts', nargs='*', help='names from `hosts.toml`; by default, all that are switched on')
        command.set_defaults(run=run)

    return parser


def _run_secrets(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    hosts: Final[tuple[HostSettings, ...]] = _select_hosts(settings, options.hosts)
    uses_wifi: Final[bool] = any(host.wifi for host in hosts)
    # The hosts share the passphrase, so one that is named needs it only if there is none yet.
    enter_secrets(settings, hosts, with_wifi=uses_wifi and not (options.hosts and has_secret(WIFI_PASSPHRASE)))


def _run_image(_options: argparse.Namespace) -> None:
    fetch_image(find_latest_release(ImageKind.RaspberryPi), IMAGE_DIRECTORY)


def _run_prepare(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    host: Final[HostSettings] = settings.host(options.host)

    # The configuration would turn it off again, and with it the only connection.
    if options.wifi and not host.wifi:
        message = f'The option --wifi needs wifi = true for {host.name} in hosts.toml'
        raise RpiError(message)

    passphrase: Final[str | None] = read_secret(WIFI_PASSPHRASE) if options.wifi else None
    latest_version: Final[str] = find_latest_release(ImageKind.RaspberryPi).version
    prepare_medium(settings, host, options.volume, latest_version=latest_version, passphrase=passphrase)
    _LOGGER.info('Eject the drive, connect it to %s with a network cable, and turn it on', host.label)


def _run_install(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    host: Final[HostSettings] = settings.host(options.host)

    def confirm(target: Target) -> None:
        _LOGGER.info('%s reports the model %s', target.label, target.board_model or 'none')
        _LOGGER.warning(
            'Everything on %s will be erased: %s, serial number %s, %.0f GB%s',
            target.disk,
            target.disk_model or 'unknown model',
            target.disk_serial or 'unknown',
            target.disk_bytes / 10**9,
            ', the drive it was started from' if target.is_medium else '',
        )

        if target.judgement.explanation:
            _LOGGER.warning('%s may not start from it: %s', target.label, target.judgement.explanation)

        answer: Final[str] = options.erase or input(f'Type {target.disk} to erase it: ')

        if answer != target.disk:
            message: Final[str] = f'The answer {answer!r} is not {target.disk}; nothing was changed'
            raise RpiError(message)

    def before_restart(target: Target) -> None:
        # The bootloader prefers an SD card, and a USB drive to NVMe, so the Raspberry Pi would start the installer
        # again. The virtual machine prefers its installed drive.
        if target.is_medium or host.board is Board.Virtual:
            return

        input(
            f'Remove the drive that {target.label} was started from ({target.medium}), and erase it later, because '
            'it may hold the wireless passphrase. Then press Enter: '
        )

    install(
        settings,
        host,
        user_password=read_secret(user_password(host)),
        confirm=confirm,
        before_restart=before_restart,
    )


def _run_apply(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    apply(settings, _select_hosts(settings, options.hosts), dry_run=options.dry_run)


def _run_check(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)
    _run_for_each(
        _select_hosts(settings, options.hosts),
        lambda host: check(settings, host, sudo_password=read_secret(user_password(host))),
    )


def _run_measure(options: argparse.Namespace) -> None:
    settings: Final[Settings] = load_settings(HOSTS_FILE)

    def show(host: HostSettings) -> None:
        report: Final[str] = measure(settings, host, sudo_password=read_secret(user_password(host)))
        # The report is what the user asked for, not a log line.
        sys.stdout.write(f'{host.label}\n{report}\n')

    _run_for_each(_select_hosts(settings, options.hosts), show)


def _run_for_each(hosts: Sequence[HostSettings], action: Callable[[HostSettings], None]) -> None:
    failed: Final[list[str]] = []

    # One Raspberry Pi that is turned off must not hide the state of the others.
    for host in hosts:
        try:
            action(host)
        except RpiError as error:
            _LOGGER.error('%s', error)
            failed.append(host.label)

    if failed:
        message: Final[str] = f'Not everything worked for {", ".join(failed)}'
        raise RpiError(message)


def _select_hosts(settings: Settings, names: Sequence[str]) -> tuple[HostSettings, ...]:
    if names:
        return tuple(settings.host(name) for name in names)

    for host in settings.hosts:
        if not host.enabled:
            _LOGGER.info('Leaving out %s, because hosts.toml has enabled = false for it', host.label)

    return settings.enabled_hosts
