"""systemd .timer and .service checks (a subset of what `systemd-analyze verify` does)."""

import datetime
import posixpath
import shlex
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

from . import dst
from .fields import DAYS, MONTHS, FieldError, parse_field
from .model import Finding

SPECIFIERS = {
    "a": "the architecture", "A": "the OS image version", "b": "the boot ID", "B": "the OS build ID", "C": "the cache directory root",
    "d": "the credentials directory", "D": "the shared data directory", "E": "the configuration directory root", "f": "the unescaped file name", "g": "the user's group",
    "G": "the group ID", "h": "the user's home directory", "H": "the host name", "i": "the instance name", "I": "the unescaped instance name",
    "j": "the final prefix component", "J": "the unescaped final prefix component", "l": "the short host name", "L": "the log directory root",
    "m": "the machine ID", "M": "the OS image ID", "n": "the full unit name", "N": "the unit name without its suffix", "o": "the OS ID",
    "p": "the prefix name", "P": "the unescaped prefix name", "q": "the pretty host name", "s": "the user's shell", "S": "the state directory root",
    "t": "the runtime directory root", "T": "the temporary directory", "u": "the user name", "U": "the user ID", "v": "the kernel release",
    "V": "the large temporary directory", "w": "the OS version ID", "W": "the OS variant ID", "y": "the unit file path", "Y": "the unit file directory",
}
SHELLS = ("sh", "bash", "dash", "zsh")
OPERATORS = ("|", "||", ">", ">>", "<", "&&", ";", "&")
SHORTHANDS = ("minutely", "hourly", "daily", "monthly", "weekly", "quarterly", "semiannually", "yearly", "annually")
WRITABLE_ROOTS = ("/var", "/etc", "/usr", "/opt")
DIRECTORY_BASES = {"StateDirectory": "/var/lib", "CacheDirectory": "/var/cache", "LogsDirectory": "/var/log", "RuntimeDirectory": "/run"}
ABSOLUTE_PATH_SPECIFIERS = frozenset({"C", "d", "D", "E", "f", "h", "L", "S", "t", "T", "V", "y", "Y"})
TAG_TIME = "systemd.time(7)"
TAG_UNIT = "systemd.unit(5)"
TAG_EXEC = "systemd.exec(5)"


class Setting(NamedTuple):
    line: int
    section: str
    key: str
    value: str


def read_settings(data: bytes) -> List[Setting]:
    settings: List[Setting] = []
    section = ""
    pending = ""
    start = 0

    def record(line_no: int, text: str) -> None:
        nonlocal section
        if text.startswith("[") and text.endswith("]"):
            section = text[1:-1]
        elif "=" in text:
            key, _, value = text.partition("=")
            settings.append(Setting(line_no, section, key.strip(), value.strip()))

    for number, raw in enumerate(data.decode("utf-8", "replace").split("\n"), 1):
        line = raw.strip()
        if line and line[0] in "#;":
            continue
        if pending:
            line = (pending + " " + line).strip()
            number = start
        elif not line:
            continue
        if line.endswith("\\"):
            pending, start = line[:-1].rstrip(), number
            continue
        pending = ""
        record(number, line)
    if pending:
        record(start, pending)
    return settings


class Calendar(NamedTuple):
    weekdays: Optional[Set[int]]
    dom_text: str
    months: Set[int]
    doms: Set[int]
    year: str
    time: Optional[Tuple[int, int]]
    zone: str


def parse_calendar(value: str) -> Optional[Calendar]:
    tokens = value.split()
    if not tokens or (len(tokens) == 1 and tokens[0].lower() in SHORTHANDS):
        return None
    weekdays: Optional[Set[int]] = None
    zone = ""
    try:
        if tokens[0][0].isalpha() and ":" not in tokens[0]:
            weekdays = parse_field(tokens.pop(0).replace("..", "-"), 0, 7, DAYS)
        year, month_text, dom_text = "*", "*", "*"
        if tokens and "-" in tokens[0] and ":" not in tokens[0]:
            parts = tokens.pop(0).split("-")
            if len(parts) not in (2, 3):
                return None
            year = parts[0] if len(parts) == 3 else "*"
            month_text, dom_text = parts[-2], parts[-1]
        time: Optional[Tuple[int, int]] = None
        if tokens and ":" in tokens[0]:
            clock = tokens.pop(0).split(":")
            if len(clock) in (2, 3) and clock[0].isdigit() and clock[1].isdigit() and int(clock[0]) < 24 and int(clock[1]) < 60:
                time = (int(clock[0]), int(clock[1]))
        if tokens and len(tokens) == 1 and tokens[0][0].isalpha():
            zone = tokens.pop(0)
        if tokens:
            return None
        return Calendar(weekdays, dom_text, parse_field(month_text.replace("..", "-"), 1, 12, MONTHS), parse_field(dom_text.replace("..", "-"), 1, 31, {}), year, time, zone)
    except FieldError:
        return None


def check_unit(path: str, data: bytes, present: Set[str], default_tz: str, zones: dst.Zones) -> List[Finding]:
    settings = read_settings(data)
    name = posixpath.basename(path)
    found: List[Finding] = []
    if name.endswith(".timer"):
        timer = [s for s in settings if s.section == "Timer"]
        if not any(s.key == "Unit" and s.value for s in timer) and name[:-6] + ".service" not in present:
            line = timer[0].line if timer else 1
            found.append(Finding(path, line, "timer-unit", "error", "no Unit= and no %s among the inputs, so the timer has nothing to start [systemd.timer(5)]" % (name[:-6] + ".service")))
        for item in timer:
            if item.key == "OnCalendar":
                found.extend(calendar_notes(path, item, default_tz, zones))
    else:
        found.extend(service_notes(path, settings))
    return found


def calendar_notes(path: str, item: Setting, default_tz: str, zones: dst.Zones) -> List[Finding]:
    cal = parse_calendar(item.value)
    if cal is None:
        return []
    found: List[Finding] = []
    if cal.weekdays is not None and cal.dom_text != "*":
        found.append(Finding(path, item.line, "calendar-and", "info", "OnCalendar=%s has a weekday and a day of month; systemd matches both (AND), while cron matches either (OR) [%s]" % (item.value, TAG_TIME)))
    if cal.time is None:
        return found
    zone_name = cal.zone or default_tz

    def day_ok(day: datetime.date) -> bool:
        return (
            (cal.weekdays is None or (day.weekday() + 1) % 7 in cal.weekdays)
            and day.month in cal.months and day.day in cal.doms and (cal.year == "*" or cal.year == str(day.year))
        )

    for window, stamp in dst.hits(zones.windows(zone_name), [cal.time], day_ok):
        what = "does not exist" if window.kind == "skip" else "happens twice"
        found.append(Finding(path, item.line, "dst-" + window.kind, "warning", "%s %s on %s in %s (clocks go %s); systemd may skip a timer in the skipped hour or not fire it in the repeated hour (systemd issues 5595 and 8647, still open) [%s]" % (
            stamp.strftime("%H:%M"), what, stamp.date(), zone_name, window.jump, TAG_TIME)))
    return found


def percent_notes(path: str, item: Setting, text: str) -> List[Finding]:
    known: List[str] = []
    unknown: List[str] = []
    index = 0
    while index < len(text):
        if text[index] == "%":
            nxt = text[index + 1] if index + 1 < len(text) else ""
            if nxt == "%":
                index += 2
                continue
            if nxt in SPECIFIERS:
                note = "`%%%s` expands to %s" % (nxt, SPECIFIERS[nxt])
                if note not in known:
                    known.append(note)
            else:
                note = "`%%%s`" % nxt
                if note not in unknown:
                    unknown.append(note)
        index += 1
    found: List[Finding] = []
    if known:
        found.append(Finding(path, item.line, "specifier", "warning", "%s=: %s; systemd expands these, so a literal use needs %%%% (unlike cron's \\%%) [%s]" % (item.key, ", ".join(known), TAG_UNIT)))
    if unknown:
        found.append(Finding(path, item.line, "bad-specifier", "error", "%s=: %s is not a systemd specifier, so the unit fails to load; write %%%% for a literal percent sign [%s]" % (item.key, ", ".join(unknown), TAG_UNIT)))
    return found


def under(target: str, base: str) -> bool:
    return target == base or target.startswith(base.rstrip("/") + "/")


def has_absolute_prefix(value: str) -> bool:
    return value.startswith("/") or (len(value) >= 2 and value[0] == "%" and value[1] in ABSOLUTE_PATH_SPECIFIERS)


def service_notes(path: str, settings: List[Setting]) -> List[Finding]:
    found: List[Finding] = []
    service = [s for s in settings if s.section == "Service"]
    exemptions: Dict[str, List[str]] = {}
    for item in service:
        if item.key == "ReadWritePaths":
            parts = item.value.split()
            if not parts:
                exemptions[item.key] = []
            else:
                exemptions.setdefault(item.key, []).extend(part.lstrip("-+") for part in parts)
        elif item.key in DIRECTORY_BASES:
            parts = item.value.split()
            if not parts:
                exemptions[item.key] = []
            else:
                exemptions.setdefault(item.key, []).extend(
                    posixpath.join(DIRECTORY_BASES[item.key], part) for part in parts
                )
    allowed = [entry for paths in exemptions.values() for entry in paths]
    locked = any(s.key == "DynamicUser" and s.value.lower() in ("yes", "true", "1", "on") for s in service) or any(s.key == "ProtectSystem" and s.value == "strict" for s in service)
    for item in service:
        if item.key in ("ExecStart", "ExecStartPre"):
            found.extend(percent_notes(path, item, item.value))
            text = item.value.lstrip("@-:+!")
            shell_prefix = text.startswith("|")
            try:
                words = shlex.split(text.lstrip("|"))
            except ValueError:
                words = text.lstrip("|").split()
            if not words:
                continue
            if "/" in words[0] and not has_absolute_prefix(words[0]):
                found.append(Finding(path, item.line, "exec-path", "error", "%s= runs `%s`, which has a slash but is not an absolute path [%s]" % (item.key, words[0], "systemd.service(5)")))
            explicit_shell = posixpath.basename(words[0]) in SHELLS and "-c" in words[1:]
            if not shell_prefix and not explicit_shell and any(word in OPERATORS for word in words[1:]):
                found.append(Finding(path, item.line, "shell-syntax", "warning", "%s= is not run by a shell, so `|`, `>`, `<`, `&&`, `;` and `&` are passed to the program as plain arguments; use `/bin/sh -c '...'` [%s]" % (item.key, "systemd.service(5)")))
            if item.key == "ExecStart" and locked:
                for word in words[1:]:
                    for candidate in ([word] + ([word.split("=", 1)[1]] if "=" in word else [])):
                        if any(under(candidate, root) for root in WRITABLE_ROOTS) and not any(under(candidate, base) for base in allowed):
                            found.append(Finding(path, item.line, "ro-write", "warning", "%s is under a read-only tree with DynamicUser=yes or ProtectSystem=strict and is not in ReadWritePaths= or a StateDirectory=, CacheDirectory=, LogsDirectory= or RuntimeDirectory= location [%s]" % (candidate, TAG_EXEC)))
        if item.key == "EnvironmentFile":
            env_path = item.value[1:] if item.value.startswith("-") else item.value
            if item.value and not has_absolute_prefix(env_path):
                if "$" in env_path:
                    found.append(Finding(path, item.line, "env-file", "error", "EnvironmentFile=%s is not an absolute path and contains `$`, which systemd does not expand there [%s]" % (item.value, TAG_EXEC)))
                else:
                    found.append(Finding(path, item.line, "env-file", "error", "EnvironmentFile=%s is not an absolute path [%s]" % (item.value, TAG_EXEC)))
            elif "$" in env_path:
                found.append(Finding(path, item.line, "env-file", "warning", "EnvironmentFile=%s contains `$`, which systemd treats literally and does not expand there [%s]" % (item.value, TAG_EXEC)))
            if item.value.startswith("-"):
                found.append(Finding(path, item.line, "env-file", "info", "EnvironmentFile=%s: the leading `-` makes the file optional, so a missing file is ignored without an error [%s]" % (item.value, TAG_EXEC)))
    return found
