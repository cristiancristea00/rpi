#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Prints what the installer needs to know before it erases a drive, as
# name=value lines. Changes nothing. The Mac sets the variable `disk` and sends
# drive.sh along.

set -eu -o pipefail

: "${disk:?}"

block=/sys/block/${disk#/dev/}
chosen=/proc/device-tree/chosen

# A number that the firmware has left in the device tree, or nothing.
firmware_number() {
    if [ -s "$1" ]; then
        printf '%d' "0x$(hexdump -v -e '1/1 "%02x"' "$1")"
    fi
}

# The settings of the bootloader, with "|" for the ends of the lines.
bootloader_configuration() {
    local device

    for device in /sys/bus/nvmem/devices/*; do
        if grep -qs raspberrypi,bootloader-config \
            "$device/of_node/compatible"; then
            tr -d '\0' < "$device/nvmem" | tr '\n' '|'
        fi
    done
}

printf 'model=%s\n' "$(read_first /proc/device-tree/model)"
printf 'root=%s\n' \
    "$(awk '$2 == "/" { type = $3 } END { print type }' /proc/mounts)"
printf 'medium=%s\n' "$(medium)"
printf 'disk_sectors=%s\n' "$(sectors_of "$disk")"
printf 'disk_sector_bytes=%s\n' \
    "$(read_first "$block/queue/logical_block_size")"
printf 'disk_model=%s\n' \
    "$(read_first "$block/device/model" "$block/device/name")"
printf 'disk_serial=%s\n' "$(serial_of "$disk")"
printf 'bootloader_built=%s\n' \
    "$(firmware_number "$chosen/bootloader/build-timestamp")"
printf 'bootloader_capabilities=%s\n' \
    "$(firmware_number "$chosen/bootloader/capabilities")"
printf 'bootloader_configuration=%s\n' "$(bootloader_configuration)"
printf 'supply_milliamperes=%s\n' \
    "$(firmware_number "$chosen/power/max_current")"
