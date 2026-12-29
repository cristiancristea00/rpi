# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
from typing import Final

import re
import subprocess

import pytest

from rpi.algorithms import supported_host_key_types
from rpi.quoting import shell
from rpi.remote import Connection, RemoteError
from rpi.secrets import change_password
from tests.system import Environment, require_no_change, run_rpi
from tests.vm.conftest import SERVICES, Installation


_LOG_LINE: Final[re.Pattern[str]] = re.compile(
    r'\[\d{4}\.\d\d\.\d\d \d\d:\d\d:\d\d\.\d{3} EES?T\] \[(INFO|WARNING|ERROR)\] \[[a-z-]+\] .+'
)

_LIBRARY: Final[str] = '/usr/local/lib/rpi'


def test_a_second_run_changes_nothing(configured: Installation) -> None:
    require_no_change(configured.rpi('apply'))


def test_a_dry_run_shows_what_would_change(configured: Installation) -> None:
    configured.root_shell('echo x > /etc/motd')

    assert 'Virtual machine: Would change: Base system: Write /etc/motd\n' in configured.rpi('apply', '--dry-run')
    assert configured.shell('cat /etc/motd') == 'x\n'


def test_a_run_repeats_what_an_earlier_one_did_not_finish(configured: Installation) -> None:
    # The files are right, but the runs that wrote them ended before the services read them.
    configured.root_shell("""
        echo old | tee /var/lib/rpi/applied/crond /var/lib/rpi/applied/check-and-load-the-rules
        rm /var/lib/rpi/applied/apply-the-parameters
        nft insert rule inet host input tcp dport 23 accept
        sysctl -w kernel.sysrq=1
        kill -9 "$(pidof chronyd)"
    """)
    crond = configured.shell('pidof crond')
    configured.rpi('apply')

    assert configured.shell('pidof crond') != crond
    assert configured.shell('pidof chronyd').strip()
    assert '23' not in configured.root_shell('nft list chain inet host input')
    assert configured.shell('cat /proc/sys/kernel/sysrq').strip() == '0'
    require_no_change(configured.rpi('apply'))


def test_only_tailscale_is_missing(configured: Installation) -> None:
    # The tests have no key for it.
    with pytest.raises(subprocess.CalledProcessError) as error:
        configured.rpi('check')

    # The value that a check has judged may follow its name.
    problems = re.findall(
        r'\[check\] Not true: (Tailscale is connected|Tailscale knows it as tag:vm|Its name in Tailscale is known|.+)',
        error.value.stdout,
    )

    assert problems == ['Tailscale is connected', 'Tailscale knows it as tag:vm', 'Its name in Tailscale is known']


def test_a_machine_that_waits_for_approval_is_no_error(configured: Installation) -> None:
    # The tests have no network to join, so this answers like Tailscale does before and after a key was used.
    stand_in = r"""#!/bin/sh
        case $1 in
            up) touch /run/joined; echo 'To approve your machine, visit (as admin):' >&2; exec sleep 60 ;;
            status)
                state=NeedsLogin
                [ ! -e /run/joined ] || state=NeedsMachineAuth
                printf '{\n  "BackendState": "%s"\n}\n' "$state"
                ;;
        esac
    """
    configured.root_shell(
        shell(t'mv /usr/bin/tailscale /root/tailscale; printf %s {stand_in} > /usr/bin/tailscale; ')
        + 'chmod 755 /usr/bin/tailscale'
    )
    environment = Environment({**configured.environment, 'RPI_SECRET_TAILSCALE_KEY_VM': 'tskey-auth-test'})
    page = 'https://console.tailscale.com/admin/machines'

    try:
        output = run_rpi(('apply',), environment)

        assert 'Changed    Tailscale network: Join Tailscale' in output
        assert f'[WARNING] [apply] Virtual machine (vm) has joined Tailscale and waits for your approval: {page}' in (
            output
        )
        assert '[ERROR]' not in output
        configured.root_shell('[ ! -e /run/rpi-tailscale-key ]')
        # The key works only once.
        require_no_change(run_rpi(('apply',), environment))
        checked = configured.rpi('check')

        assert f'[WARNING] [check] Tailscale waits for your approval: {page}' in checked
        assert 'Virtual machine (vm) is in the wanted state' in checked
        # What the description says already.
        assert 'The kernel is upgraded every night\n' in checked
    finally:
        configured.root_shell('mv /root/tailscale /usr/bin/tailscale; rm -f /run/joined')


def test_the_wrong_nights_for_kernels_are_noticed(configured: Installation) -> None:
    # As after another host was switched off, which leaves this one alone.
    configured.root_shell("sed -i 's/every/odd/' /etc/rpi/updates.conf")

    with pytest.raises(subprocess.CalledProcessError) as error:
        configured.rpi('check')

    assert 'Not true: The kernel is upgraded every night: odd ("uv run rpi apply" on the Mac' in error.value.stdout
    configured.rpi('apply')
    assert configured.shell('cat /etc/rpi/updates.conf') == 'kernel_nights=every\n'


def test_the_memory_is_measured(configured: Installation) -> None:
    assert re.search(r'^Available\s+\d+ of \d+ MB\n(.*\n)+.*dockerd$', configured.rpi('measure'), re.MULTILINE)


def test_a_plain_ssh_uses_the_recorded_keys(configured: Installation) -> None:
    configuration = Path(configured.environment['RPI_STATE_DIRECTORY']) / 'ssh_config'
    result = subprocess.run(
        ['ssh', '-v', '-F', str(configuration), 'vm', 'hostname'], capture_output=True, check=True, text=True
    )

    assert result.stdout == 'vm\n'
    assert f'host key algorithm: {supported_host_key_types()[0]}' in result.stderr


def test_every_service_runs(configured: Installation) -> None:
    # The service manager believes a program that ends at once, so the processes are checked too.
    for service in SERVICES:
        configured.root_shell(f'rc-service {service} status')

    for program in ('chronyd', 'crond', 'dockerd', 'rex', 'sshd', 'tailscaled'):
        assert configured.shell(f'pidof {program}').strip()


def test_tailscale_is_not_root(configured: Installation) -> None:
    assert configured.shell('stat -c %U "/proc/$(pidof tailscaled)"').strip() == 'tailscale'


def test_the_time_is_authenticated(configured: Installation) -> None:
    configured.root_shell('chronyc waitsync 30 0 0 1')

    assert re.search(r'^\S+\s+NTS\s+[1-9]', configured.root_shell('chronyc -N authdata'), re.MULTILINE)


def test_the_kernel_is_hardened(configured: Installation) -> None:
    values = configured.root_shell('sysctl -n kernel.io_uring_disabled kernel.kptr_restrict kernel.dmesg_restrict')

    assert values.split() == ['2', '2', '1']

    with pytest.raises(RemoteError):
        configured.shell('dmesg')


def test_half_of_the_memory_is_compressed_swap(configured: Installation) -> None:
    memory, swap = (
        int(value)
        for value in configured.shell(
            'awk \'$1 == "MemTotal:" || $1 == "SwapTotal:" { print $2 }\' /proc/meminfo'
        ).split()
    )

    assert swap == pytest.approx(memory / 2, rel=0.02)


def test_rex_clients_find_the_service(configured: Installation) -> None:
    status = configured.shell('rex server status')
    match = re.search(r'^pid: (\d+)$', status, re.MULTILINE)

    assert match is not None
    assert configured.shell(f'tr "\\0" " " < /proc/{match[1]}/cmdline').startswith('/usr/bin/rex server run')


def test_changed_settings_take_effect_at_once(configured: Installation) -> None:
    configured.root_shell("""
        sed -i 's/dport 22 accept/dport { 22, 23 } accept/' /etc/rpi/firewall.nft
        rc-service host-firewall reload
        sed -i 's/^size0=.*/size0=100/' /etc/conf.d/zram-init
        rc-service zram-init restart
    """)
    configured.rpi('apply')

    assert '23' not in configured.root_shell('nft list chain inet host input')
    assert int(configured.shell('awk \'$1 == "SwapTotal:" { print $2 }\' /proc/meminfo')) > 200_000


def test_the_clock_service_can_change(configured: Installation) -> None:
    configured.configure('board = "virtual"', 'board = "virtual"\nclock_battery = true')

    assert configured.shell('ls /etc/runlevels/boot | grep clock').split() == ['hwclock']
    # Stopping a clock service would stop these two with it.
    assert configured.shell('pidof crond syslogd').strip()


def test_the_firewall_does_not_touch_the_rules_of_others(configured: Installation) -> None:
    configured.root_shell('rc-service host-firewall restart')
    rules = configured.root_shell('nft list ruleset')

    assert 'table inet host' in rules
    assert 'chain DOCKER' in rules


def test_scripts_write_the_common_log_format(configured: Installation) -> None:
    configured.root_shell('nightly-update --now > /tmp/update.log 2>&1')
    lines = configured.shell('cat /tmp/update.log').splitlines()

    assert lines
    assert all(_LOG_LINE.fullmatch(line) for line in lines), lines
    assert configured.shell('cat /var/lib/rpi/last-update').endswith(': ok\n')


def test_the_password_can_be_changed(configured: Installation) -> None:
    connection: Final[Connection] = configured.connection
    new: Final[str] = 'new "$HOME" \'\\ pässword'
    change_password(connection, current=configured.password, new=new)

    try:
        assert connection.accepts_password(new)
        assert not connection.accepts_password(configured.password)
    finally:
        change_password(connection, current=new, new=configured.password)

    assert connection.accepts_password(configured.password)


def test_a_password_that_sudo_refuses_changes_nothing(
    configured: Installation, capfd: pytest.CaptureFixture[str]
) -> None:
    # sudo reads only the first thousand characters.
    with pytest.raises(RemoteError):
        change_password(configured.connection, current=configured.password, new='x' * 2000)

    assert 'so the old one is back' in capfd.readouterr().err
    assert configured.connection.accepts_password(configured.password)


def test_the_maintenance_writes_its_own_log(configured: Installation) -> None:
    configured.root_shell("""
        head -c 6000000 /dev/zero | tr '\\0' x > /var/log/large.log
        /etc/periodic/weekly/fstrim
        /etc/periodic/daily/trim-logs
    """)
    lines: Final[list[str]] = configured.root_shell('cat /var/log/rpi/maintenance.log').splitlines()

    assert all(_LOG_LINE.fullmatch(line) for line in lines), lines
    assert any('[fstrim] /: ' in line or 'cannot be told' in line for line in lines), lines
    assert any('[trim-logs] Emptying /var/log/large.log' in line for line in lines), lines
    assert configured.root_shell('stat -c %s /var/log/large.log /var/log/large.log.1').split() == ['0', '6000000']


def test_a_login_ends_up_in_fish_with_the_banner(configured: Installation) -> None:
    screen = configured.terminal('dotfiles_work; abbr --list | string match dcupd; compose; exit\n')

    # The banner, then the owner's configuration, then the shortcuts of this project.
    for text in ('Hardware', 'System', 'Network', 'Containers', 'from the dotfiles', 'dcupd', 'Usage: compose'):
        assert text in screen, screen

    # The terminal of a test has no size, for which fish assumes 80 columns. The image needs more.
    assert '█' not in screen, screen


def test_a_wide_terminal_shows_the_image(configured: Installation) -> None:
    assert '█' in configured.terminal('stty cols 100\nfish_greeting\nexit\n')


def test_fastfetch_shows_the_same_as_the_banner(configured: Installation) -> None:
    assert re.search(r'^Containers$', configured.shell('fastfetch --logo none'), re.MULTILINE)


def test_only_the_user_may_read_what_root_has_collected(configured: Installation) -> None:
    # The second one waits for the first one.
    configured.root_shell(f'rm -f /run/rpi-status; {_LIBRARY}/collect-status & {_LIBRARY}/collect-status; wait')

    assert configured.shell('stat -c "%a %U:%G" /run/rpi-status').strip() == '640 root:wheel'
    assert configured.shell('ls /run/rpi-status*').split() == ['/run/rpi-status', '/run/rpi-status.lock']


def test_a_new_job_does_not_wait_for_an_hour(configured: Installation) -> None:
    configured.root_shell("echo '* * * * * touch /run/crond-was-here' >> /etc/crontabs/root")

    try:
        configured.rpi('apply')
        configured.root_shell("timeout 90 sh -c 'until [ -e /run/crond-was-here ]; do sleep 1; done'")
    finally:
        configured.root_shell("sed -i '/crond-was-here/d' /etc/crontabs/root")

    configured.rpi('apply')


def test_the_banner_shows_what_root_has_collected(configured: Installation) -> None:
    configured.root_shell(f'chronyc waitsync 30 0 0 1; {_LIBRARY}/collect-status')

    assert re.fullmatch(r'\S+, off by \d+\.\d\d ms\n', configured.shell(f'{_LIBRARY}/banner clock'))
    assert configured.shell(f'{_LIBRARY}/banner resolver') == 'answers\n'
    assert re.search(r': ok.*, \d+ waiting, kernels every night$', configured.shell(f'{_LIBRARY}/banner updates'))
    assert re.search(r' processes, \d+ % busy$', configured.shell(f'{_LIBRARY}/banner load'))


@pytest.mark.parametrize(
    ('name', 'status', 'shown'),
    [
        ('power', 'throttled=', ''),
        ('power', 'throttled=0x0', 'fine'),
        (
            'power',
            'throttled=0x50000',
            'since the start: the voltage is too low, the processor is throttled',
        ),
        (
            'power',
            'throttled=0x50001',
            'the voltage is too low, since the start: the processor is throttled',
        ),
        ('power', 'throttled=unknown', 'the firmware does not answer'),
        ('clock', 'clock=ptbtime1.ptb.de|-0.000021|Normal', 'ptbtime1.ptb.de, off by 0.02 ms'),
        ('clock', 'clock=|0.000000000|Not synchronised', 'no server sets it'),
        ('clock', 'clock=unknown', 'chrony does not answer'),
        ('resolver', 'resolver=unknown', 'does not answer'),
        ('containers', 'container=', 'none'),
        ('containers', 'container=unknown', 'Docker does not answer'),
        (
            'containers',
            'container=a|running|Up 2 hours\ncontainer=b|exited|Exited (0) 1 hour ago\n'
            'container=c|running|Up 2 hours (healthy)\ncontainer=d|running|Up 1 second (health: starting)\n'
            'container=e|running|Up 2 hours (unhealthy)\ncontainer=f|exited|Exited (1) 1 hour ago',
            'e (unhealthy), f (exited), d (starting), a, b (ended), c (healthy)',
        ),
        # What could control the terminal is removed.
        ('containers', 'container=\x1b[31mred\x07|running|Up 2 hours', '[31mred'),
    ],
)
def test_the_banner_explains_problems(configured: Installation, name: str, status: str, shown: str) -> None:
    assert _show(configured, name, status=status).strip() == shown


def test_the_banner_says_how_old_the_values_are(configured: Installation) -> None:
    assert _show(configured, 'resolver', status='resolver=answers', minutes=20) == 'answers, 20 minutes ago\n'
    assert configured.shell(f'RPI_STATUS_FILE=/nonexistent {_LIBRARY}/banner resolver') == 'not known yet\n'


def test_the_banner_names_a_crashed_service(configured: Installation) -> None:
    configured.root_shell(f'{_LIBRARY}/collect-status')
    assert configured.shell(f'{_LIBRARY}/banner services') == 'all run\n'

    try:
        configured.root_shell(f'kill -9 "$(pidof chronyd)"; {_LIBRARY}/collect-status')
        assert 'chronyd crashed' in configured.shell(f'{_LIBRARY}/banner services')
    finally:
        configured.root_shell('rc-service chronyd restart')


def test_commands_over_ssh_do_not_run_in_fish(configured: Installation) -> None:
    # fish would turn the two backslashes into one.
    assert configured.shell(r"printf '%s\n' 'a\\b'") == 'a\\\\b\n'
    assert configured.shell('echo "$0"').strip() == 'sh'


def test_commits_are_not_signed(configured: Installation) -> None:
    assert configured.shell('git config commit.gpgSign').strip() == 'false'


def _show(installation: Installation, name: str, *, status: str, minutes: int = 0) -> str:
    """Return what the banner shows for `name` if root collected `status` some minutes ago."""
    return installation.shell(
        shell(t"""
        collected=$(($(cut -d . -f 1 /proc/uptime) - {minutes * 60}))
        printf 'collected=%s\\n%s\\n' "$collected" {status} > /tmp/status
        RPI_STATUS_FILE=/tmp/status NO_COLOR=1 {_LIBRARY}/banner {name}
    """)
    )
