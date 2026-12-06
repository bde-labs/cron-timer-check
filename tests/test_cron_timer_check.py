import io
import json
import os
import sys
import unittest
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True

from cron_timer_check import cli  # noqa: E402

SAMPLES = os.path.join(ROOT, "samples")
CHICAGO = ["--tz", "America/Chicago", "--year", "2026"]


def lint(files: Dict[str, str], args: Optional[List[str]] = None) -> Tuple[int, str, str]:
    """Run the CLI in-process on in-memory files; nothing is read from or written to disk."""
    blobs = {name: text.encode("utf-8") for name, text in files.items()}
    out, err = io.StringIO(), io.StringIO()
    code = cli.main((args or []) + list(files), out, err, lambda path: blobs[path])
    return code, out.getvalue(), err.getvalue()


def ids(out: str) -> List[str]:
    """Each finding as `path:line check severity`."""
    return [" ".join(line.split(" ", 3)[:3]).rstrip(":") for line in out.splitlines() if not line.startswith("summary ")]


def cron(*lines: str) -> Dict[str, str]:
    return {"t.cron": "\n".join(lines) + "\n"}


def service(*lines: str) -> Dict[str, str]:
    return {"t.service": "\n".join(("[Service]",) + lines) + "\n"}


class CronTimerCheckTest(unittest.TestCase):
    def test_clean_crontab_exits_0(self) -> None:
        code, out, err = lint(cron("# comment", "MAILTO=ops", "15 6 * * 1-5 /opt/acme/bin/job", "@daily /opt/acme/bin/daily", "0 */6 * * * x", "5 4 * jan,feb mon-fri y"))
        self.assertEqual((code, ids(out), err), (0, [], ""))
        self.assertEqual(out, "summary files=1 errors=0 warnings=0 infos=0\n")

    def test_day_or_for_both_day_fields(self) -> None:
        code, out, _ = lint(cron("30 4 1,15 * 5 /bin/x", "30 4 1,15 * * /bin/x", "30 4 * * 5 /bin/x"))
        self.assertEqual((code, ids(out)), (0, ["t.cron:1 day-or warning"]))
        self.assertIn("runs at 04:30 on the 1st and 15th and also every Friday", out)

    def test_day_star_quirk(self) -> None:
        _, out, _ = lint(cron("0 0 */2 * sun /bin/x", "0 0 */2 * * /bin/x", "0 0 */2 * */3 /bin/x"))
        self.assertEqual(ids(out), ["t.cron:1 day-star-quirk info"])

    def test_uneven_step(self) -> None:
        _, out, _ = lint(cron("*/35 * * * * /bin/x", "0 */23 * * * /bin/x", "*/15 */6 * * * /bin/x"))
        self.assertEqual(ids(out), ["t.cron:1 uneven-step warning", "t.cron:2 uneven-step warning"])

    def test_out_of_range_and_bad_fields_exit_1(self) -> None:
        code, out, _ = lint(cron("61 * * * * /bin/x", "0 24 * * * /bin/x", "5-1 * * * * /bin/x", "0 0 0 * * /bin/x", "*/0 * * * * /bin/x", "*/60 * * * * /bin/x", "1,,2 * * * * /bin/x", "0 0 * foo * /bin/x"))
        self.assertEqual(code, 1)
        self.assertEqual(ids(out), ["t.cron:%d cron-fields error" % n for n in range(1, 9)])
        self.assertIn("value 61 is outside 0-59", out)
        self.assertIn("reversed range 5-1", out)

    def test_missing_fields_and_nicknames(self) -> None:
        code, out, _ = lint(cron("1 2 3 4", "@bogus /bin/x", "@reboot /bin/x", "@daily"))
        self.assertEqual(code, 1)
        self.assertEqual(ids(out), ["t.cron:1 cron-fields error", "t.cron:2 cron-fields error", "t.cron:4 cron-fields error"])

    def test_file_without_final_newline_exits_1(self) -> None:
        code, out, _ = lint({"t.cron": "0 1 * * * /bin/x\n0 2 * * * /bin/y"})
        self.assertEqual((code, ids(out)), (1, ["t.cron:2 no-final-newline error"]))
        self.assertEqual(lint({"t.cron": "0 1 * * * /bin/x\n# note"})[0], 0)

    def test_unescaped_percent_warns_and_an_escaped_one_does_not(self) -> None:
        _, out, _ = lint(cron("0 1 * * * date +%Y", "0 1 * * * date +\\%Y", "0 1 * * * a%b%c"))
        self.assertEqual(ids(out), ["t.cron:1 cron-percent warning", "t.cron:3 cron-percent warning"])
        self.assertIn("runs `date +` and sends `Y` to it as standard input", out)
        self.assertIn("sends `b<newline>c`", out)

    def test_dst_skip_and_repeat_in_chicago(self) -> None:
        code, out, _ = lint(cron("30 2 * * * /bin/x", "30 1 * * * /bin/x", "30 3 * * * /bin/x", "45 2 8 3 * /bin/x"), CHICAGO)
        self.assertEqual((code, ids(out)), (0, ["t.cron:1 dst-skip warning", "t.cron:2 dst-repeat warning", "t.cron:4 dst-skip warning"]))
        self.assertIn("02:30 does not exist on 2026-03-08 in America/Chicago", out)
        self.assertIn("01:30 happens twice on 2026-11-01 in America/Chicago", out)
        self.assertIn("crontab(5) says a skipped time never runs; cron(8) says it runs immediately", out)
        self.assertIn("crontab(5) says a repeated time runs twice; cron(8) says it is not run again", out)

    def test_cron_tz_utc_and_other_days_give_no_dst_finding(self) -> None:
        _, out, _ = lint(cron("CRON_TZ=UTC", "30 2 * * * /bin/x", "30 1 * * * /bin/x", "TZ=Etc/UTC", "30 2 * * * /bin/y"), CHICAGO)
        self.assertEqual(ids(out), [])
        _, out, _ = lint(cron("CRON_TZ=America/Chicago", "TZ=UTC", "30 2 * * * /bin/true"), CHICAGO)
        self.assertEqual(ids(out), ["t.cron:3 dst-skip warning"])
        self.assertIn("in America/Chicago", out)
        _, out, _ = lint(cron("TZ=UTC", "30 2 * * * /bin/true"), CHICAGO)
        self.assertEqual(ids(out), ["t.cron:2 dst-skip warning"])
        self.assertEqual(lint(cron("TZ=Nowhere/Land", "0 1 * * * /bin/x"), CHICAGO)[0], 0)
        _, out, _ = lint(cron("30 2 9 3 * /bin/x", "30 2 * 6 * /bin/x", "30 2 * * 1 /bin/x", "30 2 8 3 1 /bin/x"), CHICAGO)
        self.assertEqual(ids(out), ["t.cron:4 day-or warning", "t.cron:4 dst-skip warning"])
        _, out, _ = lint(cron("30 2 * * * /bin/x"), ["--tz", "UTC"])
        self.assertEqual(ids(out), [])

    def test_system_crontab_has_a_user_column(self) -> None:
        files = {"etc/cron.d/acme.cron": "0 1 * * * root /bin/x\n0 2 * * *\n", "crontab": "0 1 * * * root /bin/x\n"}
        code, out, _ = lint(files, ["--system"])
        self.assertEqual((code, ids(out)), (1, ["etc/cron.d/acme.cron:2 cron-fields error"]))
        self.assertIn("a user and a command", out)

    def test_timer_without_service_exits_1(self) -> None:
        timer = {"nightly.timer": "[Timer]\nOnCalendar=*-*-* 03:00\n"}
        code, out, _ = lint(timer)
        self.assertEqual((code, ids(out)), (1, ["nightly.timer:2 timer-unit error"]))
        self.assertEqual(lint(dict(timer, **{"x/nightly.service": "[Service]\nExecStart=/bin/x\n"}))[0], 0)
        self.assertEqual(lint({"nightly.timer": "[Timer]\nOnCalendar=daily\nUnit=other.service\n"})[0], 0)

    def test_calendar_and_for_a_weekday_and_a_day_of_month(self) -> None:
        files = {"a.timer": "[Timer]\nOnCalendar=Fri *-*-01,15 04:00\nOnCalendar=Mon..Fri *-*-* 04:00\nOnCalendar=*-*-01 04:00\nUnit=a.service\n"}
        code, out, _ = lint(files)
        self.assertEqual((code, ids(out)), (0, ["a.timer:2 calendar-and info"]))
        self.assertIn("systemd matches both (AND), while cron matches either (OR)", out)

    def test_systemd_dst_hours_use_the_zone_and_the_days(self) -> None:
        files = {"a.timer": "[Timer]\nUnit=a.service\nOnCalendar=*-*-* 02:30:00\nOnCalendar=*-*-* 01:30 UTC\nOnCalendar=Sun *-03-08 02:15\nOnCalendar=*-03-09 02:15\nOnCalendar=*-*-* 01:15\n"}
        _, out, _ = lint(files, CHICAGO)
        self.assertEqual(ids(out), ["a.timer:3 dst-skip warning", "a.timer:5 calendar-and info", "a.timer:5 dst-skip warning", "a.timer:7 dst-repeat warning"])
        self.assertIn("systemd issues 5595 and 8647", out)

    def test_specifier_warning_and_a_bad_specifier_error(self) -> None:
        code, out, _ = lint(service("ExecStart=/usr/bin/date +%Y-%m-%d"))
        self.assertEqual((code, ids(out)), (0, ["t.service:2 specifier warning"]))
        self.assertIn("`%Y` expands to the unit file directory, `%m` expands to the machine ID, `%d` expands to the credentials directory", out)
        code, out, _ = lint(service("ExecStart=/usr/bin/date +%F", "ExecStartPre=/bin/x %e %R 100%%", "ExecStart=/bin/y 50%"))
        self.assertEqual((code, ids(out)), (1, ["t.service:2 bad-specifier error", "t.service:3 bad-specifier error", "t.service:4 bad-specifier error"]))

    def test_shell_syntax_in_exec_lines(self) -> None:
        _, out, _ = lint(service("ExecStart=/usr/bin/foo > /tmp/x", "ExecStart=|/usr/bin/foo > /tmp/x", "ExecStart=/bin/sh -c 'a | b > c'", "ExecStart=/usr/bin/foo a;b", "ExecStartPre=-/usr/bin/foo && /bin/true"))
        self.assertEqual(ids(out), ["t.service:2 shell-syntax warning", "t.service:6 shell-syntax warning"])

    def test_exec_path_and_environment_file_rules(self) -> None:
        code, out, _ = lint(service("EnvironmentFile=$HOME/x.env", "EnvironmentFile=-/etc/x.env", "EnvironmentFile=/etc/y.env", "ExecStart=bin/tool", "ExecStart=tool", "ExecStart=@/usr/bin/real alias"))
        self.assertEqual(code, 1)
        self.assertEqual(ids(out), ["t.service:2 env-file error", "t.service:3 env-file info", "t.service:5 exec-path error"])
        code, out, _ = lint(service("EnvironmentFile=/etc/acme/$environment.env", "EnvironmentFile=-/etc/acme/$environment.env", "EnvironmentFile=", "EnvironmentFile=%E/acme.env"))
        self.assertEqual(code, 0)
        self.assertEqual(ids(out), ["t.service:2 env-file warning", "t.service:3 env-file warning", "t.service:3 env-file info"])
        code, out, _ = lint(service("EnvironmentFile=%n.env", "EnvironmentFile=-%i/foo.env", "EnvironmentFile=%%/etc/foo.env", "EnvironmentFile=%Z/foo.env"))
        self.assertEqual(code, 1)
        self.assertEqual(ids(out), ["t.service:2 env-file error", "t.service:3 env-file error", "t.service:3 env-file info", "t.service:4 env-file error", "t.service:5 env-file error"])
        code, out, _ = lint(service("ExecStart=%h/bin/tool", "ExecStart=%T/../bin/true", "ExecStartPre=-%E/acme/setup"))
        self.assertEqual(code, 0)
        self.assertEqual(ids(out), ["t.service:2 specifier warning", "t.service:3 specifier warning", "t.service:4 specifier warning"])
        code, out, _ = lint(service("ExecStart=%n/bin/tool", "ExecStart=%%/bin/tool"))
        self.assertEqual(code, 1)
        self.assertEqual(ids(out), ["t.service:2 specifier warning", "t.service:2 exec-path error", "t.service:3 exec-path error"])

    def test_line_continuation_skips_comment_lines(self) -> None:
        code, out, _ = lint(service("ExecStart=/usr/bin/echo \\", "# comment inside continuation", "; semicolon comment \\", "  %F"))
        self.assertEqual((code, ids(out)), (1, ["t.service:2 bad-specifier error"]))

    def test_ro_write_for_dynamic_user_and_protect_system(self) -> None:
        bad = ("DynamicUser=yes", "ExecStart=/usr/bin/w /var/lib/other/db")
        _, out, _ = lint(service(*bad))
        self.assertEqual(ids(out), ["t.service:3 ro-write warning"])
        for extra in ("StateDirectory=other", "ReadWritePaths=/var/lib/other"):
            self.assertEqual(ids(lint(service(*bad + (extra,)))[1]), [])
        self.assertEqual(ids(lint(service(*bad + ("CacheDirectory=other",)))[1]), ["t.service:3 ro-write warning"])
        self.assertEqual(ids(lint(service("ProtectSystem=strict", "ExecStart=/usr/bin/w --out=/etc/acme/x /tmp/y", "ReadWritePaths=-/etc/acme"))[1]), [])
        self.assertEqual(ids(lint(service("ProtectSystem=strict", "ExecStart=/usr/bin/w --out=/etc/acme/x"))[1]), ["t.service:3 ro-write warning"])
        self.assertEqual(ids(lint(service("ExecStart=/usr/bin/w /var/lib/other/db"))[1]), [])
        self.assertEqual(ids(lint(service("ProtectSystem=strict", "ReadWritePaths=/var/lib/acme", "ReadWritePaths=", "ExecStart=/usr/bin/touch /var/lib/acme/file"))[1]), ["t.service:5 ro-write warning"])
        self.assertEqual(ids(lint(service("DynamicUser=yes", "StateDirectory=acme", "StateDirectory=", "ExecStart=/usr/bin/touch /var/lib/acme/file"))[1]), ["t.service:5 ro-write warning"])
        self.assertEqual(ids(lint(service("ProtectSystem=strict", "StateDirectory=acme", "ReadWritePaths=", "ExecStart=/usr/bin/touch /var/lib/acme/file"))[1]), [])

    def test_unknown_time_zone_exits_2(self) -> None:
        for args in (["--tz", "Mars/Olympus"], ["--tz", "../etc/passwd"], ["--tz", "/UTC"]):
            self.assertEqual(lint(cron("0 1 * * * /bin/x"), args), (2, "", "error: unknown time zone %s\n" % args[1]))
        self.assertEqual(lint(cron("CRON_TZ=Nowhere/Land", "0 1 * * * /bin/x")), (2, "", "error: unknown time zone Nowhere/Land\n"))

    def test_bad_arguments_and_files_exit_2_with_empty_stdout(self) -> None:
        usage = "error: expected [--tz Area/City] [--year YYYY] [--system] [--json] PATH...\n"
        for argv in ([], ["--tz"], ["--year", "26", "a.cron"], ["--bogus", "a.cron"], ["--tz", "UTC", "--tz", "UTC", "a.cron"], ["--json", "--json", "a.cron"]):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(cli.main(argv, out, err, lambda path: b""), 2)
            self.assertEqual((out.getvalue(), err.getvalue()), ("", usage))
        self.assertEqual(lint({"notes.txt": "x"}), (2, "", "error: unsupported file type notes.txt (expected *.cron, crontab*, *.timer or *.service)\n"))
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.main(["missing/file.cron"], out, err), 2)
        self.assertEqual((out.getvalue(), err.getvalue()), ("", "error: cannot read missing/file.cron\n"))
        self.assertEqual(lint({"big.cron": "#" * 1048577})[0], 2)

    def test_json_output_lists_findings_and_a_summary(self) -> None:
        code, out, _ = lint(cron("61 * * * * x", "30 4 1,15 * 5 y"), ["--json"])
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(sorted(data), ["findings", "summary"])
        self.assertEqual([f["check"] for f in data["findings"]], ["cron-fields", "day-or"])
        self.assertEqual(sorted(data["findings"][0]), ["check", "line", "message", "path", "severity"])
        self.assertEqual(data["summary"], {"error": 1, "warning": 1, "info": 0, "files": 1})

    def test_committed_samples_give_the_documented_exit_codes(self) -> None:
        def sample(*names: str, tz: str = "America/Chicago") -> Tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            code = cli.main(["--tz", tz, "--year", "2026"] + [os.path.join(SAMPLES, name) for name in names], out, err)
            return code, out.getvalue(), err.getvalue()
        self.assertEqual(sample("clean.cron", "clean.timer", "clean.service")[0], 0)
        code, out, _ = sample("broken.cron", "orphan.timer", "broken.service")
        self.assertEqual(code, 1)
        found = {line.split(" ")[1] for line in out.splitlines() if ":" in line.split(" ")[0]}
        for check in ("day-or", "day-star-quirk", "uneven-step", "cron-fields", "cron-percent", "dst-skip", "dst-repeat", "timer-unit",
                      "calendar-and", "specifier", "bad-specifier", "shell-syntax", "exec-path", "env-file", "ro-write"):
            self.assertIn(check, found)
        self.assertEqual(sample("clean.cron", tz="Mars/Olympus")[::2], (2, "error: unknown time zone Mars/Olympus\n"))


if __name__ == "__main__":
    unittest.main()
