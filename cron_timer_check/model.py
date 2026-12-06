"""Shared types."""

from typing import NamedTuple


class InputError(Exception):
    """Unusable input; the CLI prints it after `error: ` and exits 2."""


class Finding(NamedTuple):
    path: str
    line: int
    check: str
    severity: str
    message: str
