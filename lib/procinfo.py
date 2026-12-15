"""What the tools know of processes: names, command lines, parents, states, start
times, and which ones work in a folder.

On Linux each fact is read from /proc (_ProcBackend). Elsewhere (macOS) it comes from
`ps` and `lsof`, run with LC_ALL=C, and ps with TZ=UTC0 (_PsBackend): a listing takes
two calls, one for the fixed-width columns and one for the command lines, since a column
that can hold spaces must come last; a single process's state takes one `ps -p`. The
backend is chosen once, at import, by whether /proc/self/stat exists, and the functions
here ask it.

Each process can be read or not: another user's may hide its facts, and any may exit
mid-read. A fact that can't be read is left out, never guessed, so a caller that
spares some processes (the caller and its ancestors) spares no fewer than it should.
"""

import calendar
import os
import subprocess
from collections.abc import Container, Iterable
from pathlib import Path
from typing import NamedTuple

LINUX = Path("/proc/self/stat").exists()
# Whether a script started through its `#!` line is named for itself, as /proc's comm
# has it. ps names it for its interpreter (`Python`, `bash`, `uv`), so there one name
# covers every script that interpreter runs, and a script's own name matches nothing.
NAMES_SCRIPTS = LINUX
PROC = Path("/proc")
RUNNING, STOPPED, ZOMBIE = "running", "stopped", "zombie"
LSTART = 5  # words in ps's lstart column: Sun Dec 13 22:18:45 2026
# How long a ps may take before it counts as failed. fifo runs one inside its lock,
# so a hung ps would stall every session's queue; a status takes about 6 ms on
# GitHub's macOS runner and a listing of every process tens of ms, so 5 s spares a
# slow ps on a loaded machine yet holds the lock no longer than a waiter waits
# before it names the holder (FIFO_LOCK_SECONDS, 5 by default).
PS_SECONDS = 5.0
MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class Unknown(OSError):
    """The facts at hand can't say what was asked, and a guess could do harm."""


class Process(NamedTuple):
    """One process as a listing shows it."""

    name: str  # the exact name a tool matches
    cmdline: str  # its arguments, joined by spaces; "[name]" when it has none
    parent: int | None  # None when it couldn't be read
    group: int | None
    age: float | None  # seconds since it started, from one clock for the whole listing


class Status(NamedTuple):
    """One process's state, read on its own."""

    parent: int
    group: int
    state: str  # RUNNING, STOPPED or ZOMBIE
    # The same for the process's whole life, and one word. On Linux it is the start
    # in clock ticks since boot, so a reused pid has another; elsewhere the epoch
    # second ps tells (lstart), so a pid reused within a second has the same one, a
    # weaker guarantee lib/fifo.py allows for.
    start: str
    age: float  # seconds since it started


def processes() -> dict[int, Process]:
    """pid -> Process for every process whose name and command line can be read."""
    return _BACKEND.processes()


def exists(pid: int) -> bool:
    """Whether there is a process `pid`: one system call, where status() may spawn a
    ps. A zombie exists on Linux, not on macOS, whose getpgid skips zombies; a caller
    that must tell asks status(). Asked with getpgid rather than `kill -0`, which a
    test's signal_guard_testing.py would refuse once the pid is gone. Never pid 0 or
    below, whose getpgid would ask after the caller's own group or none.

    Only ESRCH, or a pid past the C type, says there is none. Any other failure, EPERM
    (another session's, where a system hides its group) included, counts as a process
    there: a caller reads "none" as gone, and fifo clears a gone holder's slot."""
    if pid <= 0:
        return False
    try:
        os.getpgid(pid)
    except (ProcessLookupError, OverflowError):
        return False
    except OSError:  # EPERM or another failure: a process may be there
        pass
    return True


def children(pid: int) -> list[int]:
    """`pid`'s children, read for `pid` alone: from its /proc/PID/task/*/children, or
    `pgrep -P PID`, never by comparing every process's parent here, where one broken
    test would make every process a child."""
    return _BACKEND.children(pid)


def parents(pid: int, most: int) -> list[tuple[int, str]]:
    """`pid`'s parents, nearest first, as (pid, name) pairs, up to `most` of them,
    ending below pid 2 or at a process that can't be read; a parent whose name can't
    be read is named "?". On Linux each is read on its own, as in /proc; elsewhere
    they come from one listing, which costs less than a ps for each."""
    return _BACKEND.parents(pid, most)


def status(pid: int) -> Status | None:
    """`pid`'s state, or None when there is no such process. Raises OSError when it
    exists but can't be read (a /proc that hides other users', a ps that failed)."""
    return _BACKEND.status(pid)


def ancestors(
    pid: int, listed: dict[int, Process], strict: bool = not LINUX
) -> set[int]:
    """`pid`, its parent, its parent's parent and so on, from `listed`, ending at pid 0
    or a loop. Not `strict`, as on Linux, the walk also ends at a process `listed`
    lacks or couldn't read, as a failed read of /proc has always ended it. Elsewhere
    `listed` is one snapshot of every process, so a missing link means the listing is
    broken: `strict` raises Unknown then, since a caller sparing these processes
    would spare too few."""
    found = {pid}
    while True:
        process = listed.get(pid)
        if process is None:
            if not strict:
                return found
            raise Unknown(f"process {pid} is missing from the list of processes")
        if not process.parent or process.parent in found:
            return found
        found.add(process.parent)
        pid = process.parent


def inside(folder: Path) -> set[int]:
    """The pids of the processes we can read whose current folder or executable is
    `folder` or inside it, even after that was deleted. Without /proc, only the
    caller's own user's processes: lsof is run with `-u UID`."""
    return _BACKEND.inside(folder.resolve())


def using(folder: Path) -> dict[int, list[str]]:
    """pid -> the paths inside `folder` that its current folder or open files point
    at, as real paths, for each process we can read that has any. Without /proc, only
    the caller's own user's processes: lsof is run with `-u UID`."""
    return _BACKEND.using(folder.resolve())


def _state(code: str) -> str:
    """RUNNING, STOPPED or ZOMBIE, from the state letter /proc/PID/stat or ps's stat
    column starts with (ps adds flags after it)."""
    return {"Z": ZOMBIE, "T": STOPPED}.get(code[:1], RUNNING)


class _ProcBackend:
    """Linux: every fact from /proc."""

    status_interval = 0.0  # a status() is two file reads

    def processes(self) -> dict[int, Process]:
        uptime = float((PROC / "uptime").read_bytes().split()[0])
        tick = os.sysconf("SC_CLK_TCK")
        found = {}
        for entry in PROC.iterdir():
            if not entry.name.isdigit():
                continue
            comm = _read(entry / "comm")
            cmdline = _read(entry / "cmdline")
            if comm is None or cmdline is None:
                continue
            name = comm.decode(errors="replace").strip()
            full = (
                cmdline.replace(b"\0", b" ").decode(errors="replace").strip()
                or f"[{name}]"
            )
            fields = _stat_fields(entry.name)
            if fields is None:
                parent = group = age = None
            else:
                parent, group = int(fields[1]), int(fields[2])
                age = max(0.0, uptime - int(fields[19]) / tick)  # field 22, starttime
            found[int(entry.name)] = Process(name, full, parent, group, age)
        return found

    def children(self, pid: int) -> list[int]:
        found = []
        for task in (PROC / str(pid) / "task").glob("*/children"):
            try:
                found += [int(kid) for kid in task.read_text().split()]
            except OSError:
                continue
        return found

    def parents(self, pid: int, most: int) -> list[tuple[int, str]]:
        found = []
        while len(found) < most:
            fields = _stat_fields(pid)
            if fields is None:
                break
            pid = int(fields[1])
            if pid <= 1:
                break
            comm = _read(PROC / str(pid) / "comm")
            name = "?" if comm is None else comm.decode(errors="replace").strip()
            found.append((pid, name))
        return found

    def status(self, pid: int) -> Status | None:
        try:
            stat = (PROC / str(pid) / "stat").read_bytes()
        except (FileNotFoundError, ProcessLookupError):
            return None
        uptime = (PROC / "uptime").read_bytes()  # its failure isn't the process's end
        fields = stat[stat.rindex(b")") + 2 :].split()
        start = fields[19]  # stat field 22, starttime, in clock ticks since boot
        tick = os.sysconf("SC_CLK_TCK")
        age = max(0.0, float(uptime.split()[0]) - int(start) / tick)
        state = _state(fields[0].decode())
        return Status(int(fields[1]), int(fields[2]), state, start.decode(), age)

    def inside(self, folder: Path) -> set[int]:
        return {
            int(entry.name)
            for entry in PROC.iterdir()
            if entry.name.isdigit()
            and _any_inside((entry / "cwd", entry / "exe"), folder)
        }

    def using(self, folder: Path) -> dict[int, list[str]]:
        prefix = f"{folder}/"
        found = {}
        for proc in PROC.iterdir():
            if not proc.name.isdigit():
                continue
            links = [proc / "cwd"]
            try:
                links += list((proc / "fd").iterdir())
            except OSError:
                pass
            targets = []
            for link in links:
                try:
                    target = os.readlink(link)
                except OSError:
                    continue
                if target.startswith(prefix):
                    targets.append(target)
            if targets:
                found[int(proc.name)] = targets
        return found


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _stat_fields(pid: int | str) -> list[bytes] | None:
    """The stat fields after the name, which is in parentheses and may contain spaces or
    ")"."""
    stat = _read(PROC / str(pid) / "stat")
    return None if stat is None else stat[stat.rindex(b")") + 2 :].split()


def _any_inside(links: Iterable[Path], folder: Path) -> bool:
    for link in links:
        try:
            target = os.readlink(link)
        except OSError:  # another user's, exited mid-scan, or a kernel thread
            continue
        if Path(target.removesuffix(" (deleted)")).is_relative_to(folder):
            return True
    return False


class _PsBackend:
    """Without /proc (macOS): ps and lsof, in the C locale."""

    # Each status() spawns a ps, about 4 ms of CPU on GitHub's macOS runner, so a poll
    # leaves this many seconds between two.
    status_interval = 1.0

    def processes(self) -> dict[int, Process]:
        return parse_listing(
            _ps("-ax", "-o", "pid=,ppid=,pgid=,stat=,etime=,lstart=,ucomm="),
            _ps("-ax", "-ww", "-o", "pid=,lstart=,args="),
        )

    def children(self, pid: int) -> list[int]:
        done = subprocess.run(
            ["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False
        )
        return [int(kid) for kid in done.stdout.split()]

    def parents(self, pid: int, most: int) -> list[tuple[int, str]]:
        listed = self.processes()
        found: list[tuple[int, str]] = []
        while len(found) < most and pid in listed:
            parent = listed[pid].parent
            if parent is None or parent <= 1:
                break
            known = listed.get(parent)
            found.append((parent, "?" if known is None else known.name))
            pid = parent
        return found

    def status(self, pid: int) -> Status | None:
        try:
            text = _ps("-p", str(pid), "-o", "ppid=,pgid=,stat=,etime=,lstart=")
        except Unknown:
            # getpgid says there is no such process, which on macOS includes a
            # zombie, one that has ended. So the failed ps hides nothing.
            if not exists(pid):
                return None
            raise
        return parse_status(text)

    def inside(self, folder: Path) -> set[int]:
        return {
            pid
            for pid, paths in _lsof("-u", str(os.getuid()), "-d", "cwd,txt").items()
            if any(Path(path).is_relative_to(folder) for path in paths)
        }

    def using(self, folder: Path) -> dict[int, list[str]]:
        prefix = f"{folder}/"
        found = {}
        for pid, paths in _lsof("-u", str(os.getuid()), files=True).items():
            if inside := [path for path in paths if path.startswith(prefix)]:
                found[pid] = inside
        return found


def _ps(*args: str) -> str:
    """ps's output, in the C locale and in UTC, so lstart reads the same whatever the
    caller's time zone, with no hour that daylight saving time repeats; "" when it
    found no such process: exit 1 with nothing on either stream, as the runner's
    `ps -p 99998` did. Anything else that isn't exit 0 with output raises Unknown,
    as does a ps that takes over PS_SECONDS: Apple's ps exits 0 printing nothing
    after "Failure calling sysctl" (adv_cmds ps.c), and exits 1 with a message
    from its errx calls."""
    try:
        done = subprocess.run(
            ["ps", *args],
            capture_output=True,
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC0"},
            check=False,
            timeout=PS_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise Unknown(
            f"ps {' '.join(args)} gave no answer in {PS_SECONDS:g} s"
        ) from None
    out = done.stdout.decode(errors="replace")
    err = done.stderr.decode(errors="replace").strip()
    if done.returncode == 1 and not out.strip() and not err:
        return ""
    if done.returncode or not out.strip():
        raise Unknown(
            f"ps {' '.join(args)} exited {done.returncode}:"
            f" {err or 'no output and no reason given'}"
        )
    return out


def parse_listing(fields: str, args: str) -> dict[int, Process]:
    """The processes in two ps listings of every process,
    `-o pid=,ppid=,pgid=,stat=,etime=,lstart=,ucomm=` and
    `-ww -o pid=,lstart=,args=`: those both hold with the same start, since a process
    that started or ended between the two calls has half its facts, and a pid reused
    between them would pair one process's name and parent with another's arguments.
    lstart is five words (`Sun Dec 13 22:18:45 2026`); ucomm comes last because it
    may hold spaces, and ps pads it to its 16 characters. ps writes an argument's
    newline, tab or non-ASCII byte as an escape (`\\012`, `M-...`), and a backslash
    as itself, so each process is one line, and the escapes can't be undone.
    A zombie's args read `<defunct>` and those of a process ps can't read `(NAME)`: as
    on Linux for a process with no arguments, the command line is then `[NAME]`.
    A line that doesn't parse raises Unknown: dropping it could drop an ancestor. So
    does a pid on two lines of one listing: ps prints ucomm unescaped, so a name may
    hold a newline, and the line after it could pose as another process's."""
    command_lines = {}
    for line in args.splitlines():
        if line.strip():
            pid, *start, command = _columns(line, 1 + LSTART)
            command_lines[_once(pid, command_lines)] = (start, command.strip())
    found = {}
    seen: set[int] = set()
    for line in fields.splitlines():
        if not line.strip():
            continue
        pid, parent, group, state, etime, *start, name = _columns(line, 5 + LSTART)
        seen.add(_once(pid, seen))
        started, command = command_lines.get(int(pid), (None, ""))
        if started != start:
            continue
        name = name.rstrip()
        if not command or _state(state) == ZOMBIE or command == f"({name})":
            command = f"[{name}]"
        found[int(pid)] = Process(
            name, command, _number(parent), _number(group), _seconds(etime)
        )
    return found


def parse_status(text: str) -> Status | None:
    """A process's state from `ps -p PID -o ppid=,pgid=,stat=,etime=,lstart=`, None when
    ps printed nothing (no such process), Unknown when what it printed doesn't parse.
    lstart, the start to the second (`Sun Dec 13 22:18:45 2026`, in UTC as _ps runs
    it), comes last because it holds spaces; the start is its epoch second."""
    if not text.strip():
        return None
    parent, group, state, etime, *start, rest = _columns(text, 4 + LSTART)
    if rest.strip():
        raise Unknown(f"ps printed a status that doesn't parse: {text.strip()[:80]!r}")
    return Status(
        _number(parent), _number(group), _state(state), _epoch(start), _seconds(etime)
    )


def _epoch(lstart: list[str]) -> str:
    """lstart's words (`Sun Dec 13 22:18:45 2026`, a UTC time) as epoch seconds, read
    without the locale's names; Unknown when they aren't such a time."""
    _, month, day, clock, year = lstart
    if month not in MONTHS or clock.count(":") != 2:
        raise Unknown(f"ps printed {' '.join(lstart)!r} where a start time belongs")
    hour, minute, second = (_number(part) for part in clock.split(":"))
    moment = (_number(year), MONTHS.index(month) + 1, _number(day))
    return str(calendar.timegm((*moment, hour, minute, second)))


def _columns(line: str, fixed: int) -> list[str]:
    """`line`'s first `fixed` columns, then the rest of it ("" when there is none);
    Unknown when it has fewer."""
    parts = line.split(None, fixed)
    if len(parts) < fixed:
        raise Unknown(f"ps printed a line that doesn't parse: {line.strip()[:80]!r}")
    return parts + [""] * (fixed + 1 - len(parts))


def _once(pid: str, listed: Container[int]) -> int:
    """`pid` as a number, after checking `listed` doesn't hold it yet."""
    number = _number(pid)
    if number in listed:
        raise Unknown(f"ps listed process {number} twice")
    return number


def _number(text: str) -> int:
    """A whole number ps printed; Unknown when it isn't one."""
    if not (text.isascii() and text.isdigit()):
        raise Unknown(f"ps printed {text[:20]!r} where a number belongs")
    return int(text)


def _seconds(etime: str) -> float:
    """ps's etime, [[DD-]HH:]MM:SS, in seconds."""
    days, _, clock = etime.rpartition("-")
    seconds = 0
    for part in clock.split(":"):
        seconds = seconds * 60 + _number(part)
    return float(seconds + _number(days or "0") * 86400)


def _lsof(*args: str, files: bool = False) -> dict[int, list[str]]:
    """`lsof -w -a ARGS -Fpfn`, parsed (parse_lsof), without lsof itself, which lists
    its own folder, inherited from the caller. Any failure raises Unknown, since a
    list cut short would miss processes, except lsof's exit 1 with nothing printed
    on either stream: what it does when the selection finds nothing. It also exits 1
    with a partial list when one of several -p or -u selections finds nothing, and
    with a message on stderr for an error such as an unknown user."""
    lsof = subprocess.Popen(
        ["lsof", "-w", "-a", *args, "-Fpfn"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "LC_ALL": "C"},
    )
    out, err = lsof.communicate()
    if lsof.returncode and (lsof.returncode != 1 or out or err.strip()):
        reason = err.decode(errors="replace").strip().partition("\n")[0]
        raise Unknown(f"lsof exited {lsof.returncode}: {reason or 'no reason given'}")
    found = parse_lsof(out.decode(errors="replace"), files)
    found.pop(lsof.pid, None)
    return found


def parse_lsof(text: str, files: bool = False) -> dict[int, list[str]]:
    """pid -> its current folder and executable, or with `files` its current folder
    and open files (numbered descriptors), from `lsof -Fpfn`: a `p` line starts each
    process, and each file is an `f` line (cwd, txt, a number) then an `n` line, its
    real path. The first txt is the executable; the rest are what it mapped, such as
    dyld and libraries. lsof shows a deleted folder by the path it had."""
    found: dict[int, list[str]] = {}
    pid, fd, executable = None, "", False
    for line in text.splitlines():
        kind, value = line[:1], line[1:]
        if kind == "p":
            pid, executable = int(value), False
            found[pid] = []
        elif kind == "f":
            fd = value
        elif kind == "n" and pid is not None:
            wanted = fd.isdigit() if files else fd == "txt" and not executable
            if fd == "cwd" or wanted:
                found[pid].append(value)
            executable = executable or fd == "txt"
    return found


_BACKEND = _ProcBackend() if LINUX else _PsBackend()
# Seconds a poll should leave between two status() calls.
STATUS_INTERVAL = _BACKEND.status_interval
