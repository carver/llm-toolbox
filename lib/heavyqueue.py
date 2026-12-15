"""heavy's queue, shared by bin/heavy and agent-commit-gate: two lanes on this VM, each
running one CPU-heavy job at a time at full priority (its holder), first come first
served, once the cores the job would use are quiet; and beside it, when there's room,
one more at nice 10 (its sharer). Where jobs can't be pinned (cores.pinnable), a job
runs on any core, so the busy time of a job's cores is read as the whole machine's
(watched_cores), whether a lane's job may start counts the machine's idle cores
against the lane's (lane_busy), and an `--alone` job runs with no other heavy job
(alone_keeps_all).

A long job (`--long`) gets the last quarter of the cores; while one runs or waits, a
normal job gets the rest, and otherwise all of them. With fewer than 4 cores there is
no quarter to give, and a long job takes the normal lane. A lane's head starts as its
holder once its cores have stayed under half busy at every sample for
HEAVY_QUIET_SECONDS, or at the first sample when it arrived to a free lane with nobody
waiting.

A `--few-seconds` job, seconds of work, runs at once outside the queue, taking no slot,
at nice SHARE_NICE, when its lane's cores have averaged under HEAVY_QUICK_BUSY busy for
HEAVY_QUICK_SECONDS and SHARE_MEMORY is free (Lull); otherwise it joins the queue's
front, keeps watching, and starts at its first quiet sample once it heads the lane.
It may run HEAVY_QUICK_MAX seconds, at most QUICK_MOST (quick_limit); its runner
stops it past that (bin/heavy, agent-commit-gate), with stop_group, and its record
says so (Job.overran).

A waiter that asks to (`--share`) starts beside the holder, as its lane's sharer,
when the share slot is free, the holder doesn't run `--alone`, 4 GiB of memory are
free, and either both jobs' history says the waiter's usual cores fit in 75% of the
holder's cores beside the holder's load, or the holder's cores have averaged under 30%
busy for HEAVY_SHARE_SECONDS; where jobs aren't pinned, the machine's cores stand in
for the holder's. The first waiter in line that may share does: a waiter
that may steps aside for each one ahead of it that asked to share and fits too, by its
own samples and their history, for SHARE_PATIENCE seconds times its place among them,
so the order holds however late each one's polls come. A sharer runs on the holder's
cores, at nice 10 and first in line for the OOM killer, with CARGO_BUILD_JOBS capped
at the cores the holder leaves.

Each lane is a lib/fifo.py queue in HEAVY_DIR/<lane>/, its holder's slot the file
`slot` there and its sharer's `share`. A job's cores are decided, and its slot taken,
under one lock for both lanes, so a long and a normal job starting together never
share cores.

It reads HEAVY_DIR, HEAVY_SHARED_DIR (the tests' stand-in for /tmp/heavy, the shared
queue), HEAVY_QUIET_SECONDS, HEAVY_POLL (seconds per sample), HEAVY_SHARE_SECONDS,
HEAVY_STALL_SECONDS (before the PR hint), HEAVY_GRACE (stop_group's wait between SIGTERM
and SIGKILL, and for a group that answers EPERM to end), HEAVY_QUICK_SECONDS,
HEAVY_QUICK_BUSY, HEAVY_ALONE_OUTSIDE, HEAVY_ALONE_REPORT, HEAVY_BUSY (the tests'
stand-in for measuring), HEAVY_MEMINFO, HEAVY_VMSTAT, HEAVY_STAT and HEAVY_SCCACHE_CPU
(the tests' stand-ins for /proc/meminfo, /proc/vmstat, /proc/stat and sccache's CPU
time), as bin/heavy's -h describes them; HEAVY_SLOT, which a job's environment carries
so a heavy inside it runs at once; and RUSTC_WRAPPER, to start sccache's server before
pinning.

Every job that takes a slot or runs outside the queue goes on lib/heavyjobs.py's
record, with its own CPU time and that of other work on its cores (Tally), is
measured against its repo's perf promises (lib/perfpromises.py) at the machine's
speed from its newest probe, and has the machine's speed probed once its slot is free
(lib/machinespeed.py, which reads HEAVY_SPEED_PROBE and HEAVY_SPEED_AFTER_EXIT).
"""

import ctypes
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import cores
import fifo
import heavyhistory
import heavyjobs
import mach
import machinespeed
import perfpromises
import procinfo
from cores import span
from fifo import Holder

UNPINNED = (
    "Jobs are not pinned to their cores: this system has no CPU affinity, so each"
    " keeps to its share only through CARGO_BUILD_JOBS."
)
LANES = ("normal", "long")
SLOTS = ("slot", "share")  # a lane's holder, and its sharer
QUIET_SHARE = 0.5
SHARE_NICE = 10
# Of the holder's cores, or the machine's where jobs aren't pinned (watched_cores):
SHARE_FIT = 0.75  # its load and a sharer's usual cores, at most
SHARE_IDLE = 0.3  # how busy, at most, those cores average for anyone to share
SHARE_MEMORY = 4 * 2**30  # bytes of MemAvailable a sharer needs
# More, for a waiter that last found too little: memory that hovers at the floor
# doesn't flip its reason, and its waiting line, at every poll.
SHARE_MEMORY_AGAIN = SHARE_MEMORY + 2**29
# Seconds, and polls, at least, that a waiter steps aside for the first sharing waiter
# ahead of it that fits too (twice that for the second, and so on): long enough for a
# starved one to take its place, short enough that a stopped one holds up sharing only
# that long.
SHARE_PATIENCE = 5.0
SHARE_PATIENCE_POLLS = 5
# What HEAVY_SLOT starts with for a --few-seconds job run outside the queue, before the
# line naming its heavy: a heavy inside it runs at once while that heavy lives.
OUTSIDE = "outside "
PR_HINT = (
    "heavy: the queue is busy. For build and test results without the wait, you can"
    " push a topic branch and open a PR, so GitHub's CI runs them (never main)."
)


class QueueError(Exception):
    """heavy couldn't use its queue's folder."""


def knob(name, default):
    return float(os.environ.get(name, default))


LIVE = Path("/tmp/heavy")


def shared():
    """The queue every session shares, HEAVY_DIR's default: /tmp/heavy, or the tests'
    stand-in for it."""
    return Path(os.environ.get("HEAVY_SHARED_DIR", str(LIVE)))


def is_shared(folder):
    """Whether `folder`, through any links, is the shared queue or the live one,
    whatever HEAVY_SHARED_DIR says."""
    return folder.resolve() in (shared().resolve(), LIVE.resolve())


QUICK_MOST = 60  # seconds: the longest a --few-seconds job may run (HEAVY_QUICK_MAX)


def quick_limit():
    """The seconds a --few-seconds job may run before it is stopped: HEAVY_QUICK_MAX,
    by default and at most QUICK_MOST. ValueError for a setting past that, or one
    that isn't a number of seconds over 0."""
    text = os.environ.get("HEAVY_QUICK_MAX", str(QUICK_MOST))
    try:
        limit = float(text)
    except ValueError:
        limit = math.nan
    if not 0 < limit <= QUICK_MOST:  # nan fails both
        raise ValueError(
            f"HEAVY_QUICK_MAX must be a number of seconds over 0 and at most"
            f" {QUICK_MOST}, not {text!r}: --few-seconds is for runs of seconds"
        )
    return limit


PR_SET_PDEATHSIG = (
    1  # prctl(2)'s option: a signal for this process when its parent dies
)


def die_with_parent():
    """In a child, before it runs its command (Popen's preexec_fn): get SIGTERM should
    the process that started it die, even by SIGKILL. Where libc has no prctl, as on
    macOS, which has no such signal, it does nothing: a job whose heavy is killed by
    SIGKILL there runs on, while any other stop still stops it through heavy."""
    prctl = getattr(ctypes.CDLL(None, use_errno=True), "prctl", None)
    if prctl is not None:
        prctl(PR_SET_PDEATHSIG, signal.SIGTERM)


def stop_group(proc, wait=None):
    """Stop the process group proc leads: SIGTERM and SIGCONT, since a stopped group
    can't act on SIGTERM, then SIGKILL after HEAVY_GRACE seconds. What
    wait(timeout) returned once proc ended: proc.wait by default, or a caller's
    communicate, to keep proc's output. A group with nothing left to signal is done
    with: Linux says so with ESRCH, macOS with EPERM once every process in it has
    exited or is exiting, as right after the SIGTERM, before a wait can see the
    leader's end. So EPERM waits HEAVY_GRACE seconds for proc to end, and is raised if
    it doesn't: the group refused the signal (on Linux, one running setuid), and the
    job runs on."""
    if wait is None:

        def wait(timeout):
            return proc.wait(timeout=timeout)

    grace = knob("HEAVY_GRACE", 5)
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        os.killpg(proc.pid, signal.SIGCONT)
        try:
            return wait(grace)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # nothing left in the group, so proc has ended
    except PermissionError as error:
        try:
            return wait(grace)
        except subprocess.TimeoutExpired:
            raise error from None
    return wait(None)


def base():
    return Path(os.environ.get("HEAVY_DIR", str(shared())))


def note(line):
    print(line, file=sys.stderr, flush=True)


def unspan(text):
    """The cores span() wrote."""
    found = []
    for part in text.split(","):
        low, _, high = part.partition("-")
        if low.isdigit():
            found.extend(range(int(low), int(high or low) + 1))
    return found


def split(cpus):
    """(the cores a normal job keeps while a long job runs, the long job's quarter),
    or None when there are too few cores to split."""
    if len(cpus) < 4:
        return None
    quarter = len(cpus) // 4
    return cpus[:-quarter], cpus[-quarter:]


def watched_cores(cpus):
    """The cores whose busy time answers for a job on cpus: cpus where jobs are pinned
    to their cores, else every core, since an unpinned job runs on any. A lane's job
    is still told it has len(cpus) cores."""
    return cpus if cores.pinnable() else sorted(cores.allowed())


def lane_share(busy, machine, lane):
    """How busy a lane of `lane` cores reads, for whether its job may start, on a
    machine of `machine` cores that reads busy (a share): the share of a lane's worth
    of cores the machine doesn't leave idle, 1 - min(1, machine x (1 - busy) / lane),
    within [0, 1]. Written as busy less the cores the rest of the machine leaves
    idle, so a lane as big as the machine reads busy itself, to the bit."""
    unmet = busy - (machine - lane) * (1 - busy) / lane
    return min(1.0, max(0.0, unmet))


class Reading(NamedTuple):
    """How busy a lane, by name, on cpus reads for whether its job may start (share),
    and where jobs aren't pinned, the machine's idle cores and its core count behind
    that (None where they are, and share is the lane's cores' own); with the lines that
    say so."""

    share: float
    lane: str
    cpus: list
    idle: float | None = None
    machine: int | None = None

    def need(self, bar):
        """The idle cores a lane's job needs more than, unpinned, to pass bar."""
        return len(self.cpus) * (1 - bar)

    def waiting(self, quiet_for):
        """The line for a lane's head that this reading keeps from starting."""
        if self.machine is None:
            return (
                f"heavy: waiting for quiet cores: {span(self.cpus)} are"
                f" {self.share:.0%} busy,"
                f" and need to stay under {QUIET_SHARE:.0%} for {quiet_for:g} s."
            )
        return (
            f"heavy: waiting for idle cores: {self.idle:.1f} of the machine's"
            f" {self.machine} are idle; a {self.lane}-lane job ({len(self.cpus)}"
            f" cores) starts once more than {self.need(QUIET_SHARE):g}"
            f" stay idle for {quiet_for:g} s."
        )

    def averaged(self, mean, window, bar):
        """How busy a --few-seconds job's cpus read, mean busy on average over window
        seconds (as share is), which doesn't pass bar. Unpinned, the idle cores
        printed are the average the bar judged, each sample capped at the lane's
        cores, to two decimals and never above need(bar) printed with :g."""
        if self.machine is None:
            return (
                f"cores {span(self.cpus)} averaged {mean:.0%} busy over"
                f" {window:g} s, not under {bar:.0%}"
            )
        idle = min(round(len(self.cpus) * (1 - mean), 2), self.need(bar))
        return (
            f"the machine averaged {idle:g} of its {self.machine} cores idle over"
            f" {window:g} s, counting at most the {self.lane} lane's"
            f" {len(self.cpus)} a sample"
        )

    def status(self):
        """How busy the lane is, as `heavy status` says it."""
        if self.machine is None:
            return f"{self.share:.0%} busy"
        return (
            f"{self.idle:.1f} of the machine's {self.machine} cores idle;"
            f" a job starts with more than {self.need(QUIET_SHARE):g} idle"
        )


def lane_busy(lane, cpus):
    """How busy the lane named lane, on cpus, reads over the next HEAVY_POLL seconds,
    for whether its job may start: its cores' share where jobs are pinned; else
    lane_share of the machine's share (HEAVY_BUSY's, in tests), since an unpinned job
    runs on whichever cores are idle."""
    busy = busy_now(cpus)
    if cores.pinnable():
        return Reading(busy, lane, cpus)
    machine = len(watched_cores(cpus))
    share = lane_share(busy, machine, len(cpus))
    return Reading(share, lane, cpus, machine * (1 - busy), machine)


def busy_now(cpus):
    """How busy cpus (as watched_cores reads them) are over the next HEAVY_POLL seconds
    (or, in tests, the share the HEAVY_BUSY file names)."""
    poll = knob("HEAVY_POLL", 1)
    fake = os.environ.get("HEAVY_BUSY")
    if fake:
        time.sleep(poll)
        return float(Path(fake).read_text())
    window = cores.sample(None, poll)  # which machinespeed may reuse
    return cores.busy(window.before, window.after, watched_cores(cpus))


ALONE_OUTSIDE = 0.5  # cores of outside work, on average, past which a timing may be off


def busy_seconds(watched):
    """(busy, steal): the seconds the watched cores (watched_cores' answer for a job)
    have spent busy since boot, and the host's steal among them, from the system's
    counters (lib/cores.py's snapshot) or the HEAVY_STAT file, the tests' stand-in."""
    text = cores.snapshot(os.environ.get("HEAVY_STAT") or None)
    found = [ticks for cpu, ticks in cores.counters(text).items() if cpu in watched]
    tick = os.sysconf("SC_CLK_TCK")
    return sum(t.busy for t in found) / tick, sum(t.steal for t in found) / tick


def sccache_seconds():
    """The CPU-seconds sccache's servers and the compilers they reaped have used, from
    /proc (or the HEAVY_SCCACHE_CPU file, the tests' stand-in). Without /proc, as on
    macOS, 0: `ps` there gives a process's own CPU time but not its reaped children's,
    the compilers', even with -S. So a job's compiles on a server that was running
    before it count as other work there, not as the job's."""
    fake = os.environ.get("HEAVY_SCCACHE_CPU")
    if fake:
        return float(Path(fake).read_text())
    ticks = 0
    for stat in Path("/proc").glob("[0-9]*/stat"):
        with suppress(OSError):
            text = stat.read_text()
            name, _, rest = text.partition(" (")[2].rpartition(") ")
            if name == "sccache":
                # utime, stime, cutime, cstime: fields 14 to 17, 12 to 15 after ")".
                ticks += sum(int(field) for field in rest.split()[11:15])
    return ticks / os.sysconf("SC_CLK_TCK")


class Use(NamedTuple):
    """A job's run: its seconds, the cores it kept busy on average, the CPU-seconds
    it used, other work used on its cores, and sccache's server used, the host's
    steal on its cores, and the machine's speed as it ended (a machinespeed
    Reading)."""

    seconds: float
    cores: float
    own: float
    other: float
    compiles: float
    steal: float | None
    speed: machinespeed.Reading


class Tally:
    """A job's measure, from when it starts to when it ends: its own CPU time (CMD
    and what it waited for, so a process CMD left running counts as other work), and
    the busy time of its cores (watched, every core where jobs aren't pinned) less
    that and the sccache server's, which runs a cargo job's compiles but isn't its
    child. The server is the VM's, so another session's compiles then count as the
    job's own. A busy time that can't be read leaves `error` set and the Use's other,
    compiles and steal None. The machine's speed is the newest probe's as the job
    ends, and probe_later starts the job's own once its slot is free; an --alone job
    (alone) probes as it ends, after its seconds are taken, and before they start, as
    `speed_at_start`, where a stop signal stops heavy, as it would before any probe."""

    def __init__(self, cpus, alone=False):
        self.cpus, self.alone, self.error, self.used = cpus, alone, None, None
        self.watched = watched_cores(cpus)  # whose busy time is measured
        self.steal_share = None
        self.speed_at_start = (
            machinespeed.measure(cpus, stoppable=True) if alone else None
        )
        self.run = heavyhistory.Run()
        try:
            self.before = busy_seconds(self.watched), sccache_seconds()
        except (OSError, ValueError, IndexError) as error:
            self.before, self.error = None, error

    def end(self):
        """The Use, measured the first time it's asked for, as the job ends."""
        if self.used is None:
            cores_used, seconds = self.run.cores()
            other = compiles = steal = None
            if self.before is not None:
                try:
                    (busy, stolen), compiles = (
                        busy_seconds(self.watched),
                        sccache_seconds(),
                    )
                    compiles -= self.before[1]
                    other = busy - self.before[0][0] - cores_used * seconds - compiles
                    other = max(0.0, other)
                    steal = max(0.0, stolen - self.before[0][1])
                except (OSError, ValueError, IndexError) as error:
                    self.error, compiles = error, None
            if steal is not None and seconds > 0:
                self.steal_share = steal / (seconds * max(1, len(self.watched)))
            if self.alone:
                speed = machinespeed.measure(self.cpus, self.steal_share)
            else:
                speed = machinespeed.latest()
            own = cores_used * seconds
            self.used = Use(seconds, cores_used, own, other, compiles, steal, speed)
        return self.used

    def probe_later(self):
        """Once the job has ended and freed its slot, start its probe of the
        machine's speed, which heavy doesn't wait for; an --alone job took its own."""
        if not self.alone and self.used is not None:
            machinespeed.probe_after_exit(self.cpus, self.steal_share)


class Outside:
    """What other work an --alone job's cores did while it ran, as its Tally measured
    it. A measure that can't be taken is a note, never a failure: the job has run."""

    def __init__(self, tally):
        self.tally = tally
        try:
            self.limit = knob("HEAVY_ALONE_OUTSIDE", ALONE_OUTSIDE)
            if tally.error is not None:
                raise tally.error
        except (OSError, ValueError) as error:
            self.limit = None
            note(
                f"heavy: can't tell what other work shares this --alone job ({error})."
            )

    def report(self):
        """Say it on stderr, with a warning past HEAVY_ALONE_OUTSIDE cores, the host's
        steal and the machine's speed, and write `seconds own other start_speed
        end_speed` to the HEAVY_ALONE_REPORT file when one is named."""
        if self.limit is None:
            return
        used = self.tally.end()
        seconds, own, other, compiles = (
            used.seconds,
            used.own,
            used.other,
            used.compiles,
        )
        if other is None:
            note(
                "heavy: can't tell what other work shared this --alone job"
                f" ({self.tally.error})."
            )
            return
        average = other / seconds if seconds > 0 else 0.0
        # The cores whose busy time was read: every core where jobs aren't pinned.
        whose = "its cores" if cores.pinnable() else "the machine's cores"
        line = (
            f"heavy: while this --alone job ran ({seconds:.1f} s), other work used"
            f" {other:.1f} CPU-seconds of {whose}, {average:.2f} cores on average."
        )
        if compiles > 0:
            line += (
                f" {compiles:.1f} more went to the sccache server, counted as the"
                " job's, though other sessions' compiles go there too."
            )
        if used.steal:
            line += f" Meanwhile the host stole {used.steal:.1f} s of {whose}' time."
        if average > self.limit:
            line += (
                f" That's more than {self.limit:g} cores: the timing may be off;"
                " run it again."
            )
        start = self.tally.speed_at_start
        factors = [None if r is None else r.factor for r in (start, used.speed)]
        line += speed_words(*factors)
        note(line)
        target = os.environ.get("HEAVY_ALONE_REPORT")
        if target:
            shown = " ".join("-" if f is None else f"{f:.2f}" for f in factors)
            try:
                Path(target).write_text(
                    f"{seconds:.3f} {own:.3f} {other:.3f} {shown}\n"
                )
            except OSError as error:
                note(
                    f"heavy: can't write HEAVY_ALONE_REPORT {target}: {error.strerror}."
                )


TRUSTED_SPEED = 0.8  # the speed factor below which, at both ends, a timing is no timing


def speed_words(start, end):
    """What an --alone job's closing line says of the machine's speed at its start
    and end (factors, or None where unknown)."""
    if start is None and end is None:
        return ""
    if end is None:
        return f" The machine ran at {start:.2f}x its usual speed at the start."
    if start is None:
        return f" The machine ran at {end:.2f}x its usual speed at the end."
    words = (
        f" The machine ran at {start:.2f}x its usual speed at the start and"
        f" {end:.2f}x at the end."
    )
    if max(start, end) < TRUSTED_SPEED:
        words += (
            f" Below {TRUSTED_SPEED:g}x at both, so this timing isn't one to trust;"
            " run it again later."
        )
    return words


MEMINFO = Path("/proc/meminfo")


def free_memory():
    """MemAvailable in bytes, from /proc/meminfo (or the HEAVY_MEMINFO file); without
    the file, as on macOS, what Mach counts free (lib/mach.py's free_bytes); or None
    when it can't be read."""
    source = cores.system_file(os.environ.get("HEAVY_MEMINFO"), MEMINFO)
    if source is None:
        try:
            return mach.free_bytes()
        except OSError:
            return None
    try:
        text = source.read_text()
    except OSError:
        return None
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        words = rest.split()
        if name == "MemAvailable" and words and words[0].isdigit():
            return int(words[0]) * 1024
    return None


def memory_short(floor=SHARE_MEMORY):
    """How much memory is free against what a job beside others takes, as `(1.0 GiB;
    it takes 4 GiB)`, when less than floor is free or it can't be read; else None."""
    memory = free_memory()
    if memory is not None and memory >= floor:
        return None
    free = "unknown" if memory is None else f"{memory / 2**30:.1f} GiB"
    return f"({free}; it takes {SHARE_MEMORY // 2**30} GiB)"


def oom_kills():
    """How many processes the out-of-memory killer has ended since the VM booted,
    from /proc/vmstat (or the HEAVY_VMSTAT file), or None when it can't be read, as
    on macOS, which keeps no such count: a failed job there never hears that the
    killer may have taken one of its processes."""
    source = os.environ.get("HEAVY_VMSTAT") or "/proc/vmstat"
    try:
        text = Path(source).read_text()
    except OSError:
        return None
    for line in text.splitlines():
        name, _, count = line.partition(" ")
        if name == "oom_kill" and count.strip().isdigit():
            return int(count)
    return None


def stamped(text):
    """A waiter's text with the time on its first line made now, for the slot it
    takes: its entry's says when it joined the queue, its slot's when it started."""
    rest = text.split("\n", 1)[1] if "\n" in text else ""
    return Holder.parse(text)._replace(since=fifo.stamp()).line() + rest


def first_line(text):
    return text.split("\n", 1)[0]


def fields(text):
    """The `name=value` lines after an entry's or slot's first."""
    return dict(line.split("=", 1) for line in text.splitlines()[1:] if "=" in line)


def doing(text):
    """What an entry's or slot's job runs, as `cmd` in its folder."""
    about = fields(text)
    return f"`{about.get('cmd', '?')}` in {about.get('cwd', '?')}"


def ago(holder):
    """How long since the holder joined or started, as `12m` or `1h05m`."""
    try:
        since = datetime.fromisoformat(holder.since)
    except ValueError:
        return "?"
    minutes = int((datetime.now().astimezone() - since).total_seconds() // 60)
    return f"{minutes // 60}h{minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"


def start_sccache():
    """Start sccache's server, when cargo compiles through it, before this process is
    pinned: the server runs every rustc on the VM, so one started inside a job would
    hold everyone's compiles to that job's cores. It never idles out, or a sharer's
    cargo would start the next one, niced, for everyone."""
    wrapper = os.environ.get("RUSTC_WRAPPER", "")
    path = shutil.which(wrapper) if wrapper else None
    if path and Path(path).name == "sccache":
        # A server that's already running makes this fail, harmlessly.
        subprocess.run(
            [path, "--start-server"],
            capture_output=True,
            check=False,
            timeout=60,
            env=os.environ | {"SCCACHE_IDLE_TIMEOUT": "0"},
        )


def lower_priority(nice):
    """Run this process, and what it starts next, at nice (or nicer), first in line
    for the OOM killer."""
    with suppress(OSError):
        now = os.getpriority(os.PRIO_PROCESS, 0)
        os.setpriority(os.PRIO_PROCESS, 0, max(now, nice))
    with suppress(OSError):
        Path("/proc/self/oom_score_adj").write_text("1000\n")


@dataclass
class Job:
    """What a job runs with: its cores, an environment that lets a heavy inside it
    run at once and caps cargo's parallelism, and its nice. nested: it runs inside
    another job, which holds the slot. expendable: first in line for the OOM killer,
    as a sharer is, at its nice. Its caller tells it how CMD exited.
    oom_kills_at_start: the VM's count of out-of-memory kills when it started."""

    cpus: list
    env: dict
    nice: int = 0
    nested: bool = False
    expendable: bool = False
    status: int | None = None
    oom_kills_at_start: int | None = field(default_factory=oom_kills)
    command_pid: int | None = None  # CMD's, for the record, once its caller starts it
    # lib/perfpromises.py's note on the run, which it prints unless tell_promise is off
    promise_note: str | None = None
    tell_promise: bool = True
    overran: bool = False  # its runner stopped it at the --few-seconds limit

    def pin(self):
        """Pin this process to the job's cores, and nice it for a sharer; what it
        starts next inherits both."""
        if not self.nested and os.getpriority(os.PRIO_PROCESS, 0) <= 0:
            start_sccache()
        try:
            cores.pin(self.cpus)
        except OSError as error:
            note(
                f"heavy: can't pin to cores {span(self.cpus)} ({error.strerror}),"
                " so it runs on any."
            )
        if self.nice or self.expendable:
            lower_priority(self.nice)

    def exited(self, status):
        """Say how CMD ended: a run that exits 0 goes into the command's history. One
        that fails while the VM's count of OOM kills rose hears that the killer may
        have taken one of its processes: the command on top seldom shows it (cargo
        exits 101 when a rustc is killed, pytest 1 when a worker is). A heavy inside
        a job leaves that line to the job's, which hears the same failure."""
        self.status = status
        if status == 0 or self.nested:
            return
        now = oom_kills()
        if None in (self.oom_kills_at_start, now) or now <= self.oom_kills_at_start:
            return
        sharing = (
            " A job sharing a lane, as this one did, is the first the killer takes."
            if self.nice
            else ""
        )
        note(
            "heavy: the out-of-memory killer ended a process while this job ran,"
            f" perhaps one of the job's.{sharing} If the failure looks odd, run it"
            " again."
        )


class Start(NamedTuple):
    """A job that took its place: the slot's path and text, its cores, its cargo jobs
    and its nice."""

    slot: Path
    text: str
    cpus: list
    jobs: int
    nice: int


def stale(holder):
    """Every heavy slot names its process, so one that doesn't is dead too."""
    return holder.pid is None or holder.gone()


def lane_folder(lane):
    folder = base() / lane
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise QueueError(f"{folder}: {error.strerror}") from None
    return folder


def slot_text(lane, name="slot"):
    """The text of lane's slot (its holder's, or with name="share" its sharer's), or
    None when it's free."""
    folder = lane_folder(lane)
    return fifo.slot_text(folder / name, folder, stale=stale)


def alone_keeps_all():
    """Whether an --alone job keeps every other heavy job off the machine while it
    runs: where jobs aren't pinned (cores.pinnable), each lane's job runs on any core,
    the --alone job's included, so the lanes can't keep apart. Where they are pinned,
    the other lane's job runs on cores of its own, and only the --alone job's lane is
    kept to it."""
    return not cores.pinnable()


# Why a job waits for, or beside, an --alone job where alone_keeps_all.
NOT_PINNED = "jobs aren't pinned to cores on this system"


class Apart(NamedTuple):
    """A job in another lane that keeps one from starting or sharing (apart_from):
    that lane, the job's slot text, and whether the one it keeps runs --alone (else
    the job found does)."""

    lane: str
    text: str
    alone: bool

    def job(self):
        """Whose job it is and what it runs, as `s-l's `CMD` in DIR`."""
        return f"{Holder.parse(self.text).session}'s {doing(self.text)}"

    def why(self):
        """Why the job it keeps waits for it."""
        if self.alone:
            return f"{NOT_PINNED}, so an --alone job starts only once no other job runs"
        return f"{NOT_PINNED}, so no other job runs beside an --alone one"


def apart_from(lane, alone):
    """Where alone_keeps_all, the Apart, a job in another lane, that keeps a job in
    lane from starting or sharing now: any job there, for an --alone one (alone), else
    an --alone holder; or None. Elsewhere None, reading no slot."""
    if not alone_keeps_all():
        return None
    for other in LANES:
        if other == lane:
            continue
        for name in SLOTS:
            text = slot_text(other, name)
            if text is not None and (alone or fields(text).get("alone")):
                return Apart(other, text, alone)
    return None


def lane_cores(lane, cpus):
    """The cores a job in lane would run on, if it started now: the long lane's
    quarter, or for the normal lane every core, less the quarter while a long job
    runs or waits."""
    parts = split(cpus)
    if lane == "long":
        return parts[1]
    if parts is None:
        return cpus
    long_busy = any(slot_text("long", name) for name in SLOTS)
    if long_busy or fifo.ahead(lane_folder("long"), None):
        return parts[0]
    return cpus


def inside_job():
    """Whether this process runs inside a job: one holding a slot, or a --few-seconds
    job run outside the queue whose heavy lives (HEAVY_SLOT names either)."""
    token = os.environ.get("HEAVY_SLOT")
    if token and token.startswith(OUTSIDE):
        return not stale(Holder.parse(token.removeprefix(OUTSIDE)))
    return bool(token) and any(
        first_line(slot_text(lane, name) or "") == token
        for lane in LANES
        for name in SLOTS
    )


@contextmanager
def turn(
    long=False,
    command="",
    hint=True,
    alone=False,
    share=False,
    front=False,
    quick=False,
):
    """Wait for this job's turn in its lane and for its cores to go quiet, or, with
    share, for room beside its lane's holder; then hold the slot while the body runs,
    yielding the Job to run with. Inside a job that holds a slot, yield at once.
    hint=False leaves out the PR hint, for a commit check, which has nothing to push
    yet. alone: no job shares the lane beside this one, and where alone_keeps_all, no
    job runs in either lane beside it (apart_from). front: join the lane's queue
    ahead of every waiter that didn't ask to (fifo.join's front), for wt-ship's checks
    while it holds the main tree; the running job isn't stopped. quick: seconds of
    work, which runs at once outside the queue, taking no slot, while the lane's cores
    are quiet enough (Lull), and otherwise waits at the front, with no PR hint, and
    starts at its first quiet sample once it heads the lane. A body that calls
    job.exited(0) has its run remembered. Raises QueueError when the queue's folder
    can't be used, or this process's start time can't be read (fifo.own_start)."""
    if inside_job():
        if alone:
            note("heavy: --alone does nothing inside a job, which runs at once.")
        yield Job(sorted(cores.allowed()), dict(os.environ), nested=True)
        return
    try:
        # Read before any path that names this heavy (its entry, its slot, the
        # HEAVY_SLOT of a run outside the queue), each of which reuses the read.
        fifo.own_start()
    except procinfo.Unknown as error:
        raise QueueError(str(error)) from None
    joined = time.time()
    cpus = sorted(cores.allowed())
    lane = "long" if long and split(cpus) else "normal"
    here = folder_now()
    known_as = None if here is None else heavyhistory.key(here, command)
    asked = {"command": command, "key": known_as, "lane": lane, "joined": joined}
    asked |= {"cwd": here}
    asked |= {"long": long, "alone": alone, "share": share, "front": front}
    asked |= {"quick": quick}
    lull = Lull(lane, cpus) if quick else None
    if lull is not None:
        why = lull.why_not(lull.first_look())
        if why is None:
            job = lull.job()
            with recorded(job, asked, "outside", beside=slot_text(lane)) as tally:
                yield job
            tally.probe_later()
            return
        if slot_text(lane) is not None:  # else nothing it waits on needs a word
            note(f"heavy: {why}.")
    folder = lane_folder(lane)
    me = Holder.mine()
    # One line, or a command's own lines would read as the entry's fields.
    one_line = command.replace("\n", "\\n")
    about = f"cwd={os.getcwd()}\ncmd={one_line}\nkey={known_as}\n"
    if alone:
        about += "alone=1\n"
    if share:
        about += "share=1\n"
    front = front or quick
    if front:
        about += "front=1\n"
    if quick:
        about += "quick=1\n"
    try:
        entry = fifo.join(folder, me, about, front=front)
    except OSError as error:
        raise QueueError(f"{folder}: {error.strerror}") from None
    started = None
    try:
        started = Waiter(
            lane,
            folder,
            me.line() + about,
            entry,
            hint and not quick,
            cpus,
            alone,
            share,
            lull,
        ).wait()
        if started is None:  # a --few-seconds job whose cores went quiet
            entry.unlink(missing_ok=True)
            job = lull.job()
            with recorded(job, asked, "outside", beside=slot_text(lane)) as tally:
                yield job
            tally.probe_later()
            return
        env = dict(os.environ) | {
            "HEAVY_SLOT": first_line(started.text),
            "CARGO_BUILD_JOBS": str(started.jobs),
        }
        job = Job(started.cpus, env, nice=started.nice)
        how = started.slot.name if started.slot.name == "share" else "slot"
        beside = slot_text(lane) if how == "share" else None
        with recorded(job, asked, how, beside) as tally:
            outside = Outside(tally) if alone else None
            yield job
        if outside is not None:
            outside.report()
        if job.status == 0:
            used = tally.end()
            heavyhistory.record(base(), known_as, used.cores, used.seconds)
    finally:
        entry.unlink(missing_ok=True)
        if started is not None:
            fifo.release(started.slot, started.text)
    tally.probe_later()  # with the slot free


def folder_now():
    """This process's folder, or None when it has been removed: a --few-seconds job
    run outside the queue still runs there."""
    try:
        return os.getcwd()
    except FileNotFoundError:
        return None


@contextmanager
def recorded(job, asked, how, beside=None):
    """Record the job in heavyjobs' file while the body runs it, yielding its Tally:
    asked is what turn() was asked for, how where the job runs (`slot`, `share` or
    `outside`), and beside the slot text of the holder a sharer or an outside job
    started beside. Nothing here fails the job."""
    tally = Tally(job.cpus, alone=asked.get("alone", False))
    command, cut = heavyjobs.shown(asked["command"])
    fields = {name: value for name, value in asked.items() if name != "command"}
    fields |= {"cmd": command, "cut": cut, "how": how}
    fields |= {"cores": span(job.cpus), "nice": job.nice}
    if beside:
        holder = Holder.parse(beside)
        pid = int(holder.pid) if (holder.pid or "").isdigit() else None
        fields["beside"] = {"session": holder.session, "pid": pid}
    ident = heavyjobs.started(base(), fields)
    stopped_by = None
    try:
        yield tally
    except BaseException as error:
        stopped_by = getattr(error, "signum", None)
        raise
    finally:

        def end():
            used = tally.end()
            stopped = {"stopped": "limit"} if job.overran else {}
            return (
                {"exit": job.status, "signal": stopped_by}
                | stopped
                | {
                    "cmd_pid": job.command_pid,
                    "cpu": round(used.own, 3),
                    "other_cpu": None if used.other is None else round(used.other, 3),
                    "sccache_cpu": None
                    if used.compiles is None
                    else round(used.compiles, 3),
                }
            )

        heavyjobs.ended(base(), ident, end)
        perfpromises.after_job(job, asked["cwd"], command, how, stopped_by, tally)


class Snapshot(NamedTuple):
    """A lane as a waiter saw it at one poll: its holder's and sharer's slot texts
    (None when free), and the waiters ahead, as fifo.ahead gives them."""

    held: str | None
    shared: str | None
    ahead: list


class Verdict(NamedTuple):
    """Whether a waiter may share: the holder's load, in cores, that let it in (None
    when it may not), and a key and a line saying why not."""

    load: float | None
    key: object = None
    line: str = ""


class Watch:
    """How busy the holder's cores were at each poll, since the holder or its sharer
    last changed."""

    def __init__(self, keep):
        self.keep, self.subject, self.samples = keep, None, []

    def add(self, subject, share):
        if subject != self.subject:
            self.subject, self.samples = subject, []
        self.samples = [*self.samples, share][-self.keep :]

    def mean(self, seconds):
        """How busy on average over the last seconds, or None before a full window: a
        sample a poll, so a clock that jumps can't fill one."""
        count = max(1, round(seconds / knob("HEAVY_POLL", 1)))
        if len(self.samples) < count:
            return None
        return sum(self.samples[-count:]) / count


class Lull:
    """A --few-seconds job's watch on its lane's cores, a sample a poll: it may run
    outside the queue once they have averaged under HEAVY_QUICK_BUSY busy over the last
    HEAVY_QUICK_SECONDS, whoever holds the lane, with SHARE_MEMORY free, since a
    holder's quiet moment may hold gigabytes."""

    def __init__(self, lane, cpus):
        self.lane, self.cpus = lane, cpus
        self.window = knob("HEAVY_QUICK_SECONDS", 2)
        self.limit = knob("HEAVY_QUICK_BUSY", 0.25)
        self.watch = Watch(max(1, round(self.window / knob("HEAVY_POLL", 1))))
        self.reading = None  # the last sample's

    def sample(self):
        """Sample the lane's cores for a poll: how busy they were on average over the
        window, or None before a whole one. A change in the lane's cores (a long
        job's quarter taken or given back) starts the window again."""
        self.reading = lane_busy(self.lane, lane_cores(self.lane, self.cpus))
        self.watch.add(tuple(self.reading.cpus), self.reading.share)
        return self.watch.mean(self.window)

    def first_look(self):
        """Sample a whole window: how busy the cores were on average over it."""
        while (mean := self.sample()) is None:
            pass
        return mean

    def why_not(self, mean):
        """Why this job, its cores mean busy over the window, can't run outside the
        queue now, ending with how it waits at the queue's front, or None when it
        can."""
        found = self.reason(mean)
        if found is None:
            return None
        why, need = found
        if need is None:
            return f"{why}, so this --few-seconds job waits at the queue's front"
        return (
            f"{why}. This --few-seconds job waits at the queue's front: it runs once"
            f" that average tops {need:g}, or takes the lane when it heads it and more"
            f" than {self.reading.need(QUIET_SHARE):g} cores are idle"
        )

    def reason(self, mean):
        """Why this job, its cores mean busy over the window, can't run outside the
        queue now, and the idle cores whose average it waits to top (None unless the
        reason is that average, where jobs aren't pinned); or None when it can."""
        if fields(slot_text(self.lane) or "").get("alone"):
            return "the lane's holder runs --alone, so nothing runs beside it", None
        found = apart_from(self.lane, False)
        if found is not None:
            whose = Holder.parse(found.text).session
            return (
                f"the {found.lane} lane runs {whose}'s --alone job, and {NOT_PINNED}",
                None,
            )
        if mean >= self.limit:
            said = self.reading.averaged(mean, self.window, self.limit)
            unpinned = self.reading.machine is not None
            return said, self.reading.need(self.limit) if unpinned else None
        short = memory_short()
        if short is None:
            return None
        return f"too little free memory to run outside the queue {short}", None

    def quiet(self):
        """Sample one more poll: whether this job can now run outside the queue."""
        mean = self.sample()
        return mean is not None and self.why_not(mean) is None

    def job(self):
        """The Job of a run outside the queue: on the lane's cores, cargo's jobs to
        match, at nice SHARE_NICE and first in line for the OOM killer, as a sharer
        is, and a HEAVY_SLOT that names this heavy, so a heavy inside it runs at once.
        Niced even when no job holds the lane now, since one may take it while this
        runs, and only root can undo a nice."""
        cpus = lane_cores(self.lane, self.cpus)
        env = os.environ | {
            "HEAVY_SLOT": OUTSIDE + Holder.mine().line().strip(),
            "CARGO_BUILD_JOBS": str(len(cpus)),
        }
        return Job(cpus, env, nice=SHARE_NICE, expendable=True)


class Bid:
    """A waiter's bid to share its lane: it watches the holder's cores at each poll,
    judges whether it fits beside the holder, and takes the share slot unless a waiter
    ahead of it fits too."""

    def __init__(self, lane, folder, text, entry, cpus, say):
        self.lane, self.folder, self.text, self.entry = lane, folder, text, entry
        self.cpus, self.say = cpus, say
        self.key = fields(text).get("key")
        poll = knob("HEAVY_POLL", 1)
        windows = (knob("HEAVY_QUIET_SECONDS", 10), knob("HEAVY_SHARE_SECONDS", 90))
        self.watch = Watch(max(1, *(round(w / poll) for w in windows)))
        self.short_of_memory = False  # whether it last found too little free memory
        # Sharing waiters ahead that fit too: since when, by entry name, for this
        # watch's holder and sharer.
        self.fit_since, self.fit_subject = {}, None

    def poll(self, seen):
        """Watch the holder in seen for a poll and, when this waiter may share its
        lane and is the first in line that may, start beside it: the Start, or
        None."""
        holder_cpus = unspan(fields(seen.held).get("cores", ""))
        holder_cpus = holder_cpus or lane_cores(self.lane, self.cpus)
        subject = (first_line(seen.held), first_line(seen.shared or ""))
        self.watch.add(subject, busy_now(holder_cpus))
        if subject != self.fit_subject:
            self.fit_since, self.fit_subject = {}, subject
        history = heavyhistory.History(base())
        verdict = self.refusal(seen) or self.fit(seen, holder_cpus, self.key, history)
        if verdict.load is None:
            # The waiters ahead keep their clocks: one whose own fit comes and goes
            # still passes a stopped waiter ahead in time.
            self.say("share", verdict.key, verdict.line)
            return None
        # Read the line again: it may have changed while this waiter sampled.
        ahead = fifo.ahead(self.folder, self.entry)
        if not self.first_in_line(seen, holder_cpus, ahead, history):
            return None
        return self.take(seen.held, holder_cpus, verdict.load)

    def refusal(self, seen):
        """The Verdict when nothing may share the lane now, whoever asks: an `--alone`
        holder, a sharer already there, too little free memory; or None."""
        if fields(seen.held).get("alone"):
            line = "heavy: the lane's holder runs --alone, so nothing shares it."
            return Verdict(None, "alone", line)
        found = apart_from(self.lane, False)
        if found is not None:
            line = (
                f"heavy: the {found.lane} lane runs an --alone job, {found.job()}:"
                f" {found.why()}."
            )
            return Verdict(None, ("apart", first_line(found.text)), line)
        if seen.shared is not None:
            sharer = Holder.parse(seen.shared)
            line = (
                f"heavy: {sharer.session}'s {doing(seen.shared)} already shares"
                f" the {self.lane} lane."
            )
            return Verdict(None, ("taken", first_line(seen.shared)), line)
        floor = SHARE_MEMORY_AGAIN if self.short_of_memory else SHARE_MEMORY
        short = memory_short(floor)
        self.short_of_memory = short is not None
        if short:
            line = f"heavy: too little free memory to share the lane {short}."
            return Verdict(None, "memory", line)
        return None

    def fit(self, seen, holder_cpus, key, history):
        """Whether the command known as key fits beside the holder, by both jobs'
        history and the watch's recent samples, or else by the holder's cores
        idling: the cores watched_cores reads, every core where jobs aren't pinned,
        which the lines name. The lines say why not for this waiter's own command."""
        count = len(watched_cores(holder_cpus))
        whose = "the holder's" if cores.pinnable() else "the machine's"
        mine = history.usual(key)
        theirs = history.usual(fields(seen.held).get("key"))
        recent = self.watch.mean(knob("HEAVY_QUIET_SECONDS", 10))
        known = None not in (mine, theirs, recent)
        if known:
            load = max(theirs, recent * count)
            if load + mine <= SHARE_FIT * count:
                return Verdict(load)
        idle_for = knob("HEAVY_SHARE_SECONDS", 90)
        idle = self.watch.mean(idle_for)
        if idle is not None and idle < SHARE_IDLE:
            return Verdict(idle * count)
        later = (
            f"it can share the lane at nice {SHARE_NICE} once {whose} cores"
            f" average under {SHARE_IDLE:.0%} busy for {idle_for:g} s"
        )
        if mine is None or theirs is None:
            whose = "this command" if mine is None else "the holder's command"
            later = f"no passing run of {whose} yet, so {later}"
        if known:
            line = (
                f"heavy: its usual {mine:.1f} cores don't fit beside {whose}"
                f" {load:.1f} of {count}; {later}."
            )
            return Verdict(None, "fit", line)
        return Verdict(None, "watch", f"heavy: {later}.")

    def first_in_line(self, seen, holder_cpus, ahead, history):
        """Whether no waiter ahead of this one that asked to share fits beside the
        holder too, as this waiter's samples and their history see it, or each that
        does has fit, without taking the place, for SHARE_PATIENCE times its place
        among them: so the second of them can't pass the first while both wait out
        a stopped one. Whether one ahead fits doesn't depend on when its own polls
        come, so a starved one keeps its turn."""
        now = time.monotonic()
        patience = max(SHARE_PATIENCE, SHARE_PATIENCE_POLLS * knob("HEAVY_POLL", 1))
        sharing = [(path.name, fields(text)) for path, text in ahead]
        sharing = [(name, about) for name, about in sharing if about.get("share")]
        names = {name for name, _ in sharing}
        self.fit_since = {n: s for n, s in self.fit_since.items() if n in names}
        place, waiting = 0, False
        for name, about in sharing:  # every clock starts now, not only the first's
            if self.fit(seen, holder_cpus, about.get("key"), history).load is None:
                continue
            place += 1
            since = self.fit_since.setdefault(name, now)
            waiting = waiting or now - since < patience * place
        return not waiting

    def take(self, held, holder_cpus, load):
        """Take the share slot beside the holder whose slot text is held, under the
        lock both lanes share: the Start, or None when the holder changed, runs
        alone, or another waiter shares first."""
        with fifo.locked(base()):
            now = slot_text(self.lane)
            if now is None or first_line(now) != first_line(held):
                return None
            if fields(now).get("alone") or slot_text(self.lane, "share") is not None:
                return None
            if apart_from(self.lane, False) is not None:
                return None
            allowed = lane_cores(self.lane, self.cpus)
            cpus = [cpu for cpu in holder_cpus if cpu in allowed] or allowed
            room = math.floor(SHARE_FIT * len(watched_cores(holder_cpus)) - load)
            jobs = max(1, min(len(cpus), room))
            text = stamped(self.text) + f"cores={span(cpus)}\njobs={jobs}\n"
            if not fifo.take(self.folder / "share", text, self.folder):
                return None
        self.entry.unlink(missing_ok=True)
        holder = Holder.parse(held)
        unpinned = "" if cores.pinnable() else " (not pinned)"
        note(
            f"heavy: sharing the {self.lane} lane beside {holder.session}'s"
            f" {doing(held)}, at nice {SHARE_NICE} on cores {span(cpus)}{unpinned},"
            f" {jobs} cargo jobs."
        )
        return Start(self.folder / "share", text, cpus, jobs, SHARE_NICE)


class Waiter:
    """One job's wait: to head its lane's queue with the slot free and its cores
    quiet, or for room beside the lane's holder, or, for a --few-seconds job (lull), for
    its cores to go quiet enough to run outside the queue."""

    def __init__(self, lane, folder, text, entry, hint, cpus, alone, share, lull=None):
        self.lane, self.folder, self.text, self.entry = lane, folder, text, entry
        self.hint, self.cpus, self.alone, self.lull = hint, cpus, alone, lull
        self.said = {}
        self.bid = Bid(lane, folder, text, entry, cpus, self.say) if share else None

    def wait(self):
        """The Start of the job, once it has taken a slot; or None for a --few-seconds
        job whose cores went quiet enough to run outside the queue."""
        quiet_for = knob("HEAVY_QUIET_SECONDS", 10)
        stall_after = knob("HEAVY_STALL_SECONDS", 600)
        crowd = self.crowd()
        hinted = not self.hint or crowd >= 2
        if self.hint and crowd >= 2:
            note(PR_HINT)
        # A job that arrives to a free lane, nobody waiting, starts at the first quiet
        # sample; one that waited, or saw its cores busy, needs the whole window.
        waited = crowd > 0
        head_since = quiet_since = None
        while True:
            seen = self.look()
            blocker = self.blocker(seen)
            if blocker is not None:
                self.say("lane", *blocker)
                waited, head_since, quiet_since = True, None, None
                if self.lull is not None:
                    if self.lull.quiet():  # a poll's sample, in place of a sleep
                        return None
                    continue
                if self.bid is None or seen.held is None:
                    time.sleep(knob("HEAVY_POLL", 1))
                    continue
                started = self.bid.poll(seen)
                if started is not None:
                    return started
                continue
            head_since = head_since or time.monotonic()
            reading = lane_busy(self.lane, lane_cores(self.lane, self.cpus))
            if reading.share < QUIET_SHARE:
                quiet_since = quiet_since or time.monotonic()
                # A --few-seconds job runs for less than the window would cost it.
                window = waited and self.lull is None
                if not window or time.monotonic() - quiet_since >= quiet_for:
                    started = self.start()
                    if started is not None:
                        self.entry.unlink(missing_ok=True)
                        return started
                    waited, quiet_since = True, None  # taken first, or cores in use
                continue
            waited, quiet_since = True, None
            self.say("lane", "quiet", reading.waiting(quiet_for))
            if not hinted and time.monotonic() - head_since >= stall_after:
                note(PR_HINT)
                hinted = True

    def look(self):
        return Snapshot(
            slot_text(self.lane),
            slot_text(self.lane, "share"),
            fifo.ahead(self.folder, self.entry),
        )

    def crowd(self):
        """The jobs already in this lane: its holder and the waiters ahead."""
        held = slot_text(self.lane) is not None
        return held + len(fifo.ahead(self.folder, self.entry))

    def blocker(self, seen):
        """(a key, a line) naming what this job waits on, or None when it heads its
        lane and its slot is free: the holder's, and for `--alone` the sharer's too."""
        held, ahead = seen.held, seen.ahead
        if held is None and not ahead:
            if not (self.alone and seen.shared is not None):
                return self.apart()
            sharer = Holder.parse(seen.shared)
            return (first_line(seen.shared), 0), (
                f"heavy: waiting for {sharer.session}'s {doing(seen.shared)}, which"
                f" shares the {self.lane} lane, to end: --alone shares no cores."
            )
        first = held if held is not None else ahead[0][1]
        holder = Holder.parse(first)
        if held is not None:
            line = (
                f"{holder.session} is running {doing(first)}"
                f" since {holder.since[11:16]}"
            )
            if ahead:
                line += f"; {len(ahead)} waiting ahead"
        else:
            line = f"{len(ahead)} ahead, the first {holder.session}'s {doing(first)}"
        key = (first_line(first), len(ahead))
        return key, f"heavy: waiting for the {self.lane} lane: {line}."

    def apart(self):
        """(a key, a line) naming the job in another lane this one waits on, by
        apart_from, or None."""
        found = apart_from(self.lane, self.alone)
        if found is None:
            return None
        what = "job" if found.alone else "--alone job"
        line = (
            f"heavy: waiting for the {found.lane} lane's {what}, {found.job()}, to"
            f" end: {found.why()}."
        )
        return (first_line(found.text), "apart"), line

    def start(self):
        """Decide the job's cores and take the slot, under the lock both lanes share:
        the Start, or None when the slot went first, a long job's quarter is still in
        a normal job's hands, or (for `--alone`) the lane has a sharer."""
        with fifo.locked(base()):
            if self.alone and slot_text(self.lane, "share") is not None:
                return None
            if apart_from(self.lane, self.alone) is not None:
                return None
            if self.lane == "long":
                in_use, user = set(), None
                for name in SLOTS:
                    text = slot_text("normal", name)
                    if text is not None:
                        in_use |= set(unspan(fields(text).get("cores", "")))
                        user = user or text
                quarter = split(self.cpus)[1]
                if in_use & set(quarter):
                    self.say(
                        "lane",
                        ("cores", first_line(user)),
                        f"heavy: waiting for cores {span(quarter)}, which a normal job"
                        " started before this one is using.",
                    )
                    return None
            cpus = lane_cores(self.lane, self.cpus)
            text = stamped(self.text) + f"cores={span(cpus)}\n"
            if fifo.take(self.folder / "slot", text, self.folder):
                return Start(self.folder / "slot", text, cpus, len(cpus), 0)
        return None

    def say(self, about, key, line):
        """Print line once for each change in what the job waits on (about "lane"), or
        in why it doesn't share (about "share")."""
        if key != self.said.get(about):
            note(line)
            self.said[about] = key


def status():
    """Each lane's cores and how busy they are, its holder and sharer, and its waiters
    in order, with each one's usual cores when its history has them; last, where the
    system can't pin and a job is listed, a line saying the jobs aren't pinned."""
    cpus = sorted(cores.allowed())
    parts = split(cpus)
    history = heavyhistory.History(base())

    def usual(text):
        found = history.usual(fields(text).get("key"))
        return "" if found is None else f", usually {found:.1f} cores"

    lines, jobs = [], 0
    for lane in LANES:
        if lane == "long" and parts is None:
            lines.append(
                "long lane: too few cores to split; long jobs use the normal lane"
            )
            continue
        lane_cpus = lane_cores(lane, cpus)
        lines.append(
            f"{lane} lane, cores {span(lane_cpus)}:"
            f" {lane_busy(lane, lane_cpus).status()}"
        )
        held = slot_text(lane)
        if held is not None:
            jobs += 1
            holder, about = Holder.parse(held), fields(held)
            kept = about.get("alone") and alone_keeps_all()
            lines.append(
                f"  running for {ago(holder)}: {doing(held)}, {holder.session},"
                f" on cores {about.get('cores', '?')}{usual(held)}"
                + (", --alone: no other job starts until it ends" if kept else "")
            )
        shared = slot_text(lane, "share")
        if shared is not None:
            jobs += 1
            sharer, about = Holder.parse(shared), fields(shared)
            lines.append(
                f"  sharing at nice {SHARE_NICE} for {ago(sharer)}: {doing(shared)},"
                f" {sharer.session}, on cores {about.get('cores', '?')},"
                f" {about.get('jobs', '?')} cargo jobs{usual(shared)}"
            )
        for place, (_, text) in enumerate(fifo.ahead(lane_folder(lane), None), 1):
            jobs += 1
            holder, about = Holder.parse(text), fields(text)
            where = ", at the front" if about.get("front") else ""
            where += " as --few-seconds" if about.get("quick") else ""
            alone = about.get("alone") and alone_keeps_all()
            where += " as --alone" if alone else ""
            found = apart_from(lane, True) if alone else None
            after = ""
            if found is not None:
                after = (
                    f"; it starts only after the {found.lane} lane's job,"
                    f" {found.job()}, ends"
                )
            lines.append(
                f"  {place}. waiting for {ago(holder)}{where}: {doing(text)},"
                f" {holder.session}{usual(text)}{after}"
            )
    if jobs and not cores.pinnable():
        lines.append(UNPINNED)
    return "\n".join(lines)


def jobs_now():
    """(running, waiting): how many jobs run now in every lane, holders and sharers
    and --few-seconds jobs run outside the queue whose heavy lives (by the record,
    since they take no slot), and how many wait in every lane."""
    running = sum(slot_text(lane, name) is not None for lane in LANES for name in SLOTS)
    running += sum(
        job.get("how") == "outside"
        and job.get("at_end") is None
        and heavyjobs.running(job)
        for job in heavyjobs.jobs(base())
    )
    return running, len(waiting_since())


def waiting_since():
    """Each live waiter, in every lane, as (its lane, when it joined the queue in epoch
    seconds, or None when its entry's time can't be read)."""
    found = []
    for lane in LANES:
        for _, text in fifo.ahead(lane_folder(lane), None):
            try:
                joined = datetime.fromisoformat(Holder.parse(text).since).timestamp()
            except ValueError:
                joined = None
            found.append((lane, joined))
    return found
