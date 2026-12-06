"""Daylight-saving windows for a zone and year, found with zoneinfo only."""

import datetime
import re
import zoneinfo
from typing import Callable, Dict, List, NamedTuple, Tuple

from .model import InputError

ZONE_PATTERN = re.compile(r"^[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+){0,2}$")


class Window(NamedTuple):
    kind: str  # "skip" (wall-clock times that do not exist) or "repeat" (times that happen twice)
    start: datetime.datetime  # naive local wall-clock, inclusive
    end: datetime.datetime  # naive local wall-clock, exclusive
    jump: str  # for example "02:00 to 03:00"


class Zones:
    def __init__(self, year: int) -> None:
        self.year = year
        self.cache: Dict[str, List[Window]] = {}

    def windows(self, name: str) -> List[Window]:
        if name not in self.cache:
            self.cache[name] = find_windows(load_zone(name), self.year)
        return self.cache[name]


def load_zone(name: str) -> zoneinfo.ZoneInfo:
    if not ZONE_PATTERN.match(name):
        raise InputError("unknown time zone %s" % name)
    try:
        return zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        raise InputError("unknown time zone %s" % name)


def find_windows(zone: zoneinfo.ZoneInfo, year: int) -> List[Window]:
    utc = datetime.timezone.utc
    moment = datetime.datetime(year, 1, 1, tzinfo=utc)
    end = datetime.datetime(year + 1, 1, 1, tzinfo=utc)
    hour = datetime.timedelta(hours=1)
    minute = datetime.timedelta(minutes=1)
    previous = moment.astimezone(zone).utcoffset()
    found: List[Window] = []
    while moment < end:
        moment += hour
        if moment.astimezone(zone).utcoffset() == previous:
            continue
        at = moment - hour
        while at.astimezone(zone).utcoffset() == previous:
            at += minute
        current = at.astimezone(zone).utcoffset()
        before = (at + previous).replace(tzinfo=None)
        after = (at + current).replace(tzinfo=None)
        if current > previous:
            found.append(Window("skip", before, after, "%s to %s" % (before.strftime("%H:%M"), after.strftime("%H:%M"))))
        else:
            found.append(Window("repeat", after, before, "%s back to %s" % (before.strftime("%H:%M"), after.strftime("%H:%M"))))
        previous = current
    return found


def hits(windows: List[Window], times: List[Tuple[int, int]], day_ok: Callable[[datetime.date], bool]) -> List[Tuple[Window, datetime.datetime]]:
    """Every (window, wall-clock time) where a job at one of `times` lands in a skipped or repeated hour on a day it runs."""
    found: List[Tuple[Window, datetime.datetime]] = []
    for window in windows:
        day = window.start.date()
        while day <= window.end.date():
            for hour, minute in times:
                stamp = datetime.datetime.combine(day, datetime.time(hour, minute))
                if window.start <= stamp < window.end and day_ok(day) and (window, stamp) not in found:
                    found.append((window, stamp))
            day += datetime.timedelta(days=1)
    return found
