"""Command line: python3 -B -m cron_timer_check [--tz Area/City] [--year YYYY] [--system] [--json] PATH..."""

import json
import posixpath
import sys
from typing import Callable, Dict, List, NamedTuple, Optional, Set, TextIO

from . import cron, dst, units
from .model import Finding, InputError

USAGE = "expected [--tz Area/City] [--year YYYY] [--system] [--json] PATH..."
MAX_BYTES = 1048576
MAX_FILES = 50
SEVERITIES = ("error", "warning", "info")


class Options(NamedTuple):
    paths: List[str]
    tz: str
    year: int
    system: bool
    as_json: bool


def read_file(path: str) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(MAX_BYTES + 1)
    except OSError:
        raise InputError("cannot read %s" % path)


def parse_args(argv: List[str]) -> Options:
    paths: List[str] = []
    values: Dict[str, str] = {}
    flags: Set[str] = set()
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("--json", "--system") and arg not in flags:
            flags.add(arg)
        elif arg in ("--tz", "--year") and index + 1 < len(argv) and arg not in values:
            index += 1
            values[arg] = argv[index]
        elif arg and not arg.startswith("-"):
            paths.append(arg)
        else:
            raise InputError(USAGE)
        index += 1
    year_text = values.get("--year", "2026")
    if not paths or len(paths) > MAX_FILES or not (year_text.isdigit() and len(year_text) == 4 and 1970 <= int(year_text) <= 2100):
        raise InputError(USAGE)
    return Options(paths, values.get("--tz", "UTC"), int(year_text), "--system" in flags, "--json" in flags)


def kind_of(path: str) -> str:
    name = posixpath.basename(path)
    if name.endswith(".timer") or name.endswith(".service"):
        return "unit"
    if name.endswith(".cron") or name.startswith("crontab"):
        return "cron"
    raise InputError("unsupported file type %s (expected *.cron, crontab*, *.timer or *.service)" % path)


def run(opts: Options, read: Callable[[str], bytes]) -> List[Finding]:
    zones = dst.Zones(opts.year)
    zones.windows(opts.tz)
    kinds = [kind_of(path) for path in opts.paths]
    blobs: List[bytes] = []
    for path in opts.paths:
        data = read(path)
        if len(data) > MAX_BYTES:
            raise InputError("%s is over %d bytes" % (path, MAX_BYTES))
        blobs.append(data)
    present = {posixpath.basename(path) for path in opts.paths}
    found: List[Finding] = []
    for path, kind, data in zip(opts.paths, kinds, blobs):
        if kind == "cron":
            system = posixpath.basename(posixpath.dirname(path)) == "cron.d" or (posixpath.basename(path) == "crontab" and opts.system)
            part = cron.check_crontab(path, data, system, opts.tz, zones)
        else:
            part = units.check_unit(path, data, present, opts.tz, zones)
        found.extend(sorted(part, key=lambda finding: finding.line))
    return found


def render(findings: List[Finding], file_count: int, as_json: bool) -> str:
    counts = {sev: sum(1 for f in findings if f.severity == sev) for sev in SEVERITIES}
    if as_json:
        return json.dumps({"findings": [f._asdict() for f in findings], "summary": dict(counts, files=file_count)}, indent=2) + "\n"
    lines = ["%s:%d %s %s: %s" % (f.path, f.line, f.check, f.severity, f.message) for f in findings]
    lines.append("summary files=%d errors=%d warnings=%d infos=%d" % (file_count, counts["error"], counts["warning"], counts["info"]))
    return "\n".join(lines) + "\n"


def main(argv: List[str], out: TextIO, err: TextIO, loader: Optional[Callable[[str], bytes]] = None) -> int:
    """Return the exit code. `loader` maps a path to bytes; tests pass in-memory files."""
    try:
        opts = parse_args(argv)
        findings = run(opts, loader or read_file)
    except InputError as exc:
        err.write("error: %s\n" % exc)
        return 2
    out.write(render(findings, len(opts.paths), opts.as_json))
    return 1 if any(f.severity == "error" for f in findings) else 0


def main_cli() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    return main(sys.argv[1:], sys.stdout, sys.stderr)
