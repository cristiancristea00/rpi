#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Reads the bootloader, which is in a chip on the board.

# The settings that the bootloader was started with, one on each line. A change
# shows only after a restart.
bootloader_configuration() {
    local device

    for device in /sys/bus/nvmem/devices/*; do
        if grep -qs raspberrypi,bootloader-config \
            "$device/of_node/compatible"; then
            log INFO "Reading the settings of the bootloader from $device"
            tr -d '\0' < "$device/nvmem"
            return
        fi
    done

    # Older firmware does not hand them to the kernel. The installer does not
    # have this program, and an old firmware may answer with an error.
    log INFO 'Asking the firmware for the settings of the bootloader'
    vcgencmd bootloader_config 2> /dev/null | grep -v '^error=' || true
}
