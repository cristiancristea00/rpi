# rpi

Installs the latest [Alpine Linux](https://alpinelinux.org) on Raspberry Pi 4
and 5 from a Mac and configures it over SSH: a small, hardened, headless Docker
server, reachable only from the home network and Tailscale.

> **Status:** tested on a Raspberry Pi 5, not yet on a Raspberry Pi 4.

## Setup

You need a Mac with Apple silicon, [uv](https://docs.astral.sh/uv/), and GnuPG
(`brew install uv gnupg`).

1. Clone this repository, copy `hosts.example.toml` to `hosts.toml`, and fill it
   in. If you have [only one](#one-raspberry-pi-or-both) Raspberry Pi, switch
   the other one off there.
2. Let your devices reach the Raspberry Pis and your routers through Tailscale,
   but not the other way round: replace the
   [access controls](https://console.tailscale.com/admin/acls/file) by those
   [below](#tailscale).
3. Create a single-use
   [auth key](https://console.tailscale.com/admin/settings/keys) for each
   Raspberry Pi, with the tag of its name, such as `tag:rpi5`, and with
   "Pre-approved" if you use device approval. Store all secrets in the macOS
   Keychain: `uv run rpi secrets`. It asks for the Wi-Fi passphrase if one of
   them uses Wi-Fi, and for a password and a key for each Raspberry Pi. Run it
   again to replace one: Enter keeps what is stored, and
   `uv run rpi secrets rpi5` asks only for those of `rpi5`. A new password is
   set on an installed Raspberry Pi as well.
4. Download and verify Alpine: `uv run rpi image`.

Then, for each Raspberry Pi, here `rpi5`:

5. Flash the file from `state/images/` with
   [Raspberry Pi Imager](https://www.raspberrypi.com/software/) ("Use custom"),
   to the drive the Raspberry Pi will run from, or to an SD card to install
   from.
6. Reconnect the drive and prepare it:
   `uv run rpi prepare rpi5 /Volumes/PIBOOT`. Add `--wifi` only if you have no
   network cable.
7. Start the Raspberry Pi from that drive and install:
   `uv run rpi install rpi5`. This erases the drive named in `hosts.toml`, after
   asking.
8. Configure: `uv run rpi apply rpi5`, and restart the Raspberry Pi. Repeat this
   after every change to `hosts.toml`; it changes only what is different. A new
   user or host name needs a new installation. Leave the power on meanwhile,
   because the first run may also write the bootloader. If that is interrupted,
   the bootloader image "SD Card Boot" of Raspberry Pi Imager repairs it.
9. In the [admin console](https://console.tailscale.com/admin/machines),
   approve it if `rpi apply` says that it waits for that, and give it the
   `tailscale_address` from `hosts.toml` under "Edit machine IPv4". Then check
   everything: `uv run rpi check rpi5`.

Back up `hosts.toml` and `state/`. Without the host keys in `state/`, nothing
can connect to the Raspberry Pis any more.

### One Raspberry Pi or both

The steps are the same. `hosts.toml` says which ones there are:

| Setup                 | `[hosts.rpi5]`    | `[hosts.rpi4]`    | New kernels |
| --------------------- | ----------------- | ----------------- | ----------- |
| Only a Raspberry Pi 5 | `enabled = true`  | `enabled = false` | Every night |
| Only a Raspberry Pi 4 | `enabled = false` | `enabled = true`  | Every night |
| Both                  | `enabled = true`  | `enabled = true`  | In turns    |

A command without a name, such as `uv run rpi check`, is for all that are
switched on, and no command touches one that is off. Switch one off only if it
is not running. One that still runs keeps its nights, and the other one takes
them too.

To add a second one, switch it on in `hosts.toml`, install it as above, and then
run `uv run rpi apply` without a name, so that the first one changes its nights.
Do the last step also after you have switched one off. `uv run rpi check` tells
whether it is still to do.

## Use

Put a Compose project into `/srv/compose/<name>/compose.yaml`, with `sudo`, and
start it with `compose <name> up --detach`. Every container needs `restart:
unless-stopped`, and every port that others may reach has to be in
`container_ports`. Do not give networks a bridge name of their own, which the
firewall would not know.

Every night, the Raspberry Pi updates its packages and containers, and restarts
if the kernel changed. A new image is used after it has been the current one for
three nights, unless you ran `compose <name> pull` yourself. A project that does
not work with it gets its old images back. `compose <name> down` takes a project
out.

A short press of the button on a Raspberry Pi 5 shuts it down, and the next one
starts it; in between, it uses almost no power. While an update runs, the
shutdown waits for its end, for up to an hour. Do not hold the button, which cuts
the power at once.

| Where        | Command                       | Purpose                               |
| ------------ | ----------------------------- | ------------------------------------- |
| Mac          | `uv run rpi check`            | Check the running system              |
| Mac          | `uv run rpi measure`          | Show the memory use per program       |
| Raspberry Pi | `compose <project> <command>` | Docker Compose from any directory     |
| Raspberry Pi | `svc <action> <service>`      | Manage services                       |
| Raspberry Pi | `logs <name>`                 | Follow a log                          |
| Raspberry Pi | `health`, `mem`, `ports`      | Hardware, memory, and reachable ports |
| Raspberry Pi | `update-now`                  | Update without waiting for the night  |

A Raspberry Pi starts from an SD card if there is one, then from USB, and then
from NVMe; `rpi check` tells whether it does. If you installed from another
drive, take that one out, because it would start instead, also when the nightly
update restarts the Raspberry Pi.

Names are looked up by a resolver on each Raspberry Pi, for its containers too.
It asks Cloudflare, then Quad9 if Cloudflare does not answer, and Google last.
Cloudflare and Quad9 do not find names that are known for malware. The questions
are encrypted, with two exceptions: those for the time servers if nothing else
works, as with a wrong date, and all of them from the time when `rpi apply` finds
the resolver broken until it has repaired it. The Raspberry Pi prefers IPv6.
Containers have it too, but most programs in them prefer IPv4.

The time comes from four providers that sign it. Only while none of them can be
reached, 2.pool.ntp.org and time.nist.gov count, which do not sign it.

Fans on the fan connector of a Raspberry Pi 5, on a GPIO pin, and on a PoE HAT
can be set in `hosts.toml`. `health` shows how fast they run.

At login, the state of the Raspberry Pi appears, with an image in a terminal of
at least 100 columns. `fastfetch` shows it again. Problems are red. What only
root can find out is up to five minutes old, and not known in the first minute
after a start.

`abbr --list` shows the short forms, such as `dcupd` for
`sudo docker compose up --detach`.

If a Raspberry Pi does not start any more, connect its drive to the Mac. The
boot partition holds `cmdline.txt` and `config.txt`. To start over, remove it in
the [admin console](https://console.tailscale.com/admin/machines) first, which
frees its address, create a new key, store it with `uv run rpi secrets rpi5`,
and repeat the setup from step 5. If one is stolen, remove it there too, and
change the Wi-Fi passphrase.

## SSH from the Mac

`uv run rpi install` and `apply` write `state/ssh_config`. It has every name and
address in `hosts.toml`, the host keys, and post-quantum algorithms, because
macOS prefers classical ones. For Rex, `ssh rpi5`, and `ssh alice@192.168.1.50`,
add this at the top of `~/.ssh/config`:

```text
Include ~/path/to/rpi/state/ssh_config
```

## Tailscale

Your own devices reach each other, the routers, and, for SSH and ping, the
Raspberry Pis. No rule starts at a router or a Raspberry Pi, so these reach
nothing. A tag without owners can be given out only by an admin, in the console
or with an auth key. Leave out the routers if you have none in Tailscale. Both
Raspberry Pis can stay if you have only one, because a tag that no machine has
matches nothing.

```jsonc
{
    "tagOwners": {
        "tag:router-home": [],
        "tag:router-travel": [],
        "tag:rpi5": [],
        "tag:rpi4": [],
    },
    "hosts": {
        "laptop": "100.64.0.1",
        "phone": "100.64.0.2",
        "home-network": "192.168.1.0/24",
    },
    "ipsets": {"ipset:my-devices": ["host:laptop", "host:phone"]},
    "grants": [
        {
            "src": ["ipset:my-devices"],
            "dst": ["ipset:my-devices", "tag:router-home", "tag:router-travel"],
            "ip": ["*"],
        },
        // The home network and the internet, only through the routers.
        {
            "src": ["ipset:my-devices"],
            "dst": ["home-network"],
            "via": ["tag:router-home"],
            "ip": ["*"],
        },
        {
            "src": ["ipset:my-devices"],
            "dst": ["autogroup:internet"],
            "via": ["tag:router-home", "tag:router-travel"],
            "ip": ["*"],
        },
        // Add the ports in container_ports that you want to reach from outside.
        {
            "src": ["ipset:my-devices"],
            "dst": ["tag:rpi5", "tag:rpi4"],
            "ip": ["tcp:22", "icmp:*"],
        },
    ],
    "autoApprovers": {
        "routes": {"192.168.1.0/24": ["tag:router-home"]},
        "exitNode": ["tag:router-home", "tag:router-travel"],
    },
    // Tailscale refuses a policy that fails one of these.
    "tests": [
        {"src": "laptop", "accept": ["tag:rpi5:22", "tag:rpi4:22"], "deny": ["tag:rpi5:80"]},
        {"src": "phone", "accept": ["tag:rpi5:22", "tag:rpi4:22"]},
        {"src": "tag:rpi5", "deny": ["laptop:22", "tag:rpi4:22", "tag:router-home:22"]},
        {"src": "tag:rpi4", "deny": ["laptop:22", "tag:rpi5:22", "tag:router-home:22"]},
        {"src": "tag:router-home", "deny": ["laptop:22", "tag:rpi5:22"]},
        {"src": "tag:router-travel", "deny": ["laptop:22", "tag:rpi5:22"]},
    ],
}
```

The name servers under [DNS](https://console.tailscale.com/admin/dns) do not count
for the Raspberry Pis, whose resolver asks Tailscale only for the names of your
machines, such as `laptop.<your network>.ts.net`.

The rules hold for these IPv4 addresses only. A program that is given the full
Tailscale name of a Raspberry Pi may try its IPv6 address first and wait, so use
`ssh rpi5` or the address.

## Development

See [AGENTS.md](AGENTS.md).

## Licence

Copyright (C) 2026 Cristian Cristea. [GPL-3.0-or-later](LICENSE).

Raspberry Pi is a trademark of Raspberry Pi Ltd.
