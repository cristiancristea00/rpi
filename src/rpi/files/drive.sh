#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# What the scripts of the installer share about drives.

# Where the installer notes the drive that the system was started from, before it
# unmounts it.
medium_note=/run/rpi-medium

# The first of the given files that exists, without the spaces and the null byte
# that some of them end with.
read_first() {
    local file

    for file; do
        if [ -r "$file" ]; then
            tr -d '\0' < "$file" | sed 's/^ *//; s/ *$//'
            return
        fi
    done
}

# The whole drive that a partition is on.
drive_of() {
    local device=${1#/dev/}

    if [ -e "/sys/class/block/$device/partition" ]; then
        device=$(readlink -f "/sys/class/block/$device/..")
    fi

    echo "/dev/${device##*/}"
}

# The drive that the system was started from.
medium() {
    local partition

    partition=$(awk '$2 ~ "^/media/" { print $1; exit }' /proc/mounts)

    if [ -n "$partition" ]; then
        drive_of "$partition"
    else
        read_first "$medium_note"
    fi
}

sectors_of() {
    read_first "/sys/block/${1#/dev/}/size"
}

# The serial number of a drive. One on USB does not have it itself, but the
# adapter may, which is further up in the tree of devices. The number of the USB
# controller above that says nothing about the drive.
serial_of() {
    local directory

    directory=$(readlink -f "/sys/block/${1#/dev/}")

    while [ "${directory#/sys/devices/}" != "$directory" ]; do
        case ${directory##*/} in usb[0-9]*) return ;; esac

        if [ -s "$directory/serial" ]; then
            read_first "$directory/serial"
            return
        elif [ -s "$directory/device/serial" ]; then
            read_first "$directory/device/serial"
            return
        fi

        directory=${directory%/*}
    done
}
