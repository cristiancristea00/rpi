# rpi

Installs the latest [Alpine Linux](https://alpinelinux.org) on Raspberry Pi 4
and 5 from a Mac and configures it over SSH: a small, hardened, headless Docker
server, reachable only from the home network and Tailscale.

> **Status:** tested in a virtual machine, not yet on a real Raspberry Pi.

## Setup

You need a Mac with Apple silicon, [uv](https://docs.astral.sh/uv/), and GnuPG
(`brew install uv gnupg`).

1. Clone this repository, copy `hosts.example.toml` to `hosts.toml`, and fill it
   in.
2. Let your devices reach the Raspberry Pis through Tailscale, but not the other
   way round: replace the default rule in the
   [access controls](https://console.tailscale.com/admin/acls/file) by these.

   ```json
   "tagOwners": {"tag:server": ["autogroup:admin"]},
   "grants": [{"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]}],
   ```

3. Create a single-use
   [auth key](https://console.tailscale.com/admin/settings/keys) with the tag
   `tag:server` for each Raspberry Pi, and store all secrets in the macOS
   Keychain: `uv run rpi secrets`.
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

Back up `hosts.toml` and `state/`. Without the host keys in `state/`, nothing
can connect to the Raspberry Pis any more.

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

Fans on the fan connector of a Raspberry Pi 5, on a GPIO pin, and on a PoE HAT
can be set in `hosts.toml`. `health` shows how fast they run.

`abbr --list` shows the short forms, such as `dcupd` for
`sudo docker compose up --detach`.

If a Raspberry Pi does not start any more, connect its drive to the Mac. The
boot partition holds `cmdline.txt` and `config.txt`. To start over, remove it in
the [Tailscale console](https://console.tailscale.com/admin/machines), create a
new key, run `uv run rpi secrets --replace`, and repeat the setup from step 5.
If one is stolen, remove it there too, and change the Wi-Fi passphrase.

## SSH from the Mac

`uv run rpi apply` writes `state/ssh_config`, which has the addresses, the host
keys, and post-quantum algorithms, because macOS prefers classical ones. For
`ssh rpi5` and Rex, add this at the top of `~/.ssh/config`:

```text
Include ~/path/to/rpi/state/ssh_config
```

## Development

See [AGENTS.md](AGENTS.md).

## Licence

Copyright (C) 2026 Cristian Cristea. [GPL-3.0-or-later](LICENSE).
