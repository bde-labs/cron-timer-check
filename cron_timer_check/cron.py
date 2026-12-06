"""Crontab checks: fields, day OR/AND quirks, uneven steps, unescaped percent signs, DST hours."""

import datetime
import re
from typing import List, Optional, Set, Tuple

from . import dst
from .fields import DAYS, MONTHS, FieldError, parse_field
from .model import Finding

SPECS = (("minute", 0, 59, {}), ("hour", 0, 23, {}), ("day of month", 1, 31, {}), ("month", 1, 12, MONTHS), ("day of week", 0, 7, DAYS))
NICKNAMES = ("@reboot", "@yearly", "@annually", "@monthly", "@weekly", "@daily", "@midnight", "@hourly")
ENV_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
TAG_5 = "cronie crontab(5)"


def clip(text: str) -> str:
    return text if len(text) <= 60 else text[:57] + "..."


def split_percent(command: str) -> Optional[Tuple[str, str]]:
    """Return (command cron runs, text that becomes stdin) for the first unescaped %, or None."""
    for index, char in enumerate(command):
        if char == "%" and (index == 0 or command[index - 1] != "\\"):
            return command[:index].replace("\\%", "%"), command[index + 1:]
    return None


def check_crontab(path: str, data: bytes, system: bool, default_tz: str, zones: dst.Zones) -> List[Finding]:
    found: List[Finding] = []
    text = data.decode("utf-8", "replace")
    lines = text.split("\n")
    zone_name = default_tz
    for number, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        env = ENV_LINE.match(line)
        if env:
            if env.group(1) in ("CRON_TZ", "TZ"):
                zone_name = env.group(2).strip().strip("'\"") or default_tz
                zones.windows(zone_name)
            continue
        tokens = line.split()
        nick = tokens[0].startswith("@")
        count = 1 if nick else 5
        need = count + (1 if system else 0) + 1
        if len(tokens) < need:
            found.append(Finding(path, number, "cron-fields", "error", "too few fields: expected %s%s and a command [%s]" % (
                "a nickname" if nick else "5 time fields", " and a user" if system else "", TAG_5)))
            continue
        if nick and tokens[0].lower() not in NICKNAMES:
            found.append(Finding(path, number, "cron-fields", "error", "unknown nickname %s [%s]" % (tokens[0], TAG_5)))
            continue
        rest = line
        for _ in range(need - 1):
            rest = rest.split(None, 1)[1]
        command = rest
        sets: List[Set[int]] = []
        if not nick:
            bad = False
            for token, (name, low, high, names) in zip(tokens[:5], SPECS):
                try:
                    sets.append(parse_field(token, low, high, names))
                except FieldError as exc:
                    found.append(Finding(path, number, "cron-fields", "error", "%s field `%s`: %s [%s]" % (name, token, exc, TAG_5)))
                    bad = True
            if not bad:
                found.extend(field_notes(path, number, tokens[:5]))
                found.extend(dst_notes(path, number, tokens[:5], sets, zone_name, zones))
        pieces = split_percent(command)
        if pieces is not None:
            found.append(Finding(path, number, "cron-percent", "warning", "an unescaped %% becomes a newline: cron runs `%s` and sends `%s` to it as standard input; write \\%% for a literal percent sign [%s]" % (
                clip(pieces[0]), clip(pieces[1].replace("%", "<newline>")), TAG_5)))
    if text and not text.endswith("\n") and lines[-1].strip() and not lines[-1].strip().startswith("#"):
        found.append(Finding(path, len(lines), "no-final-newline", "error", "the last entry has no trailing newline, so cron may ignore it [%s]" % TAG_5))
    return found


def field_notes(path: str, number: int, tokens: List[str]) -> List[Finding]:
    found: List[Finding] = []
    dom, dow = tokens[2], tokens[4]
    if not dom.startswith("*") and not dow.startswith("*"):
        found.append(Finding(path, number, "day-or", "warning", "both day fields are restricted, so cron runs on days that match either one (OR); for example `30 4 1,15 * 5` runs at 04:30 on the 1st and 15th and also every Friday [%s]" % TAG_5))
    for name, token, other in (("day of month", dom, dow), ("day of week", dow, dom)):
        if token.startswith("*") and token != "*" and not other.startswith("*"):
            found.append(Finding(path, number, "day-star-quirk", "info", "%s `%s` starts with `*`, and Debian's crontab(5) checks only the first character, so there the day fields are ANDed, not ORed as POSIX says [Debian crontab(5)]" % (name, token)))
    for name, token, size in (("minute", tokens[0], 60), ("hour", tokens[1], 24)):
        if token.startswith("*/") and size % int(token[2:].split(",")[0]) != 0:
            found.append(Finding(path, number, "uneven-step", "warning", "%s step `%s` does not divide %d, and steps restart at the start of each %s, so the gaps are uneven [%s NOTES]" % (name, token, size, "hour" if size == 60 else "day", TAG_5)))
    return found


def dst_notes(path: str, number: int, tokens: List[str], sets: List[Set[int]], zone_name: str, zones: dst.Zones) -> List[Finding]:
    def plain(token: str) -> bool:
        return all(item.isdigit() for item in token.split(","))

    if not plain(tokens[0]) or not plain(tokens[1]):
        return []
    times = [(hour, minute) for hour in sorted(sets[1]) for minute in sorted(sets[0])]
    star_dom, star_dow = tokens[2].startswith("*"), tokens[4].startswith("*")

    def day_ok(day: datetime.date) -> bool:
        in_dom = day.day in sets[2]
        in_dow = (day.weekday() + 1) % 7 in sets[4]
        if day.month not in sets[3]:
            return False
        return (in_dom or in_dow) if not star_dom and not star_dow else (in_dom and in_dow)

    found: List[Finding] = []
    for window, stamp in dst.hits(zones.windows(zone_name), times, day_ok):
        if window.kind == "skip":
            found.append(Finding(path, number, "dst-skip", "warning", "%s does not exist on %s in %s (clocks go %s). crontab(5) says a skipped time never runs; cron(8) says it runs immediately after the change; which applies depends on your cron implementation [cronie crontab(5), cron(8)]" % (
                stamp.strftime("%H:%M"), stamp.date(), zone_name, window.jump)))
        else:
            found.append(Finding(path, number, "dst-repeat", "warning", "%s happens twice on %s in %s (clocks go %s). crontab(5) says a repeated time runs twice; cron(8) says it is not run again; which applies depends on your cron implementation [cronie crontab(5), cron(8)]" % (
                stamp.strftime("%H:%M"), stamp.date(), zone_name, window.jump)))
    return found
