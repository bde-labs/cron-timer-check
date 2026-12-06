# cron-timer-check

Offline linter and explainer for crontabs and systemd `.timer` / `.service` units catching day-field OR/AND quirks, `%` expansion traps, DST skips/repeats, and read-only write paths.

[![Checks](https://github.com/bde-labs/cron-timer-check/actions/workflows/checks.yml/badge.svg)](https://github.com/bde-labs/cron-timer-check/actions/workflows/checks.yml) ![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue) ![Zero Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen) ![MIT License](https://img.shields.io/badge/license-MIT-green)

## Quickstart

Run directly with `uvx`, install with `pipx`, or run the module from a clone (Python 3.9+, standard library only; reads only the files you name and contacts nothing):

```sh
# Run without installing
uvx --from git+https://github.com/bde-labs/cron-timer-check cron-timer-check --tz America/Chicago --year 2026 path/to/jobs.cron

# Or install as a CLI command
pipx install git+https://github.com/bde-labs/cron-timer-check
cron-timer-check [--tz Area/City] [--year YYYY] [--system] [--json] PATH...

# Or clone and run on bundled synthetic samples
git clone https://github.com/bde-labs/cron-timer-check.git && cd cron-timer-check
python3 -B -m cron_timer_check --tz America/Chicago --year 2026 samples/clean.cron samples/clean.timer samples/clean.service
bash check
```

Example output on clean and broken samples:

```text
summary files=3 errors=0 warnings=0 infos=0
```

```text
samples/broken.cron:3 day-or warning: both day fields are restricted, so cron runs on days that match either one (OR); for example `30 4 1,15 * 5` runs at 04:30 on the 1st and 15th and also every Friday [cronie crontab(5)]
samples/broken.cron:6 cron-fields error: minute field `61`: value 61 is outside 0-59 [cronie crontab(5)]
samples/broken.service:8 bad-specifier error: ExecStartPre=: `%F` is not a systemd specifier, so the unit fails to load; write %% for a literal percent sign [systemd.unit(5)]
...
summary files=3 errors=6 warnings=9 infos=3
```

## CLI usage and exit codes

```sh
cron-timer-check [--tz Area/City] [--year YYYY] [--system] [--json] PATH...
python3 -B -m cron_timer_check [--tz Area/City] [--year YYYY] [--system] [--json] PATH...
```

`PATH` is a crontab (`*.cron`, `crontab*`; system format with a user column when the file is under a `cron.d/` folder or is named `crontab` with `--system`) or a systemd `*.timer` or `*.service` file. `--tz` (default `UTC`) is used when a crontab sets no `CRON_TZ` or `TZ` and an `OnCalendar=` names no zone. `--year` (default `2026`) picks the daylight-saving changes to check. `--json` prints JSON output.

Text output prints one line per finding: `<path>:<line> <check-id> <severity>: <message> [source]`, followed by `summary files=... errors=... warnings=... infos=...`.

Exit codes: `0` when there is no `error`, `1` if any `error` is found, `2` for unreadable input, usage errors, or an unknown time zone.

## Checks

- **Crontab**: `cron-fields` (range errors, reversed ranges, too few fields), `day-or`, `day-star-quirk`, `uneven-step`, `no-final-newline`, `cron-percent`, `dst-skip`, `dst-repeat`.
- **systemd**: `timer-unit`, `calendar-and`, `dst-skip` and `dst-repeat` for `OnCalendar=`, `specifier`, `bad-specifier`, `shell-syntax`, `exec-path`, `env-file`, `ro-write`.

## Limits (please read)

- **DST behaviour depends on your cron implementation.** cronie's `crontab(5)` says a skipped time never runs and a repeated time runs twice; its `cron(8)` says a skipped time runs immediately and a repeated time is not run again. The messages print both and do not pick one.
- The systemd checks are a **subset** of what `systemd-analyze verify` does on a real system, and they only know the specifiers listed in `systemd.unit(5)`.
- DST windows come from the `zoneinfo` database on the machine; an unknown zone exits `2` instead of guessing. Only fixed hour and minute times are checked.
- Sample files are invented. The tool never reads `/etc/crontab`, `/etc/cron.d` or `/etc/systemd`, and it does not run or install anything. No code was copied from any GPL tool.
- Sources: cronie and Debian `crontab(5)` and `cron(8)`; `systemd.time(7)`, `systemd.timer(5)`, `systemd.service(5)`, `systemd.unit(5)` and `systemd.exec(5)`; systemd issues 5595 and 8647.

## Contributing

Bug reports and feature requests are welcome in [Issues](https://github.com/bde-labs/cron-timer-check/issues). Questions and usage ideas belong in [Discussions](https://github.com/bde-labs/cron-timer-check/discussions).
