#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# The form and the colours of the log lines of every script on a Raspberry Pi,
# the same as in log.py: [2026.12.28 19:06:50.462 EET] [INFO] [name] message.
#
# Read into a script that has set `log_name`. Colour is for terminals, unless
# `log_colour` is set to "always" or "never".

: "${log_name:?}"

case ${log_colour:-auto} in
    always) log_escape=$(printf '\033') ;;
    never) log_escape= ;;
    *)
        log_escape=

        if [ -t 2 ] && [ -z "${NO_COLOR:-}" ]; then
            log_escape=$(printf '\033')
        fi
        ;;
esac

# Usage: log LEVEL MESSAGE
log() {
    local level=$1 message=$2 stamp zone colour

    # The date command of busybox has no fractions of a second. The kernel
    # creates this directory when it is looked at, so its age is always zero.
    stamp=$(stat -c %y /proc/self/ | sed 's/-/./g; s/\(\.[0-9]\{3\}\).*/\1/')
    zone=$(date +%Z)

    case $level in
        DEBUG) colour=34 ;;
        INFO) colour=32 ;;
        WARNING) colour=33 ;;
        *) colour='1;31' ;;
    esac

    if [ -n "$log_escape" ]; then
        printf '%s[2m[%s %s]%s[0m %s[%sm[%s]%s[0m %s[36m[%s]%s[0m %s\n' \
            "$log_escape" "$stamp" "$zone" "$log_escape" \
            "$log_escape" "$colour" "$level" "$log_escape" \
            "$log_escape" "$log_name" "$log_escape" "$message" >&2
    else
        printf '[%s %s] [%s] [%s] %s\n' \
            "$stamp" "$zone" "$level" "$log_name" "$message" >&2
    fi
}

# The seconds since the start of the system. Durations are measured with them,
# because the time servers can change the clock in the meantime.
uptime_seconds() {
    cut -d . -f 1 /proc/uptime
}

# Usage: seconds_since START, which is an earlier value of uptime_seconds.
seconds_since() {
    echo "$(($(uptime_seconds) - $1)) s"
}

# The model, such as "Raspberry Pi 5 Model B Rev 1.0". A virtual machine has no
# such file, or one with a name that says nothing.
machine_model() {
    if [ -r /proc/device-tree/model ]; then
        tr -d '\0' < /proc/device-tree/model
    else
        echo 'virtual machine'
    fi
}

# Usage: logged COMMAND... Runs a command, gives its output the form of log
# lines, and returns its exit code, for which the script needs "set -o pipefail".
logged() {
    "$@" 2>&1 | while IFS= read -r line; do
        [ -z "$line" ] || log INFO "$line"
    done
}
