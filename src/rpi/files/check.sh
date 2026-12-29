#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Checks what only shows on the running system. Runs as root, sent by the Mac,
# which sets the variables below. Changes nothing.

set -u

: "${board:?}" "${boot_order:?}" "${cuts_power:?}" "${has_boot_order:?}"
: "${has_fan:?}" "${has_power_button:?}" "${kernel_nights:?}"
: "${kernel_options:?}" "${tailscale_page:?}" "${tailscale_tag:?}" "${uses_wifi:?}"
# Empty if hosts.toml does not name one.
: "${tailscale_address?}" "${wifi_address?}"

failures=0

# Usage: check DESCRIPTION COMMAND... Writes whether the command succeeded, and
# what it printed, which is the value that it has judged, unless the description
# names the same one.
check() {
    local description=$1 value status=0

    shift
    value=$("$@" 2>&1) || status=$?
    value=$(printf '%s' "$value" | tr -s ' \n' ' ' | cut -c 1-300)
    value=${value# }

    if [ "$status" -eq 0 ]; then
        case $description in *"$value"*) value= ;; esac
        log INFO "$description${value:+: $value}"
    else
        log ERROR "Not true: $description${value:+: $value}"
        failures=$((failures + 1))
    fi
}

services_run() {
    local services crashed

    services=$(rc-status --all --format ini)
    crashed=$(echo "$services" | sed -n 's/^\(.*[^ ]\) *= *crashed.*/\1/p')

    if [ -n "$crashed" ]; then
        echo "crashed: $crashed"
        return 1
    fi

    echo "$(echo "$services" | grep -c '= *started') are started"
}

kernel_has_modules() {
    uname -r
    [ -d "/lib/modules/$(uname -r)" ]
}

has_kernel_options() {
    local option

    for option in $kernel_options; do
        if ! grep -qwF -- "$option" /proc/cmdline; then
            echo "$option is missing"
            return 1
        fi
    done

    echo "$kernel_options"
}

firewall_is_active() {
    local rules

    rules=$(nft list table inet host) || return 1
    echo "$(echo "$rules" | grep -cE '\b(accept|drop|return)$') rules"
}

docker_has_no_warnings() {
    local information

    if ! information=$(docker info 2>&1); then
        # The reason comes last.
        echo "$information" | tail -n 3
        return 1
    fi

    echo "$information" | sed -n 's/^ Server Version: /version /p'
    ! echo "$information" | grep WARNING
}

# Servers that do not sign the time count only while no other one answers. Anyone
# on the way could replace what they say.
time_is_authenticated() {
    local server

    # After a start, it takes a moment to choose one.
    chronyc waitsync 12 0 0 5 > /dev/null
    chronyc -N tracking | sed -n 's/^Reference ID.*(\(.*\))/\1/p
        s/^System time *: \([0-9.]*\) seconds.*/off by \1 s/p'
    server=$(chronyc -c -N sources | awk -F , '$2 == "*" { print $3 }')
    chronyc -c -N authdata | awk -F , -v server="$server" \
        '$1 == server && $2 == "NTS" { found = 1 } END { exit !found }'
}

tailscale_state() {
    tailscale status --peers=false --json |
        sed -n 's/^ *"BackendState": "\(.*\)",*/\1/p'
}

tailscale_is_connected() {
    local state

    state=$(tailscale_state)
    tailscale version | sed -n '1s/^/version /p'

    if [ "$state" != Running ]; then
        echo "$state"
        return 1
    fi
}

tailscale_has_tag() {
    local status

    status=$(tailscale status --peers=false --json)
    echo "$status" | grep -o '"tag:[^"]*"' | tr -d '"'
    echo "$status" | grep -qF "\"$tailscale_tag\""
}

tailscale_has_address() {
    tailscale ip -4
    tailscale ip -4 | grep -qxF "$tailscale_address"
}

# Every program asks the resolver of this machine. Cloudflare does not find this
# name, which is made for testing its filter. Quad9 does, so this check also fails
# while Cloudflare cannot be reached.
malware_is_blocked() {
    local answer

    sed -n 's/^nameserver //p' /etc/resolv.conf
    answer=$(nslookup -type=a malware.testcategory.com 127.0.0.1 |
        sed -n '/^Name/,$ s/^Address: //p')
    echo "answers ${answer:-nothing}"
    [ "$answer" = 0.0.0.0 ] &&
        [ "$(cat /etc/resolv.conf)" = 'nameserver 127.0.0.1' ]
}

tailscale_name_is_known() {
    local name

    name=$(tailscale status --peers=false --json |
        sed -n 's/^ *"DNSName": "\(.*\)\.",*/\1/p' | head -n 1)
    echo "${name:-no name}"
    getent hosts "$name" > /dev/null
}

# It says "ok" and is not from more than two days ago.
last_update_worked() {
    local file=/var/lib/rpi/last-update

    cat "$file"
    grep -q ': ok' "$file" && [ -z "$(find "$file" -mmin +2880)" ]
}

# The nights depend on which other Raspberry Pis are switched on in hosts.toml,
# so they can be wrong although nothing changed for this one.
has_kernel_nights() {
    local configured

    configured=$(sed -n 's/^kernel_nights=//p' /etc/rpi/updates.conf)
    echo "${configured:-none}"

    if [ "$configured" != "$kernel_nights" ]; then
        echo '("uv run rpi apply" on the Mac puts it right)'
        return 1
    fi
}

containers_come_back() {
    ! docker ps --quiet |
        xargs -r docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' |
        grep -qx 'no'
}

boot_order_is_wanted() {
    echo "$boot_order"
    [ "$has_boot_order" = yes ]
}

memory_can_be_limited() {
    cat /sys/fs/cgroup/cgroup.controllers
    grep -qw memory /sys/fs/cgroup/cgroup.controllers
}

# Usage: security_module_is_active NAME
security_module_is_active() {
    if ! grep -qw "$1" /sys/kernel/security/lsm; then
        cat /sys/kernel/security/lsm
        return 1
    fi
}

# The firmware sets a bit for everything that it had to slow down for.
hardware_is_fine() {
    vcgencmd measure_temp
    vcgencmd get_throttled
    [ "$(vcgencmd get_throttled)" = throttled=0x0 ]
}

fan_is_controlled() {
    cat /sys/class/hwmon/hwmon*/fan1_input 2> /dev/null | sed 's/$/ rpm/'
    grep -hxE 'pwm-fan|gpio-fan' /sys/class/thermal/cooling_device*/type
}

# acpid opens the devices only when it starts, so its state alone does not tell
# whether it would notice a press.
button_is_watched() {
    local pid

    for pid in $(pidof acpid); do
        find "/proc/$pid/fd" -type l -exec readlink {} \;
    done | grep '^/dev/input/event'
}

# The service answers through a socket that wpa_cli creates. It does not run as
# root, so it could not write to the socket without the umask.
wifi_status() (
    umask 0
    wpa_cli -i wlan0 status
)

wifi_is_connected() {
    local status

    status=$(wifi_status)
    echo "$status" | grep -E '^(key_mgmt|freq)='

    if ! echo "$status" | grep -q '^wpa_state=COMPLETED'; then
        echo "$status" | grep '^wpa_state='
        return 1
    fi
}

# Usage: wifi_has_address [ADDRESS]. A connection alone does not give it an
# address, and without one it is of no use.
wifi_has_address() {
    local addresses

    addresses=$(ip -4 -o address show dev wlan0 |
        awk '{ sub("/.*", "", $4); print $4 }')
    echo "${addresses:-none}"

    if [ $# -eq 0 ]; then
        [ -n "$addresses" ]
    else
        echo "$addresses" | grep -qxF "$1"
    fi
}

check 'Every service runs' services_run
check 'The kernel has its modules' kernel_has_modules
check 'The kernel has the wanted options' has_kernel_options
check 'The firewall is active' firewall_is_active
check 'Docker has no warnings' docker_has_no_warnings
check 'The time comes from an authenticated server' time_is_authenticated
check 'Names are looked up without malware' malware_is_blocked
check 'The last update worked' last_update_worked

case $kernel_nights in
    every) nights='every night' ;;
    *) nights="on nights with an $kernel_nights date" ;;
esac

check "The kernel is upgraded $nights" has_kernel_nights

# If Tailscale does not run, the check below says so.
if [ "$(tailscale_state 2> /dev/null)" = NeedsMachineAuth ]; then
    log WARNING "Tailscale waits for your approval: $tailscale_page"
else
    check 'Tailscale is connected' tailscale_is_connected
    check "Tailscale knows it as $tailscale_tag" tailscale_has_tag

    if [ -n "$tailscale_address" ]; then
        check "Tailscale has given it $tailscale_address" tailscale_has_address
    fi

    check 'Its name in Tailscale is known' tailscale_name_is_known
fi

containers_come_back ||
    log WARNING 'A container without a restart policy stays off after an update of Docker'

if [ "$board" != virtual ]; then
    case $board in
        rpi4) drives='SD and USB' ;;
        *) drives='SD, USB, and NVMe' ;;
    esac

    check "The bootloader tries $drives in this order" boot_order_is_wanted

    if [ "$board" = rpi5 ]; then
        check 'The bootloader cuts the power after a shutdown' \
            [ "$cuts_power" = yes ]
    fi

    check 'Containers can be limited in memory' memory_can_be_limited
    check 'AppArmor is active' security_module_is_active apparmor
    check 'Yama is active' security_module_is_active yama
    check 'The power supply and the temperature are fine' hardware_is_fine
fi

if [ "$has_fan" = yes ]; then
    check 'The temperature controls the fan' fan_is_controlled
fi

if [ "$has_power_button" = yes ]; then
    check 'The power button is watched' button_is_watched
fi

if [ "$uses_wifi" = yes ]; then
    check 'Wi-Fi is connected' wifi_is_connected

    if [ -n "$wifi_address" ]; then
        check "Wi-Fi has the address $wifi_address" \
            wifi_has_address "$wifi_address"
    else
        check 'Wi-Fi has an IPv4 address' wifi_has_address
    fi
fi

[ "$failures" -eq 0 ]
