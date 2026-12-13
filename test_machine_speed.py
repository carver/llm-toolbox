"""machine-speed: the cron probe that mails when the host throttles the CPU, and the
status line. The tests run the tool as a process with the probe's time faked
(HEAVY_SPEED_PROBE, read under the PERF_PROMISES_DIR conftest gives each test), its
clock set (MACHINE_SPEED_NOW) and the mail sent to a fake script
(MACHINE_SPEED_SENDER) that writes each message to a file; no test sends mail."""

import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
TOOL = ROOT / "bin" / "machine-speed"
sys.path.insert(0, str(ROOT / "lib"))
import machinespeed

from conftest import linux_only

# Reads /proc/meminfo and /proc/stat; stays Linux-only by the user's choice.
pytestmark = linux_only("machine-speed")
ADDRESS = "me@example.com"
START = datetime(2026, 11, 26, 18, 0, tzinfo=UTC)
FAKE_SENDER = """\
import json, sys
from pathlib import Path
out = Path(sys.argv[0]).parent / "outbox"
out.mkdir(exist_ok=True)
args = sys.argv[1:]
with open(out.parent / "tries", "a") as tries:
    tries.write("x\\n")
if (out.parent / "fail").exists():
    print("Traceback (most recent call last):", file=sys.stderr)
    print("smtplib.SMTPAuthenticationError: (535, b'no for me@example.com')",
          file=sys.stderr)
    sys.exit(1)
body = Path(args[args.index("--body-file") + 1]).read_text()
n = len(list(out.iterdir()))
(out / f"{n:03}.json").write_text(json.dumps({"args": args, "body": body}))
print("Sent to me@example.com.")
"""


@pytest.fixture
def faked_machine(tmp_path):
    """machine-speed with its probe, clock and mail faked, as (run, mails, fail):
    run(cmd, minutes, factor) runs machine-speed at START plus minutes, its probe at
    factor times the usual speed; mails() lists the messages sent; fail(True) makes
    the sender fail; run.tries() counts its runs, failed ones included."""
    sender = tmp_path / "mail" / "send.py"
    sender.parent.mkdir()
    sender.write_text(FAKE_SENDER)
    config = tmp_path / "gitconfig"
    config.write_text(f"[llm-toolbox]\n\tnewsEmail = {ADDRESS}\n")
    stat = tmp_path / "stat"
    stat.write_text(proc_stat(0, 0))
    probe = tmp_path / "probe"
    env = os.environ | {
        "MACHINE_SPEED_SENDER": str(sender),
        "GIT_CONFIG_GLOBAL": str(config),
        "HEAVY_SPEED_PROBE": str(probe),
        "HEAVY_STAT": str(stat),
    }
    usual()

    def run(command, minutes=0, factor=1.0, **extra):
        probe.write_text(f"{0.01 / factor}\n")
        when = START + timedelta(minutes=minutes)
        return subprocess.run(
            [str(TOOL), command],
            env=env | {"MACHINE_SPEED_NOW": when.isoformat()} | extra,
            capture_output=True,
            text=True,
            input="",
            timeout=60,
            check=False,
        )

    def mails():
        outbox = sender.parent / "outbox"
        if not outbox.exists():
            return []
        return [json.loads(p.read_text()) for p in sorted(outbox.iterdir())]

    def fail(on):
        flag = sender.parent / "fail"
        if on:
            flag.write_text("")
        else:
            flag.unlink(missing_ok=True)

    def tries():
        path = sender.parent / "tries"
        return len(path.read_text().splitlines()) if path.exists() else 0

    run.stat, run.env, run.config, run.tries = stat, env, config, tries
    return run, mails, fail


def proc_stat(busy, steal, idle=1000):
    """A /proc/stat whose every core has run busy ticks, steal of them stolen, and
    idled idle ticks."""
    lines = ["cpu  0 0 0 0 0 0 0 0"]
    lines += [
        f"cpu{cpu} {busy - steal} 0 0 {idle} 0 0 0 {steal}"
        for cpu in range(os.cpu_count())
    ]
    return "\n".join(lines) + "\n"


def usual():
    """20 probes of 10 ms on vCPU 0 under no load, a minute before START: the cron
    probe's usual speed."""
    seed(probe_line(0.01) * 20)


def probe_line(seconds):
    when = (START - timedelta(minutes=1)).isoformat(timespec="seconds")
    return f"{when}\t{seconds}\t{seconds}\t-\t0\t0\t0.00\tfake\t-\n"


def seed(*lines):
    path = machinespeed.speed_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines))


def state():
    return json.loads(machinespeed.alert_file().read_text())


def marks():
    lines = machinespeed.speed_file().read_text().splitlines()
    return [line.split("\t")[7] for line in lines]


def subject(mail):
    args = mail["args"]
    return args[args.index("--subject") + 1]


def probes(run, factors, start=0, every=5):
    """Run a probe every `every` minutes from `start`, one per factor: the last run."""
    for step, factor in enumerate(factors):
        done = run("probe", start + step * every, factor)
        assert done.returncode == 0, done.stderr
    return done


def test_three_slow_probes_in_a_row_mail_once(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.2, 0.2])
    assert mails() == []

    done = probes(run, [0.2], start=10)
    (mail,) = mails()
    assert subject(mail) == f"{socket.gethostname()}: machine at 0.20x its usual speed"
    assert mail["args"][mail["args"].index("--to") + 1] == ADDRESS
    assert mail["body"].count("0.20x") >= 3
    assert "the same load" in mail["body"]
    assert "normal lane" in mail["body"]  # heavy's queue
    assert "throttl" in mail["body"]
    assert ADDRESS not in done.stdout + done.stderr

    probes(run, [0.2, 0.1], start=15)
    assert len(mails()) == 1


def test_a_probe_that_changes_nothing_prints_nothing(faked_machine):
    run, mails, _ = faked_machine
    done = run("probe", 0, 1.0)
    assert (done.returncode, done.stdout, done.stderr) == (0, "", "")
    assert mails() == []


def test_slow_probes_spread_over_more_than_20_minutes_are_no_streak(faked_machine):
    run, mails, _ = faked_machine
    for minutes in (0, 5, 25):
        run("probe", minutes, 0.2)
    assert mails() == []


def test_a_probe_under_ordinary_speed_breaks_the_streak(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.2, 0.2, 0.3, 0.2, 0.2])
    assert mails() == []


def test_under_half_speed_alone_mails_nothing(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.4] * 5)
    assert mails() == []


def test_recovery_mails_once_after_a_slow_mail(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.2] * 3)
    probes(run, [0.6, 0.9], start=15)
    assert len(mails()) == 1
    probes(run, [1.0, 1.0], start=25)
    assert [subject(m) for m in mails()][1:] == [
        f"{socket.gethostname()}: machine back to 1.00x"
    ]
    assert "since" in mails()[1]["body"]


def test_a_slow_spell_whose_mail_never_went_gets_no_recovery_mail(faked_machine):
    run, mails, fail = faked_machine
    fail(True)
    probes(run, [0.2] * 3)
    fail(False)
    probes(run, [1.0] * 3, start=15)
    probes(run, [1.0] * 20, start=30)
    assert mails() == []


def test_a_new_slow_spell_mails_only_3_hours_after_the_last(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.2] * 3)  # slow mail at 10 min
    probes(run, [1.0] * 3, start=15)  # recovery mail
    probes(run, [0.2] * 3, start=60)  # slow again: too soon
    assert len(mails()) == 2
    probes(run, [0.2] * 3, start=165)  # 2 h 55 m after the first
    assert len(mails()) == 2
    probes(run, [0.2], start=190)  # 3 h after it
    assert len(mails()) == 3
    assert "at 0.20x" in subject(mails()[2])


def test_at_most_4_mails_a_day(faked_machine):
    run, mails, _ = faked_machine
    for hour in (0, 3, 6):
        probes(run, [0.2] * 3 + [1.0] * 3, start=hour * 60)
    assert len(mails()) == 4  # slow, back, slow, back; the third slow waits
    probes(run, [0.2] * 3, start=24 * 60 + 20)
    assert len(mails()) == 5


def test_a_failed_mail_is_retried_hourly_and_shown_on_the_line(faked_machine):
    run, mails, fail = faked_machine
    fail(True)
    done = probes(run, [0.2] * 3)
    assert "SMTPAuthenticationError" in done.stdout
    assert ADDRESS not in done.stdout + done.stderr
    line = run("line", 10)
    assert line.stdout == "cpu 0.2x slow (mail failed)\n"

    fail(False)
    probes(run, [0.2] * 11, start=15)  # 15 to 65 min: within the hour
    assert mails() == []
    probes(run, [0.2], start=70)
    assert len(mails()) == 1
    assert run("line", 70).stdout == "cpu 0.2x slow\n"


def test_a_failed_send_counts_toward_the_day_cap(faked_machine):
    """A send that fails may have delivered (a timeout after DATA, a disconnect
    from quit), so it counts as one of the day's 4."""
    run, _, fail = faked_machine
    fail(True)
    probes(run, [0.2] * 3)  # the first try, at 10 min
    probes(run, [0.2] * 5, start=70, every=60)  # retried at 70, 130 and 190 only
    assert run.tries() == 4
    probes(run, [0.2], start=24 * 60 + 15)  # a day after the first
    assert run.tries() == 5


def test_a_spell_that_ends_unsent_leaves_no_failure_behind(faked_machine):
    run, mails, fail = faked_machine
    fail(True)
    probes(run, [0.2] * 3)  # fails at 10 min
    fail(False)
    probes(run, [1.0] * 3, start=15)  # the spell ends, unsent
    assert run("line", 25).stdout == "cpu 1.0x\n"
    probes(run, [0.2] * 3, start=30)  # a new spell, within the hour
    assert [subject(m) for m in mails()] == [
        f"{socket.gethostname()}: machine at 0.20x its usual speed"
    ]


def test_with_no_recipient_the_mail_fails_and_says_so(faked_machine):
    run, mails, _ = faked_machine
    run.config.write_text("")
    done = probes(run, [0.2] * 3)
    assert "no recipient" in done.stdout
    assert mails() == []


def test_the_mail_names_the_steal_between_probes(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.2, 0.2])
    run.stat.write_text(proc_stat(500, 250, idle=1500))
    probes(run, [0.2], start=10)
    (mail,) = mails()
    assert "steal 25%" in mail["body"]  # 250 of 1000 more ticks a core


def owed_a_mail_at_unknown_speed(faked_machine, known):
    """A slow spell whose mail failed, then a probe an hour on whose speed is unknown
    (no usual time left to judge it by), with the earlier readings' speeds known or
    not: that probe's run."""
    run, _, fail = faked_machine
    fail(True)
    probes(run, [0.2, 0.2, 0.1])
    fail(False)
    seed()
    kept = state()
    kept["usual"] = {}
    if not known:
        kept["readings"] = [r | {"factor": None} for r in kept["readings"]]
    machinespeed.alert_file().write_text(json.dumps(kept))
    return run("probe", 75, 0.2)


def test_a_mail_owed_at_unknown_speed_gives_the_last_known_speed(faked_machine):
    done = owed_a_mail_at_unknown_speed(faked_machine, known=True)

    assert (done.returncode, done.stderr) == (0, "")
    assert state()["readings"][-1]["factor"] is None
    (mail,) = faked_machine[1]()  # the newest of 0.2, 0.2 and 0.1
    assert subject(mail) == f"{socket.gethostname()}: machine at 0.10x its usual speed"


def test_a_mail_owed_with_no_known_speed_says_so(faked_machine):
    done = owed_a_mail_at_unknown_speed(faked_machine, known=False)

    assert (done.returncode, done.stderr) == (0, "")
    (mail,) = faked_machine[1]()
    assert subject(mail) == f"{socket.gethostname()}: machine at ?x its usual speed"


def test_a_probe_that_cannot_run_exits_1(faked_machine):
    run, _, _ = faked_machine
    probe = Path(run.env["HEAVY_SPEED_PROBE"])
    probe.write_text("not a number\n")
    done = subprocess.run(
        [str(TOOL), "probe"],
        env=run.env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1
    assert len(done.stderr.splitlines()) == 1


def test_a_probe_keeps_each_loads_usual_time(faked_machine):
    run, _, _ = faked_machine
    probes(run, [1.0])
    assert state()["usual"] == {"0:0": 0.01}

    seed(probe_line(0.02) * 20)
    probes(run, [1.0], start=5)
    assert state()["usual"] == {"0:0": 0.02}


def test_a_usual_time_is_kept_when_its_probes_are_gone(faked_machine):
    run, _, _ = faked_machine
    probes(run, [1.0])
    seed(probe_line(0.02) * 18)  # 19 with the next probe's: one short of 20

    probes(run, [0.5], start=5)

    assert state()["usual"] == {"0:0": 0.01}
    assert state()["readings"][-1]["factor"] == 0.5


def test_a_slow_spell_keeps_the_usual_times_it_began_with(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.1, 0.1, 0.1])
    # Slow for so long that only slow probes are left, as the file's trim would
    # leave it: they are the speed now, not the usual one.
    seed(probe_line(0.1) * 20)

    probes(run, [0.1, 0.1, 0.1], start=15)

    assert state()["usual"] == {"0:0": 0.01}
    assert state()["readings"][-1]["factor"] == pytest.approx(0.1)
    assert [subject(mail).split(": ")[1] for mail in mails()] == [
        "machine at 0.10x its usual speed"
    ]
    done = probes(run, [1.0, 1.0, 1.0], start=30)
    assert "back to 1.00x" in done.stdout


def test_probes_during_a_slow_spell_are_marked(faked_machine):
    run, _, _ = faked_machine

    probes(run, [1.0])
    alert = machinespeed.alert_file()
    alert.write_text(json.dumps(state() | {"slow": True, "since": START.isoformat()}))
    probes(run, [1.0, 1.0, 1.0], start=5)

    # After the usual speed's 20 lines. The spell ends with its second probe, the
    # third in a row at the usual speed, so the one after it is none of the spell's.
    assert marks()[20:] == ["fake", "spell", "spell", "fake"]


def test_reset_takes_the_speed_from_now_on_as_usual(faked_machine):
    run, mails, _ = faked_machine
    probes(run, [0.1, 0.1, 0.1])

    done = run("reset", 15)

    assert (done.returncode, done.stderr) == (0, "")
    (said,) = done.stdout.splitlines()
    assert "20" in said
    after = state()
    assert (after["slow"], after["usual"], after["readings"]) == (False, {}, [])
    assert after["reset"] == (START + timedelta(minutes=15)).isoformat()
    # The probes from before it no longer count, so the speed is unknown: no spell.
    done = probes(run, [0.1, 0.1, 0.1], start=20)
    assert done.stdout == ""
    assert [r["factor"] for r in state()["readings"]] == [None, None, None]
    assert len(mails()) == 1


def test_reset_owes_no_mail(faked_machine):
    run, mails, fail = faked_machine
    fail(True)
    probes(run, [0.1, 0.1, 0.1])
    assert (state()["owed"], state()["failed"]) == ("slow", "SMTPAuthenticationError")
    fail(False)

    run("reset", 15)

    assert (state()["owed"], state()["failed"]) == (None, None)
    assert "(mail failed)" not in run("line", 15).stdout
    assert mails() == []


def test_reset_with_nowhere_to_keep_its_state_says_so(tmp_path):
    # A copy outside any git checkout, and no PERF_PROMISES_DIR.
    for folder in ("bin", "lib"):
        shutil.copytree(ROOT / folder, tmp_path / folder)
    env = {k: v for k, v in os.environ.items() if k != "PERF_PROMISES_DIR"}

    done = subprocess.run(
        [str(tmp_path / "bin" / "machine-speed"), "reset"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert (done.returncode, done.stdout) == (1, "")
    assert len(done.stderr.splitlines()) == 1


@pytest.mark.parametrize(
    ("command", "changed"),
    [("reset", lambda: "reset" in state()), ("probe", lambda: len(readings()) == 2)],
    ids=["reset", "probe"],
)
def test_one_run_at_a_time_changes_the_state(faked_machine, command, changed):
    run, _, _ = faked_machine
    probes(run, [1.0])
    alert = machinespeed.alert_file()
    lock = alert.with_name(f".{alert.name}.lock")
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)  # as a run that is mailing holds it
        waiting = subprocess.Popen([str(TOOL), command], env=run.env)
        try:
            deadline = time.monotonic() + 20
            while not opened(waiting.pid, lock):
                assert time.monotonic() < deadline, f"{command} never opened the lock"
                time.sleep(0.01)
            assert not changed()
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
            assert waiting.wait(timeout=20) == 0
    assert changed()


def readings():
    return state()["readings"]


def opened(pid, path):
    """Whether process pid holds path open."""
    try:
        fds = list(Path(f"/proc/{pid}/fd").iterdir())
    except OSError:
        return False
    return any(fd_target(fd) == str(path) for fd in fds)


def fd_target(fd):
    """Where fd points, or None once it has closed since it was listed."""
    try:
        return os.readlink(fd)
    except OSError:
        return None


def test_an_unknown_command_is_a_usage_error():
    done = subprocess.run(
        [str(TOOL), "rest"], capture_output=True, text=True, check=False
    )
    assert (done.returncode, done.stdout) == (2, "")
    assert "`probe`, `line` or `reset`" in done.stderr


def logged(factor, minutes_ago):
    when = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    stamp = when.isoformat(timespec="seconds")
    return f"{stamp}\t0.02\t0.02\t-\t0\t0\t2.00\tprobe\t{factor}\n"


def cron(*readings):
    """machine-speed's state with cron's probes, each (factor, minutes ago), the
    oldest first."""
    now = datetime.now(UTC)
    kept = [
        {"at": (now - timedelta(minutes=ago)).isoformat(), "factor": factor}
        for factor, ago in readings
    ]
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"readings": kept}))


def line(stdin='{"model": {"id": "x"}}'):
    return subprocess.run(
        [str(TOOL), "line"],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    ("factors", "shown"),
    [
        ([0.2, 0.93, 1.0], "cpu 0.9x"),
        ([1.0, 0.2, 0.93], "cpu 0.9x"),
        ([0.93, 1.0, 0.2], "cpu 0.9x"),  # one slow probe doesn't move it
        ([0.2, 0.2, 0.93], "cpu 0.2x slow"),
        ([0.1, 0.1, 0.1, 0.9, 0.9], "cpu 0.9x"),  # the last three, not all five
        ([1.0, 1.0, 1.0], "cpu 1.0x"),
        ([0.5, 0.5, 0.5], "cpu 0.5x"),
        ([0.49, 0.49, 0.49], "cpu 0.4x slow"),
    ],
)
def test_the_line_shows_the_median_of_crons_last_three_probes(factors, shown):
    cron(*((factor, 2 * (len(factors) - at)) for at, factor in enumerate(factors)))
    done = line()
    assert (done.returncode, done.stdout) == (0, shown + "\n")


@pytest.mark.parametrize(
    ("readings", "shown"),
    [
        ([(0.93, 1)], "cpu 0.9x"),
        ([(1.0, 6), (0.17, 1)], "cpu 0.1x slow"),  # of two, the lower
        ([(0.17, 6), (1.0, 1)], "cpu 0.1x slow"),
    ],
    ids=["one", "two, slow last", "two, slow first"],
)
def test_the_line_shows_what_it_has_of_fewer_than_three_probes(readings, shown):
    cron(*readings)
    assert line().stdout == shown + "\n"


def test_the_line_passes_over_probes_of_unknown_speed():
    cron((0.9, 12), (0.9, 9), (0.2, 6), (None, 3), (None, 1))
    assert line().stdout == "cpu 0.9x\n"


def test_the_line_passes_over_probes_older_than_15_minutes():
    cron((0.1, 17), (0.1, 16), (0.9, 1))
    assert line().stdout == "cpu 0.9x\n"


@pytest.mark.parametrize(
    ("seconds", "shown"), [(15 * 60, "cpu 0.9x"), (15 * 60 + 1, "cpu ?")]
)
def test_the_line_counts_a_probe_up_to_15_minutes_old_by_its_clock(seconds, shown):
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"readings": [{"at": START.isoformat(), "factor": 0.9}]})
    )
    clock = (START + timedelta(seconds=seconds)).isoformat()

    done = subprocess.run(
        [str(TOOL), "line"],
        env=os.environ | {"MACHINE_SPEED_NOW": clock},
        input="",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert done.stdout == shown + "\n"


def test_the_line_is_of_crons_probes_not_of_a_jobs():
    seed(logged("0.10", 2), logged("0.10", 1), logged("0.10", 0))
    cron((0.9, 1))
    assert line().stdout == "cpu 0.9x\n"


@pytest.mark.parametrize(
    "readings",
    [None, [], [(0.9, 16)], [(None, 1)]],
    ids=["no state", "no probes", "stale", "unknown"],
)
def test_the_line_is_a_question_mark_without_a_recent_known_speed(readings):
    seed(logged("0.90", 1))  # a job's probe, which the line doesn't read
    if readings is not None:
        cron(*readings)
    done = line()
    assert (done.returncode, done.stdout) == (0, "cpu ?\n")


@pytest.mark.parametrize(
    "text",
    [
        "{not json",
        "[1]",
        '{"readings": 5}',
        '{"readings": [5, {"factor": 0.9}, {"at": "soon", "factor": 0.9}]}',
        '{"readings": [{"at": "2026-11-26T18:00:00", "factor": 0.9}]}',
    ],
    ids=["torn", "a list", "no list", "no times", "no zone"],
)
def test_the_line_survives_a_broken_alert_file(text):
    machinespeed.alert_file().parent.mkdir(parents=True, exist_ok=True)
    machinespeed.alert_file().write_text(text)
    done = line(stdin="")
    assert (done.returncode, done.stdout) == (0, "cpu ?\n")


@pytest.mark.parametrize("broken", ["missing", "raises"])
def test_the_line_survives_a_broken_lib(tmp_path, broken):
    tool = tmp_path / "bin" / "machine-speed"
    tool.parent.mkdir()
    tool.write_text(TOOL.read_text())
    tool.chmod(0o755)
    if broken == "raises":
        (tmp_path / "lib").mkdir()
        for module in ("cores", "machinespeed"):
            (tmp_path / "lib" / f"{module}.py").write_text("raise ImportError\n")
    done = subprocess.run(
        [str(tool), "line"], input="", capture_output=True, text=True, check=False
    )
    assert (done.returncode, done.stdout) == (0, "cpu ?\n")


def test_help_is_the_docstring():
    done = subprocess.run(
        [str(TOOL), "-h"], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0
    assert "machine-speed probe" in done.stdout
    assert "machine-speed line" in done.stdout
    assert "machine-speed reset" in done.stdout


# The slow spell's warning in `heavy status`, `heavy waits` and the session start.

HEAVY = ROOT / "bin" / "heavy"
PERF_PROMISES = ROOT / "bin" / "perf-promises"


def spell(factor, minutes_ago, slow=True):
    """machine-speed's state as its cron leaves it: three probes 5 minutes apart, the
    newest `minutes_ago` minutes ago at `factor`, and a slow spell open or not."""
    newest = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    readings = [
        {"at": (newest - timedelta(minutes=5 * n)).isoformat(), "factor": factor}
        for n in (2, 1, 0)
    ]
    state = {"readings": readings, "slow": slow, "since": readings[0]["at"]}
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state))


def surfaces(tmp_path):
    """What `heavy status`, `heavy waits`, `heavy waits --json` and perf-promises'
    session start print, each as one text, stdout and stderr together."""
    env = os.environ | {"HEAVY_DIR": str(tmp_path / "heavy")}

    def run(tool, *args, stdin=""):
        done = subprocess.run(
            [str(tool), *args],
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            cwd=tmp_path,
        )
        assert done.returncode == 0, done.stderr
        return done

    hook = run(PERF_PROMISES, "--session-start", stdin=json.dumps({"cwd": "/"}))
    return {
        "status": run(HEAVY, "status"),
        "waits": run(HEAVY, "waits"),
        "waits --json": run(HEAVY, "waits", "--json"),
        "session start": hook,
    }


def test_a_slow_spell_is_one_loud_line_in_heavy_status_waits_and_session_start(
    tmp_path,
):
    spell(0.14, 2)

    shown = surfaces(tmp_path)

    warning = "WARNING: host CPU running 7x slower than usual (0.14x its usual speed"
    status = shown["status"].stdout.splitlines()
    assert status[0].startswith(warning), status
    assert status[0].endswith("check the host for throttling (PROCHOT)."), status
    for name in ("waits", "waits --json"):
        # On stderr, so that stdout stays waits' one line, or its JSON.
        assert shown[name].stderr.startswith(warning), shown[name].stderr
        assert warning not in shown[name].stdout, shown[name].stdout
    json.loads(shown["waits --json"].stdout)
    hook = json.loads(shown["session start"].stdout)
    assert hook["systemMessage"].startswith(warning), hook
    assert hook["hookSpecificOutput"]["additionalContext"].startswith(warning), hook


@pytest.mark.parametrize(
    "state",
    [(0.14, 21, True), (0.6, 1, False), None],
    ids=["cron stopped 21 minutes ago", "no spell open", "no state"],
)
def test_without_a_fresh_slow_spell_nothing_warns(tmp_path, state):
    if state is not None:
        spell(*state)

    shown = surfaces(tmp_path)

    for name, done in shown.items():
        assert "WARNING" not in done.stdout + done.stderr, name
    assert shown["session start"].stdout == ""


@pytest.mark.parametrize(
    ("factors", "warns"),
    [
        ([0.14, 0.2, 0.3], True),
        ([0.14, 0.2, 0.4], False),
        ([0.2, 0.2, None], True),
        ([0.2, 0.45, None], False),
    ],
    ids=["still slow", "recovering", "newest unknown", "recovering, newest unknown"],
)
def test_a_spell_warns_while_its_newest_known_factor_is_under_a_third(factors, warns):
    """A spell stays open until 3 probes at 0.5x or above, but by then the host runs
    at most 2x slower: the line would say `1x slower` through the recovery."""
    now = datetime.now(UTC)
    readings = [
        {"at": (now - timedelta(minutes=minutes)).isoformat(), "factor": factor}
        for minutes, factor in zip((10, 5, 0), factors, strict=True)
    ]
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"readings": readings, "slow": True, "since": readings[0]["at"]})
    )

    assert (machinespeed.slow_warning(now) is not None) == warns


def test_a_spell_whose_known_factors_are_stale_gives_no_warning():
    # Cron still runs, but its probes have failed for 21 minutes.
    now = datetime.now(UTC)
    readings = [
        {"at": (now - timedelta(minutes=minutes)).isoformat(), "factor": factor}
        for minutes, factor in ((26, 0.14), (21, 0.14), (1, None))
    ]
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"readings": readings, "slow": True, "since": readings[0]["at"]})
    )

    assert machinespeed.slow_warning(now) is None


@pytest.mark.parametrize("text", ["{not json", "[]", '{"slow": true}'])
def test_a_broken_state_gives_no_warning(text):
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    assert machinespeed.slow_warning() is None
