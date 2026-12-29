#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Checks what only shows on the running system. Runs as root, sent by the Mac,
# which sets the variables below. Changes nothing.

set -u

: "${board:?}" "${has_boot_order:?}" "${has_fan:?}" "${kernel_options:?}"
: "${tailscale_tag:?}" "${uses_wifi:?}"
# Empty if hosts.toml does not name one.
: "${tailscale_address?}" "${wifi_address?}"

failures=0

# Usage: check DESCRIPTION COMMAND...
check() {
    local description=$1

    shift

    if "$@" > /dev/null 2>&1; then
        log INFO "$description"
    else
        log ERROR "Not true: $description"
        failures=$((failures + 1))
    fi
}

has_kernel_options() {
    local option

    for option in $kernel_options; do
        grep -qwF -- "$option" /proc/cmdline || return 1
    done
}

docker_has_no_warnings() {
    docker info 2>&1 | grep -q '^ Server Version' &&
        ! docker info 2>&1 | grep -q WARNING
}

time_is_authenticated() {
    chronyc -N authdata | awk '$2 == "NTS" && $3 > 0 { found = 1 }
        END { exit !found }'
}

tailscale_is_connected() {
    tailscale status --peers=false --json |
        grep -q '"BackendState": "Running"'
}

tailscale_has_tag() {
    tailscale status --peers=false --json | grep -qF "\"$tailscale_tag\""
}

tailscale_has_address() {
    tailscale ip -4 | grep -qxF "$tailscale_address"
}

# It says "ok" and is not from more than two days ago.
last_update_worked() {
    local file=/var/lib/rpi/last-update

    grep -q ': ok' "$file" && [ -z "$(find "$file" -mmin +2880)" ]
}

containers_come_back() {
    ! docker ps --quiet |
        xargs -r docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' |
        grep -qx 'no'
}

services_run() {
    ! rc-status --all --format ini | grep -qE '= *crashed'
}

# The service answers through a socket that wpa_cli creates. It does not run as
# root, so it could not write to the socket without the umask.
wifi_status() (
    umask 0
    wpa_cli -i wlan0 status
)

wifi_is_connected() {
    wifi_status | grep -q '^wpa_state=COMPLETED'
}

# Usage: wifi_has_address START. A connection alone does not give it an address,
# and without one it is of no use.
wifi_has_address() {
    ip -4 -o address show dev wlan0 | grep -qF " inet $1"
}

check 'Every service runs' services_run
check 'The kernel has its modules' test -d "/lib/modules/$(uname -r)"
check 'The kernel has the wanted options' has_kernel_options
check 'The firewall is active' nft list table inet host
check 'Docker has no warnings' docker_has_no_warnings
check 'The time comes from an authenticated server' time_is_authenticated
check 'The last update worked' last_update_worked
check 'Tailscale is connected' tailscale_is_connected
check "Tailscale knows it as $tailscale_tag" tailscale_has_tag

if [ -n "$tailscale_address" ]; then
    check "Tailscale has given it $tailscale_address" tailscale_has_address
fi

containers_come_back ||
    log WARNING 'A container without a restart policy stays off after an update of Docker'

if [ "$board" != virtual ]; then
    case $board in
        rpi4) drives='SD and USB' ;;
        *) drives='SD, USB, and NVMe' ;;
    esac

    check "The bootloader tries $drives in this order" \
        test "$has_boot_order" = yes
    check 'Containers can be limited in memory' \
        grep -qw memory /sys/fs/cgroup/cgroup.controllers
    check 'AppArmor is active' grep -q apparmor /sys/kernel/security/lsm
    check 'Yama is active' grep -q yama /sys/kernel/security/lsm
    check 'The power supply and the temperature are fine' \
        test "$(vcgencmd get_throttled)" = throttled=0x0
fi

if [ "$has_fan" = yes ]; then
    check 'The temperature controls the fan' \
        grep -qxE 'pwm-fan|gpio-fan' /sys/class/thermal/cooling_device*/type
fi

if [ "$uses_wifi" = yes ]; then
    check 'Wi-Fi is connected' wifi_is_connected

    if [ -n "$wifi_address" ]; then
        # With the slash, 10.0.0.2 is not taken for the start of 10.0.0.20.
        check "Wi-Fi has the address $wifi_address" \
            wifi_has_address "$wifi_address/"
    else
        check 'Wi-Fi has an IPv4 address' wifi_has_address ''
    fi

    log INFO "Wi-Fi uses $(wifi_status | sed -n 's/^key_mgmt=//p')"
fi

[ "$failures" -eq 0 ]
