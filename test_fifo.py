"""lib/fifo.py's lock: a terminal's stop signals wait until its holder lets go of it,
and a waiter held up for FIFO_LOCK_SECONDS names the holder, saying when it's stopped.
Each test holds the lock in small helper processes it controls."""

import os
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest

from conftest import linux_only

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
import fifo
import procinfo

# Take the lock in each folder argv[1] names (os.pathsep between them), one inside the
# other, as argv[2], log it in argv[3], and hold them until the file <name>.release
# appears beside the log; "raw" as argv[4] takes a bare flock instead, as a fifo that
# leaves no record of its holder would. While it holds them, it creates <name>.pending
# beside the log once a terminal's stop signal waits, blocked, for it: no system shows
# another process's pending signals everywhere (macOS's ps prints 0), and macOS keeps
# one for a thread that blocks it, so only that thread sees it pending.
HELPER = f"""
import fcntl, os, signal, sys, time
from contextlib import ExitStack
from pathlib import Path
sys.path.insert(0, {str(ROOT / "lib")!r})
import fifo

folders = [Path(part) for part in sys.argv[1].split(os.pathsep)]
name, log = sys.argv[2], Path(sys.argv[3])
release = log.parent / f"{{name}}.release"


def hold():
    with log.open("a") as out:
        out.write(f"{{name}} got\\n")
    while not release.exists():
        if signal.sigpending() & fifo.TERMINAL_STOPS:
            (log.parent / f"{{name}}.pending").touch()
        time.sleep(0.01)
    with log.open("a") as out:
        out.write(f"{{name}} releasing\\n")


if sys.argv[4:] == ["raw"]:
    with (folders[0] / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        hold()
else:
    with ExitStack() as stack:
        for folder in folders:
            stack.enter_context(fifo.locked(folder))
        hold()
time.sleep(60)  # stays alive, so the test can see it stopped after letting go
"""


@pytest.fixture
def helpers(tmp_path):
    """Start a helper that takes the lock in each of folders, one inside the other
    (by default the test's queue folder alone); every one is killed at the end,
    stopped or not. Each starts its own process group in the test's session, since a
    terminal's stop signal sent to an orphaned process group is dropped."""
    queue = tmp_path / "queue"
    queue.mkdir()
    log = tmp_path / "log"
    procs = []

    def start(name, folders=(queue,), env=None, raw=False):
        err = tmp_path / f"{name}.err"
        where = os.pathsep.join(map(str, folders))
        proc = subprocess.Popen(
            [sys.executable, "-c", HELPER, where, name, str(log)]
            + (["raw"] if raw else []),
            env=os.environ | (env or {}),
            stderr=err.open("w"),
            process_group=0,
        )
        procs.append(proc)
        return proc, err

    yield queue, log, start
    for proc in procs:
        proc.kill()
        proc.wait()


def wait_until(condition, what, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


def lines(path):
    return path.read_text().splitlines() if path.exists() else []


def stopped(pid):
    """Whether the process is stopped, read through lib/procinfo.py."""
    return procinfo.status(pid).state == procinfo.STOPPED


def pending(tmp_path, name):
    """Whether a terminal's stop signal waits, blocked, for helper name (HELPER)."""
    return (tmp_path / f"{name}.pending").exists()


def record(folder, pid, host=None):
    """Write the lock's holder record for process pid, as on host (this one by
    default)."""
    since = datetime.now().astimezone().isoformat(timespec="seconds")
    holder = holder_of(pid, fifo.started(pid), since, host)
    (folder / ".lock.holder").write_text(holder.line())


def test_a_waiter_names_a_stopped_holder_once_and_waits_for_it(tmp_path, helpers):
    folder, log, start = helpers
    holder, _ = start("holder")
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    os.kill(holder.pid, signal.SIGSTOP)  # SIGSTOP: the stuck holder is the scenario
    wait_until(lambda: stopped(holder.pid), "the holder to stop")
    for name in ("first", "second"):
        (tmp_path / f"{name}.release").touch()
    _, first_err = start("first", env={"FIFO_LOCK_SECONDS": "0.1"})
    named = f"PID {holder.pid}"
    wait_until(lambda: named in first_err.read_text(), "the waiter to name the holder")
    # A second waiter, which looks four times as seldom, names it too; by then the
    # first has looked again a few times.
    _, second_err = start("second", env={"FIFO_LOCK_SECONDS": "0.4"})
    wait_until(lambda: named in second_err.read_text(), "the second waiter's line")

    (tmp_path / "holder.release").touch()
    os.kill(holder.pid, signal.SIGCONT)
    wait_until(lambda: len(lines(log)) == 6, "both waiters to take the lock in turn")

    # Either waiter may hold the lock a moment while the other looks: count the
    # holder's lines alone.
    said = [line for line in lines(first_err) if named in line]
    assert len(said) == 1, said
    assert "stopped" in said[0], said
    assert f"kill -CONT {holder.pid}" in said[0], said
    assert str(folder) in said[0], said
    assert lines(log)[:2] == ["holder got", "holder releasing"]


def test_a_waiter_names_a_running_holder_without_calling_it_stopped(tmp_path, helpers):
    _, log, start = helpers
    holder, _ = start("holder")
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    (tmp_path / "waiter.release").touch()
    _, err = start("waiter", env={"FIFO_LOCK_SECONDS": "0.1"})
    # Well inside the 5 s a waiter that ignored FIFO_LOCK_SECONDS would take.
    wait_until(
        lambda: f"PID {holder.pid}" in err.read_text(), "the holder's line", seconds=4
    )
    (tmp_path / "holder.release").touch()
    wait_until(lambda: "waiter got" in lines(log), "the waiter to take the lock")

    said = err.read_text()
    assert "stopped" not in said, said
    assert "kill -CONT" not in said, said


@pytest.mark.parametrize("left", ["nothing", "a dead holder's record", "a folder"])
def test_a_waiter_behind_a_holder_that_left_no_record_says_so(tmp_path, helpers, left):
    queue, log, start = helpers
    if left == "a dead holder's record":  # one killed while it held the lock
        dead = subprocess.Popen(["sleep", "60"])
        record(queue, dead.pid)
        dead.kill()
        dead.wait()
    elif left == "a folder":  # a record it can't read
        (queue / ".lock.holder").mkdir()
    start("holder", raw=True)
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    (tmp_path / "waiter.release").touch()
    _, err = start("waiter", env={"FIFO_LOCK_SECONDS": "0.1"})
    wait_until(lambda: "no record" in err.read_text(), "the waiter to say so")
    (tmp_path / "holder.release").touch()
    wait_until(lambda: "waiter got" in lines(log), "the waiter to take the lock")

    assert len(lines(err)) == 1, err.read_text()


def test_a_holder_on_another_host_is_named_with_it_and_never_called_stopped(
    tmp_path, helpers
):
    queue, log, start = helpers
    holder, _ = start("holder", raw=True)
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    # A PID here that is stopped tells nothing about one on another host.
    os.kill(holder.pid, signal.SIGSTOP)  # SIGSTOP: a helper, stopped holding the lock
    wait_until(lambda: stopped(holder.pid), "the holder to stop")
    record(queue, holder.pid, host="far-away")
    (tmp_path / "waiter.release").touch()
    _, err = start("waiter", env={"FIFO_LOCK_SECONDS": "0.1"})
    wait_until(lambda: "far-away" in err.read_text(), "the waiter to name the holder")
    (tmp_path / "holder.release").touch()
    os.kill(holder.pid, signal.SIGCONT)
    wait_until(lambda: "waiter got" in lines(log), "the waiter to take the lock")

    said = err.read_text()
    assert f"PID {holder.pid} on far-away" in said, said
    assert "stopped" not in said, said


def test_a_terminal_stop_inside_the_lock_waits_for_its_release(tmp_path, helpers):
    _, log, start = helpers
    holder, _ = start("holder")
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    os.kill(holder.pid, signal.SIGTSTP)
    wait_until(
        lambda: stopped(holder.pid) or pending(tmp_path, "holder"),
        "the stop to land",
    )
    assert not stopped(holder.pid), "stopped while it held the lock"

    (tmp_path / "holder.release").touch()
    (tmp_path / "next.release").touch()
    start("next")
    wait_until(lambda: "next got" in lines(log), "another process to take the lock")
    wait_until(lambda: stopped(holder.pid), "the holder to stop once it let go")


def test_a_terminal_stop_waits_while_an_outer_lock_is_held_too(tmp_path, helpers):
    queue, log, start = helpers
    lane = queue / "lane"  # as heavy takes its queue's lock, then a lane's inside it
    lane.mkdir()
    start("lane", folders=[lane])
    wait_until(lambda: "lane got" in lines(log), "the lane's lock to be held")
    both, err = start("both", folders=[queue, lane], env={"FIFO_LOCK_SECONDS": "0.1"})
    # Holding the outer lock, it waits for the lane's, napping between tries.
    wait_until(lambda: "waiting" in err.read_text(), "it to wait for the lane's lock")
    os.kill(both.pid, signal.SIGTSTP)
    # A stop the nap let through would stop it at once, before it takes the lane's.
    (tmp_path / "lane.release").touch()
    wait_until(
        lambda: stopped(both.pid) or pending(tmp_path, "both"),
        "the stop to land",
    )
    assert not stopped(both.pid), "stopped while it held the outer lock"

    (tmp_path / "both.release").touch()
    (tmp_path / "next.release").touch()
    wait_until(lambda: "both releasing" in lines(log), "it to take both locks")
    start("next")
    wait_until(lambda: "next got" in lines(log), "another process to take the outer")
    wait_until(lambda: stopped(both.pid), "it to stop once it let go of both")


def test_heavy_names_a_stopped_holder_of_its_queues_lock_and_runs_after_it(
    tmp_path, helpers
):
    _, log, start = helpers
    queue = Path(os.environ["HEAVY_DIR"])  # each test's own (conftest.py)
    queue.mkdir(parents=True, exist_ok=True)
    holder, _ = start("holder", folders=[queue])
    wait_until(lambda: "holder got" in lines(log), "the holder to take the lock")
    os.kill(holder.pid, signal.SIGSTOP)  # SIGSTOP: the stuck holder is the scenario
    wait_until(lambda: stopped(holder.pid), "the holder to stop")
    err = tmp_path / "heavy.err"
    job = subprocess.Popen(
        [str(ROOT / "bin" / "heavy"), "--", "sh", "-c", f'echo "heavy ran" >> "{log}"'],
        env=os.environ | {"FIFO_LOCK_SECONDS": "0.1"},
        stdout=subprocess.DEVNULL,
        stderr=err.open("w"),
        cwd=tmp_path,
    )
    try:
        named = f"kill -CONT {holder.pid}"
        wait_until(lambda: named in err.read_text(), "heavy to name the holder")
        (tmp_path / "holder.release").touch()
        os.kill(holder.pid, signal.SIGCONT)
        status = job.wait(timeout=30)
    finally:
        if job.poll() is None:
            job.kill()
            job.wait()

    said = [line for line in lines(err) if f"PID {holder.pid}" in line]
    assert status == 0, err.read_text()
    assert len(said) == 1 and said[0].startswith("heavy: "), said
    assert lines(log) == ["holder got", "holder releasing", "heavy ran"]


@pytest.fixture
def sleeper():
    """A live process, a child of the test's, killed when the test ends."""
    proc = subprocess.Popen(["sleep", "60"])
    yield proc
    proc.kill()
    proc.wait()


def holder_of(pid, start, since="2026-12-13T00:00:00+00:00", host=None):
    """Another session's holder naming process pid with start, on host (this one by
    default)."""
    return fifo.Holder("s-other", since, host or socket.gethostname(), str(pid), start)


def test_a_running_process_has_a_one_word_start_and_its_holder_stays(sleeper):
    start = fifo.started(sleeper.pid)

    assert start and start.split() == [start], start
    assert not fifo.stopped(sleeper.pid)
    assert not holder_of(sleeper.pid, start).gone()


def test_a_stopped_process_reads_stopped_and_its_holder_stays(sleeper):
    start = fifo.started(sleeper.pid)
    os.kill(sleeper.pid, signal.SIGSTOP)  # SIGSTOP: the stopped state is what's tested
    wait_until(lambda: fifo.stopped(sleeper.pid), "the process to stop")

    assert fifo.started(sleeper.pid) == start
    assert not holder_of(sleeper.pid, start).gone()


def test_an_ended_process_has_no_start_and_its_holder_is_gone_reaped_or_not(sleeper):
    holder = holder_of(sleeper.pid, fifo.started(sleeper.pid))
    sleeper.kill()
    # Not reaped yet: a zombie, which has ended though its pid is still taken.
    wait_until(lambda: fifo.started(sleeper.pid) is None, "the process to end")
    assert holder.gone()
    assert not fifo.stopped(sleeper.pid)
    sleeper.wait()

    assert fifo.started(sleeper.pid) is None
    assert holder.gone()
    assert not fifo.stopped(sleeper.pid)


def test_a_holder_whose_pid_names_a_process_started_at_another_time_is_gone(sleeper):
    """As when the holder ended and a new process took its pid."""
    earlier = str(int(fifo.started(sleeper.pid)) - 1)

    assert holder_of(sleeper.pid, earlier).gone()


@pytest.mark.parametrize(
    "failure",
    [procinfo.Unknown("ps failed"), PermissionError(1, "hidden")],
    ids=["unknown", "hidden"],
)
def test_a_holder_whose_process_cant_be_read_is_never_gone(
    sleeper, monkeypatch, failure
):
    """Fail closed: a live holder called gone lets two jobs into one lane, or two
    landings into one main tree. Its start differs, so a read would call it gone."""
    earlier = str(int(fifo.started(sleeper.pid)) - 1)

    def unreadable(pid):
        raise failure

    monkeypatch.setattr(procinfo, "status", unreadable)

    assert fifo.started(sleeper.pid) == ""
    assert not holder_of(sleeper.pid, earlier).gone()
    assert not fifo.stopped(sleeper.pid)


def other_digits(number):
    """number in Arabic-Indic digits, which str.isdigit takes and int reads."""
    return str(number).translate(str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩"))


def test_a_pid_not_written_as_plain_decimal_names_no_process(sleeper):
    """What fifo read for such a holder line before procinfo: /proc has no folder by
    that name, so no such process. A corrupt line must not read as another process,
    nor raise in a waiter's look at its holder."""
    start = fifo.started(sleeper.pid)

    for pid in ("abc", other_digits(sleeper.pid), f"0{sleeper.pid}", "-1"):
        assert fifo.started(pid) is None, pid
        assert not fifo.stopped(pid), pid
    assert holder_of(other_digits(sleeper.pid), start).gone()


def test_taking_the_lock_again_reads_the_takers_own_start_once(tmp_path):
    """Its start can't change, and on macOS each read is a ps, run inside the lock."""
    script = (
        f"import sys; sys.path.insert(0, {str(ROOT / 'lib')!r})\n"
        "import pathlib, fifo, procinfo\n"
        "calls, status = [], procinfo.status\n"
        "procinfo.status = lambda pid: calls.append(pid) or status(pid)\n"
        "for _ in range(5):\n"
        f"    with fifo.locked(pathlib.Path({str(tmp_path)!r})):\n"
        "        pass\n"
        "print(len(calls))\n"
    )
    counted = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        check=True,
    )

    assert counted.stdout.strip() == "1", counted


def test_a_slot_whose_holder_let_go_during_the_check_reads_free(tmp_path):
    """The check may take a while (a ps on macOS), and the holder may let go
    meanwhile: the slot is free then, not an error."""
    slot = tmp_path / "slot"
    slot.write_text("s-old 2026-12-13T00:00:00+00:00 host=h pid=1 start=1\n")

    def let_go_then_stale(holder):
        fifo.release(slot, slot.read_text())
        return True

    assert fifo.slot_text(slot, tmp_path, stale=let_go_then_stale) is None


def test_a_slot_taken_anew_during_the_check_keeps_its_new_holder(tmp_path):
    """The old holder lets go and another takes the slot while the old one's check
    runs: the new holder's slot stays, or two jobs would share one lane."""
    slot = tmp_path / "slot"
    old = "s-old 2026-12-13T00:00:00+00:00 host=h pid=1 start=1\n"
    new = "s-new 2026-12-13T00:00:01+00:00 host=h pid=2 start=2\n"
    slot.write_text(old)

    def handed_over_then_stale(holder):
        fifo.release(slot, old)
        assert fifo.take(slot, new, tmp_path)
        return holder.session == "s-old"

    assert fifo.slot_text(slot, tmp_path, stale=handed_over_then_stale) == new
    assert slot.read_text() == new


@pytest.fixture
def own_start_unread(monkeypatch):
    """No start of this process read yet, whatever an earlier test cached."""
    monkeypatch.setattr(fifo, "OWN_START", (None, None))


def failing_reads(monkeypatch, failures):
    """Make procinfo.status fail `failures` times, then read for real; the list of
    pids it was asked about."""
    asked, real = [], procinfo.status

    def status(pid):
        asked.append(pid)
        if len(asked) <= failures:
            raise procinfo.Unknown("ps failed")
        return real(pid)

    monkeypatch.setattr(procinfo, "status", status)
    return asked


def test_a_holder_whose_own_start_failed_once_reads_it_again(
    monkeypatch, own_start_unread
):
    asked = failing_reads(monkeypatch, 1)

    mine = fifo.Holder.mine()

    assert asked == [os.getpid(), os.getpid()]
    assert mine.start and mine.start == procinfo.status(os.getpid()).start


def test_a_process_that_cant_read_its_own_start_twice_writes_no_holder_line(
    monkeypatch, own_start_unread
):
    """A line without a start reads as gone to every other process."""
    failing_reads(monkeypatch, 2)

    with pytest.raises(procinfo.Unknown):
        fifo.Holder.mine()


@linux_only("the clock-tick start is /proc's")
def test_on_linux_a_holders_start_is_its_own_stat_field_22(own_start_unread):
    """Linux reads its own /proc/PID/stat, which can't fail, and the line keeps the
    clock ticks it held before macOS's start, so old and new entries compare equal."""
    stat = Path(f"/proc/{os.getpid()}/stat").read_text()

    assert fifo.Holder.mine().start == stat.rpartition(")")[2].split()[19]


# The child runs no thread's code: it reads, writes a pipe and exits at once.
@pytest.mark.filterwarnings("ignore:This process .* is multi-threaded")
def test_a_forked_child_reads_its_own_start_not_its_parents(monkeypatch):
    """The child may hold a pid its parent's parent had, after that one ended: the
    start cached for that pid is not the child's. The child here poses as holding
    its parent's pid, and its status says another start."""
    parents = fifo.own_start()
    reader, writer = os.pipe()
    child = os.fork()
    if child == 0:
        try:
            os.close(reader)
            parent = os.getppid()
            monkeypatch.setattr(os, "getpid", lambda: parent)
            monkeypatch.setattr(
                procinfo,
                "status",
                lambda pid: procinfo.Status(1, 1, procinfo.RUNNING, "child-start", 0),
            )
            os.write(writer, fifo.own_start().encode())
        finally:
            os._exit(0)
    os.close(writer)
    with os.fdopen(reader) as said:
        child_start = said.read()
    os.waitpid(child, 0)

    assert parents != "child-start"
    assert child_start == "child-start"


def test_a_holder_line_reads_back_as_the_same_live_holder():
    mine = fifo.Holder.mine()
    parsed = fifo.Holder.parse(mine.line())

    assert parsed == mine
    assert parsed.start == fifo.started(os.getpid())
    assert not parsed.gone()


def test_a_front_entry_goes_ahead_of_ordinary_ones_after_earlier_front_ones(tmp_path):
    folder = tmp_path / "queue"
    me = fifo.Holder.mine()
    first = fifo.join(folder, me)
    fifo.join(folder, me)
    front = fifo.join(folder, me, front=True)
    later_front = fifo.join(folder, me, front=True)

    assert fifo.ahead(folder, front) == []
    assert [path for path, _ in fifo.ahead(folder, later_front)] == [front]
    assert [path for path, _ in fifo.ahead(folder, first)] == [front, later_front]


# A waiter's first line, as join writes it for a process that is running: this one.
WHOLE = fifo.Holder.mine().line().encode()


@pytest.mark.parametrize(
    "left",
    [
        b"",
        WHOLE[: WHOLE.index(b" host=") + 6],
        WHOLE[: WHOLE.index(b" pid=") + 5],
        # Cut inside the PID, where what is left names a process that is running.
        WHOLE[: WHOLE.index(b" pid=") + 6],
        WHOLE[: WHOLE.index(b" start=")],
        WHOLE[:-1],
        b"\x00" * 40,
        b"\xff\xfe not text \xff\n",
    ],
    ids=[
        "empty",
        "no host",
        "no pid",
        "part of a pid",
        "no start",
        "no newline",
        "NULs",
        "not UTF-8",
    ],
)
def test_an_entry_a_crash_left_cut_short_is_cleared(tmp_path, left):
    """join writes an entry whole, so one whose first line isn't whole is what a
    crash left of it: nobody waits there, and it holds nobody up."""
    folder = tmp_path / "queue"
    folder.mkdir()
    leftover = folder / f"{1:020d}-1795595"
    leftover.write_bytes(left)
    mine = fifo.join(folder, fifo.Holder.mine())

    assert fifo.ahead(folder, mine) == []
    assert not leftover.exists()


def test_a_whole_entry_of_a_running_process_keeps_its_place(tmp_path):
    folder = tmp_path / "queue"
    first = fifo.join(folder, fifo.Holder.mine(), "cwd=/x\n")
    mine = fifo.join(folder, fifo.Holder.mine())

    assert [path for path, _ in fifo.ahead(folder, mine)] == [first]
