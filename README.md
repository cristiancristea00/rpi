# rpi

Installs the latest [Alpine Linux](https://alpinelinux.org) on Raspberry Pi 4
and 5 from a Mac and configures it over SSH: a small, hardened, headless Docker
server, reachable only from the home network and Tailscale.

> **Status:** under construction. This file covers only what already works.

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

Then, for each Raspberry Pi, here `pi5`:

5. Flash the file from `state/images/` with
   [Raspberry Pi Imager](https://www.raspberrypi.com/software/) ("Use custom"),
   to the drive the Raspberry Pi will run from, or to an SD card to install
   from.
6. Reconnect the drive and prepare it:
   `uv run rpi prepare pi5 /Volumes/PIBOOT`. Add `--wifi` only if you have no
   network cable.
7. Start the Raspberry Pi from that drive and install:
   `uv run rpi install pi5`. This erases the drive named in `hosts.toml`, after
   asking.
8. Configure: `uv run rpi apply pi5`, and restart the Raspberry Pi. Repeat this
   after every change to `hosts.toml`; it changes only what is different. A new
   user or host name needs a new installation.

Back up `hosts.toml` and `state/`. Without the host keys in `state/`, nothing
can connect to the Raspberry Pis any more.

## SSH from the Mac

`uv run rpi apply` writes `state/ssh_config`, which has the addresses, the host
keys, and post-quantum algorithms, because macOS prefers classical ones. For
`ssh pi5` and Rex, add this at the top of `~/.ssh/config`:

```text
Include ~/path/to/rpi/state/ssh_config
```

## Development

See [AGENTS.md](AGENTS.md).

## Licence

Copyright (C) 2026 Cristian Cristea. [GPL-3.0-or-later](LICENSE).
