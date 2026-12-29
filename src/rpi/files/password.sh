#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Gives the user a new password. Runs as root, sent by the Mac, which sets the
# variables checked below. The old password stays if the new one does not work.

set -eu -o pipefail

: "${user_name:?}" "${new_password:?}"

# A lost connection must not end this between the change and the proof.
trap '' HUP

saved=$(awk -F: -v user="$user_name" '$1 == user { print $2 }' /etc/shadow)

# The user needs the password for sudo, so sudo has to accept it.
new_password_works() {
    printf '%s\n' "$new_password" |
        sudo -u "$user_name" sudo -k -S -p '' true 2> /dev/null
}

log INFO "Changing the password of $user_name"

if ! { printf '%s:%s\n' "$user_name" "$new_password" | chpasswd > /dev/null 2>&1 &&
    new_password_works; }; then
    if printf '%s:%s\n' "$user_name" "$saved" |
        chpasswd -e > /dev/null 2>&1; then
        sync
        log ERROR 'The new password does not work with sudo, so the old one is back'
    else
        log ERROR 'The new password does not work with sudo, and the old one could not be put back'
    fi

    exit 1
fi

sync
log INFO 'The new password works with sudo'
