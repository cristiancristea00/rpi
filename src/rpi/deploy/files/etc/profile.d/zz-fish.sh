#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Continues every interactive login in fish. It is not the login shell of the
# account, because fish reads some quotes differently from sh, and commands that
# arrive over SSH are written for sh. A broken configuration of fish cannot lock
# anyone out either: "ssh -t <host> ash" starts without it.

case $- in
    *i*) [ ! -x /usr/bin/fish ] || exec /usr/bin/fish --login ;;
esac
