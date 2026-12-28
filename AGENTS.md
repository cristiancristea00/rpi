# AGENTS.md

For coding agents; `CLAUDE.md` and `GEMINI.md` link here. A Python package on
the owner's Mac installs Alpine Linux on Raspberry Pis and configures them over
SSH. The Raspberry Pi needs only a shell.

## Map

| Path                 | Contents                                                |
| -------------------- | ------------------------------------------------------- |
| `hosts.example.toml` | Template of `hosts.toml`                                |
| `src/rpi/`           | The package; `cli.py` connects the other modules        |
| `tests/unit/`        | Tests that need no other machine                        |

## Checks

```sh
uv run ruff check && uv run ruff format --check && uv run ty check
uv run pytest
```

## Conventions

* Never pin a version of Alpine; use the latest stable release.
* Use the idioms of the Python version in `pyproject.toml`, full words as names,
  annotations everywhere, and `Final[<type>]` for what is not reassigned.
* Log lines, in log files and scripts too, have the form
  `[time] [LEVEL] [name] message`.
* Write British English, state why instead of what, and write "Raspberry Pi" in
  full.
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
