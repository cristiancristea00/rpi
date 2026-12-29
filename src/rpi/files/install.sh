#!/bin/sh
# Copyright (C) 2026 Cristian Cristea
# SPDX-License-Identifier: GPL-3.0-or-later
# shellcheck shell=busybox
#
# Installs the running Alpine system onto a drive, which it erases. The Mac runs
# it on a Raspberry Pi that was started from a prepared image, and sets the
# variables checked below, and sends drive.sh along. Prints the public host keys
# of the new system.

set -eu -o pipefail

: "${disk:?}" "${kernel_options:?}" "${host_name:?}" "${user_name:?}"
: "${full_name:?}" "${user_password:?}" "${authorized_keys:?}"
: "${sshd_configuration:?}" "${boot_directory:?}" "${host_key_types:?}"
: "${disk_sectors:?}" "${boot_files:?}" "${medium_note:?}"
# These may be empty.
: "${disk_serial?}" "${firmware_settings?}"

target=/mnt

fail() {
    log ERROR "$1"
    exit 1
}

# A partition of the drive, by its number.
partition() {
    case $disk in
        *[0-9]) echo "${disk}p$1" ;;
        *) echo "$disk$1" ;;
    esac
}

unmount_target() {
    awk -v target="$target" '$2 == target || index($2, target "/") == 1 {
        print $2
    }' /proc/mounts | sort -r | xargs -r umount
}

# After a lost connection, the last command of the earlier run may still be busy.
exec 9> /run/rpi-install.lock
flock -n 9 || fail 'Another installation is still running'

# Certificates cannot be checked with a wrong date, and a Raspberry Pi without a
# clock battery starts with one.
began=$(uptime_seconds)
log INFO "Installing $host_name on this machine: $(machine_model)"
log INFO "The installer runs Alpine $(cat /etc/alpine-release)"
log INFO 'Waiting for the time servers'
chronyc waitsync 60 0 0 2 > /dev/null ||
    fail 'No time server answered. Is the cable connected?'
log INFO "The clock is right after $(seconds_since "$began")"

log INFO 'Installing the packages that the installer needs'
logged apk add --update-cache sudo

if ! id "$user_name" > /dev/null 2>&1; then
    log INFO "Creating the user $user_name"
    adduser -D -g "$full_name" -s /bin/ash "$user_name"
fi

addgroup "$user_name" wheel
printf '%s:%s\n' "$user_name" "$user_password" | chpasswd > /dev/null 2>&1

home=$(getent passwd "$user_name" | cut -d: -f6)
install -d -m 0700 -o "$user_name" -g "$user_name" "$home" "$home/.ssh"
printf '%s\n' "$authorized_keys" > "$home/.ssh/authorized_keys"
chmod 0600 "$home/.ssh/authorized_keys"
chown "$user_name:$user_name" "$home/.ssh/authorized_keys"
# Alpine's installer copies /etc, and nothing else unless it is listed.
lbu include "$home/.ssh/authorized_keys" > /dev/null
log INFO "The user $user_name may log in with $(printf '%s\n' "$authorized_keys" | wc -l) SSH keys"

printf 'Defaults lecture=never\n%%wheel ALL=(ALL:ALL) ALL\n' \
    > /etc/sudoers.d/wheel
chmod 0440 /etc/sudoers.d/wheel
visudo --check --quiet || fail 'The configuration of sudo is not valid'

# The kernel modules are mounted from the image. Alpine's installer releases the
# image by itself only if it is on the drive to be erased, and in Alpine 3.25
# that fails: copy-modloop deletes a link that the service has already deleted.
# Without the service, the installer has nothing to release.
if rc-service --quiet modloop status; then
    log INFO 'Moving the kernel modules to memory'
    cp -a "$(readlink -f /lib/modules)" /lib/modules.copy
    rc-service --quiet modloop stop
    rm -rf /lib/modules
    mv /lib/modules.copy /lib/modules
fi

# A second attempt could not find it out any more.
medium > "$medium_note.new"
mv "$medium_note.new" "$medium_note"

awk '$2 ~ "^/media/" { print $2 }' /proc/mounts | while read -r directory; do
    log INFO "Releasing $directory"
    umount "$directory"
done

# The names of drives follow the order in which they were found.
[ "$(sectors_of "$disk")" = "$disk_sectors" ] &&
    [ "$(serial_of "$disk")" = "$disk_serial" ] ||
    fail "The drive $disk is not the one any more that was shown"

log INFO "Erasing $disk with $disk_sectors sectors and installing Alpine"
attempt=1
began=$(uptime_seconds)

# The installer downloads the whole system, and gives up if one download fails.
# By then the drive is erased, so stopping here would leave nothing to start.
until logged env ERASE_DISKS="$disk" KERNELOPTS="$kernel_options" BOOT_SIZE=512 \
    setup-disk -m sys -s 0 "$disk" < /dev/null; do
    [ "$attempt" -lt 3 ] ||
        fail "Alpine's installer failed three times. Leave the power on, because the drive has no system now, and run this again"
    log WARNING "Alpine's installer failed and is tried again (attempt $attempt of 3)"
    attempt=$((attempt + 1))
    unmount_target
    sleep 5
done

log INFO "Alpine's installer has finished after $(seconds_since "$began")"
log INFO 'Checking the new system before it is started'
unmount_target
trap unmount_target EXIT
mount "$(partition 2)" "$target"
mount "$(partition 1)" "$target$boot_directory"

rm -f "$target"/etc/ssh/ssh_host_* "$target/etc/apk/protected_paths.d/lbu.list"

# These would lock the installer out of the running system, because the SSH
# server reads its configuration again for every connection.
printf '%s\n' "$sshd_configuration" \
    > "$target/etc/ssh/sshd_config.d/10-rpi.conf"
# Alpine's image lets root log in at the console without a password.
chroot "$target" passwd -l root > /dev/null 2>&1

# The keys are created here. Without this setting, the service would add an RSA
# and an ECDSA key at the first start.
printf 'sshd_disable_keygen="yes"\n' > "$target/etc/conf.d/sshd"

# A type that this version of OpenSSH does not know yet is skipped.
for type in $host_key_types; do
    key=$target/etc/ssh/ssh_host_$(echo "$type" | tr - _)_key

    if ssh-keygen -q -t "$type" -N '' -C "$host_name" -f "$key" 2> /dev/null; then
        log INFO "Created a host key of the type $type"
    else
        log INFO "This version of OpenSSH has no host keys of the type $type"
    fi
done

# A Raspberry Pi 4 starts from this date until the time servers answer.
mkdir -p "$target/var/lib/misc"
touch "$target/var/lib/misc/openrc-shutdowntime"

cmp -s "$home/.ssh/authorized_keys" "$target$home/.ssh/authorized_keys" ||
    fail 'The SSH keys did not reach the new system'
owner=$(id -u "$user_name"):$(id -g "$user_name")

for path in "$home" "$home/.ssh" "$home/.ssh/authorized_keys"; do
    [ "$(stat -c %u:%g "$target$path")" = "$owner" ] ||
        fail "The path $path of the new system does not belong to $user_name"
done

log INFO "The SSH keys of $user_name are in place"
grep -q "^$user_name:\\\$6\\\$" "$target/etc/shadow" ||
    fail "The user $user_name has no password on the new system"
grep -q '^root:!' "$target/etc/shadow" ||
    fail 'The account root is not locked on the new system'

log INFO "The user $user_name has a password for sudo, and root is locked"

for service in boot/networking default/sshd default/chronyd; do
    [ -L "$target/etc/runlevels/$service" ] ||
        fail "The new system does not start $service"
done

log INFO 'The network, the SSH server, and the time service will start'
# The server needs /dev/null and a source of random numbers.
mount -o bind /dev "$target/dev"
chroot "$target" /usr/sbin/sshd -t 2> /dev/null ||
    fail 'The SSH server would not start'
[ -x "$target/usr/bin/sudo" ] || fail 'The new system has no sudo'

log INFO 'The SSH server accepts its configuration'

for file in $boot_files; do
    [ -s "$target/boot/$file" ] || fail "The new system lacks /boot/$file"
done

log INFO "The boot partition has every file: $boot_files"

if [ -n "$firmware_settings" ]; then
    printf '%s\n' "$firmware_settings" > "$target/boot/usercfg.txt"

    for option in $kernel_options; do
        grep -qwF -- "$option" "$target/boot/cmdline.txt" ||
            fail "The kernel command line lacks $option"
    done

    log INFO "The kernel command line has every option: $kernel_options"
fi

cat "$target"/etc/ssh/ssh_host_*_key.pub
sync
log INFO 'The new system is ready'
