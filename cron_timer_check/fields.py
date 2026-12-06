"""Parse one cron-style field (numbers, ranges, lists, steps, three-letter names) into a set of ints."""

import re
from typing import Dict, Set

MONTHS = {name: number for number, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DAYS = {name: number for number, name in enumerate("sun mon tue wed thu fri sat".split())}
NUMBER = re.compile(r"^[0-9]{1,3}$")


class FieldError(Exception):
    pass


def value_of(text: str, names: Dict[str, int]) -> int:
    if NUMBER.match(text):
        return int(text)
    if text.lower() in names:
        return names[text.lower()]
    raise FieldError("`%s` is not a number or a three-letter name" % text)


def parse_field(text: str, low: int, high: int, names: Dict[str, int]) -> Set[int]:
    values: Set[int] = set()
    for item in text.split(","):
        base, slash, step_text = item.partition("/")
        step = 1
        if slash:
            if not NUMBER.match(step_text) or not 1 <= int(step_text) <= high:
                raise FieldError("step `%s` must be a number from 1 to %d" % (step_text, high))
            step = int(step_text)
        if base == "*":
            first, last = low, high
        else:
            ends = base.split("-")
            if len(ends) > 2 or (slash and len(ends) == 1):
                raise FieldError("`%s` is not a valid value, range or step" % item)
            first = value_of(ends[0], names)
            last = value_of(ends[-1], names)
            for number in (first, last):
                if not low <= number <= high:
                    raise FieldError("value %d is outside %d-%d" % (number, low, high))
            if first > last:
                raise FieldError("reversed range %d-%d" % (first, last))
        values.update(range(first, last + 1, step))
    return {0 if number == 7 and high == 7 else number for number in values}
