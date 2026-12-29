#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# What the hardware says about itself, for every script that shows it.

# Prints a line for every fan: how fast it should run and, if it tells, how fast
# it does.
fan_state() {
    local device revolutions speed

    for device in /sys/class/hwmon/hwmon*; do
        case $(cat "$device/name" 2> /dev/null) in
            # Only a fan with a cable for it reports how fast it really is.
            pwmfan) revolutions=$(cat "$device/fan1_input" 2> /dev/null || true) ;;
            # This driver reports a number that somebody made up for all fans.
            gpio_fan) revolutions= ;;
            *) continue ;;
        esac

        # From 0 to 255.
        speed=$((($(cat "$device/pwm1") * 100 + 127) / 255))
        echo "$speed %${revolutions:+, $revolutions rpm}"
    done
}

# Usage: firmware_problems FLAGS, as "vcgencmd get_throttled" prints them. Prints
# a line for every problem, "now|TEXT" or "earlier|TEXT". What follows a
# semicolon in the text is advice.
firmware_problems() {
    local flags=$(($1)) bit text

    # The firmware sets a bit while a problem lasts, and the one 16 places higher
    # until the next restart.
    while read -r bit text; do
        if [ $((flags >> bit & 1)) -eq 1 ]; then
            echo "now|$text"
        elif [ $((flags >> (bit + 16) & 1)) -eq 1 ]; then
            echo "earlier|$text"
        fi
    done << END
0 the voltage is too low; use a better power supply
1 the processor is slowed down to a lower frequency
2 the processor is throttled
3 the temperature is at its soft limit
END
}
