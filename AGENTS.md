# AGENTS.md

For coding agents; `CLAUDE.md` and `GEMINI.md` link here. A Python package on
the owner's Mac installs Alpine Linux on Raspberry Pis and configures them over
SSH. The Raspberry Pi needs only a shell.

## Map

| Path                 | Contents                                                |
| -------------------- | ------------------------------------------------------- |
| `hosts.example.toml` | Template of `hosts.toml`                                |
| `src/rpi/`           | The package; `cli.py` connects the other modules        |
| `src/rpi/files/`     | Scripts and keys used as they are                       |
| `src/rpi/deploy/`    | The pyinfra configuration: `tasks/` and their `files/`  |
| `tests/unit/`        | Tests that need no other machine                        |
| `tests/vm/`          | Tests that install Alpine in a virtual machine (QEMU)   |
| `tests/hardware/`    | Tests of a Raspberry Pi that is installed               |

## Checks

GitHub Actions runs the same on every push.

```sh
uv run ruff check && uv run ruff format --check && uv run ty check
uv run pytest
git ls-files | xargs grep -lE '^#!(/bin/sh|/sbin/openrc-run)' |
    xargs uv run --group shell sh -c 'shellcheck "$@" && shfmt --diff "$@"' sh
git ls-files '*.fish' | xargs -n 1 fish --no-execute
# After a change to the packages:
uv audit --locked --preview-features audit-command
# After a change to .github:
gh actions-lock && uv run --group shell --group workflows actionlint &&
    uv run --group workflows zizmor .github
# After a change to what runs on a Raspberry Pi; takes about three minutes:
uv run pytest tests/vm -n 6 --dist loadfile
# By hand, on one in hosts.toml; keeps it busy for ten minutes and restarts it:
uv run pytest tests/hardware --board rpi5 -v -s
```

## Conventions

* Never pin a version of Alpine; use the latest stable release.
* Name GitHub actions by their release tag. `gh actions-lock`
  (`gh extension install github/gh-actions-lock`) records the commit of each.
* Put files on a Raspberry Pi into effect with `run_service`, `run_after_change`,
  or `request_restart` from `deploy/common.py`, never with `did_change`, which
  forgets what an interrupted run left undone.
* Write shell commands that hold a value as `shell(t'…')` from `quoting.py`, which
  quotes the value.
* Use the idioms of the Python version in `pyproject.toml`, full words as names,
  annotations everywhere, and `Final[<type>]` for what is not reassigned.
* Log lines, in log files and scripts too, have the form
  `[time] [LEVEL] [name] message`: `log.py` in Python, `files/log.sh` in shell.
* Write British English, state why instead of what, and write "Raspberry Pi" in
  full: "Raspberry Pi 5" for that model, and `rpi5` as an identifier. Messages
  about one machine use `HostSettings.label`, which names its model.
* Start every message, prompt, and error with a capital letter. Put a word in
  front of a name that has none: "The service sshd", "The file /etc/motd".
* Keep Markdown files as short as possible.

## Commits

[Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) with a
mandatory scope in place of the type:

```text
<scope>[!]: <Imperative description without a period>

<why, in lines of at most 80 characters>

[BREAKING CHANGE: <description>]
Co-Authored-By: <assistant> <address>
Signed-off-by: <configured Git identity>
```

* Always `--signoff`. If GPG signing fails, stop and say so.
* Fold a fix into the commit it corrects (`--fixup`, `--autosquash`), pushed or
  not, and publish with `--force-with-lease`.
* The repository uses SHA-256 object names.

## Safety

* Never write to a disk of a real Raspberry Pi without the owner's confirmation
  of that disk.
* This repository is public: never commit `hosts.toml`, `state/`, or a secret,
  and keep secrets out of command lines, logs, and errors.
