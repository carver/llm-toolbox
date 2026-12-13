"""Find processes by name or command line, never counting the caller.

`pkill -f PATTERN` and `pgrep -f PATTERN` also match the shell that runs
them, because the pattern is in that shell's own command line. Everything
here skips the current process and all its ancestors.
"""

import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import procinfo

NONE_MATCHED = 1
SEVERAL_MATCHED = 2
UNLISTED = 5  # the processes couldn't be listed well enough to spare the caller's
LISTED_CHARS = 200
LISTED_HEAD = 80  # of those, the command line's start
LISTED_CONTEXT = 40  # on each side of the match


def _status(pid: int) -> procinfo.Status | None:
    try:
        return procinfo.status(pid)
    except OSError:
        return None


def elapsed(pid: int) -> float | None:
    """Seconds since `pid` started, or None if it is gone."""
    status = _status(pid)
    return None if status is None else status.age


def parent_of(pid: int) -> int | None:
    status = _status(pid)
    return None if status is None else status.parent


def parents(
    pid: int, listed: dict[int, procinfo.Process] | None = None
) -> Iterator[int]:
    """`pid`'s parent, then its parent's, and so on up the tree, stopping at a loop or
    a process `listed` (by default a fresh listing) lacks."""
    listed = procinfo.processes() if listed is None else listed
    seen = {pid}
    while (process := listed.get(pid)) and (parent := process.parent):
        if parent in seen:
            break
        yield parent
        seen.add(parent)
        pid = parent


def clock(seconds: float) -> str:
    """Like ps's etime: MM:SS, H:MM:SS, or D-HH:MM:SS."""
    rest = int(seconds)
    days, rest = divmod(rest, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}-{hours:02}:{minutes:02}:{secs:02}"
    if hours:
        return f"{hours}:{minutes:02}:{secs:02}"
    return f"{minutes:02}:{secs:02}"


def ancestors(pid: int) -> set[int]:
    return procinfo.ancestors(pid, procinfo.processes())


def running_in(folder: Path) -> dict[int, str]:
    """pid -> command line of each process we can read whose current directory or
    executable is `folder` or inside it, even after that was deleted. Never the
    caller, its ancestors, or its pipeline siblings (`wt-ship | tee`): processes in
    the caller's group whose parent is one of its ancestors."""
    listed = procinfo.processes()
    mine = procinfo.ancestors(os.getpid(), listed)
    group = os.getpgrp()
    found = {}
    working = procinfo.inside(folder)
    for pid, process in listed.items():
        if pid in mine or process.parent is None:
            continue
        if process.group == group and process.parent in mine:
            continue
        if pid in working:
            found[pid] = process.cmdline
    return found


def processes() -> dict[int, tuple[str, str]]:
    """pid -> (name, full command line) for every process we can see."""
    return {pid: (p.name, p.cmdline) for pid, p in procinfo.processes().items()}


def matches(pattern: str, full: bool) -> dict[int, str]:
    """pid -> command line of every match: exact name, or with `full` a regex
    over the command line. Never the caller or its ancestors."""
    regex = re.compile(pattern) if full else None
    listed = procinfo.processes()
    skip = procinfo.ancestors(os.getpid(), listed)
    return {
        pid: process.cmdline
        for pid, process in listed.items()
        if pid not in skip
        and (regex.search(process.cmdline) if regex else process.name == pattern)
    }


def started_by_notes(found: dict[int, str]) -> dict[int, str]:
    """pid -> "  (started by PID)" for each match that another match started, directly
    or further up its tree, naming the nearest; "" for the rest. The usual case is a job
    and the wrapper shell that launched it, `bash -c "... job ..."`, whose own command
    line matches too."""
    listed = procinfo.processes()
    notes = {}
    for pid in found:
        starter = next((p for p in parents(pid, listed) if p in found), None)
        notes[pid] = f"  (started by {starter})" if starter else ""
    return notes


def shortened(cmdline: str, pattern: str, full: bool) -> str:
    """`cmdline` short enough to list: whole if it fits, else its start and,
    with `full`, the text around the match, so each line shows why it matched.
    Newlines and tabs become spaces, so each process stays on one line."""
    cmdline = re.sub(r"[\r\n\t]+", " ", cmdline)
    if len(cmdline) <= LISTED_CHARS:
        return cmdline
    note = f"…[{len(cmdline)} chars]"
    found = re.search(pattern, cmdline) if full else None
    if found is None or found.end() <= LISTED_HEAD:
        return cmdline[:LISTED_CHARS] + note
    start = max(found.start() - LISTED_CONTEXT, LISTED_HEAD)
    end = min(
        found.end() + LISTED_CONTEXT, len(cmdline), start + LISTED_CHARS - LISTED_HEAD
    )
    gap = "…" if start > LISTED_HEAD else ""
    return cmdline[:LISTED_HEAD] + gap + cmdline[start:end] + note


def none_matched(pattern: str, prog: str, full: bool) -> int:
    """Says nothing matched, on stderr, and returns the exit status for it. A name that
    matches nothing but would match command lines with -f gets those listed: a common
    slip is passing a command line without -f."""
    print(f"{prog}: no process matches {pattern!r}", file=sys.stderr)
    if not full:
        try:
            would = matches(pattern, full=True)
        except re.error:
            would = {}
        if would:
            print(
                f"{prog}: without -f the pattern is an exact process name;"
                " with -f it would match:",
                file=sys.stderr,
            )
            for pid, cmdline in sorted(would.items()):
                print(f"  {pid}  {shortened(cmdline, pattern, True)}", file=sys.stderr)
    return NONE_MATCHED


def exactly_one(pattern: str, full: bool, prog: str) -> tuple[int, str] | int:
    """The single match as (pid, command line), or, after explaining on
    stderr, the exit status for none (NONE_MATCHED) or several (SEVERAL_MATCHED)."""
    found = matches(pattern, full)
    if not found:
        return none_matched(pattern, prog, full)
    if len(found) > 1:
        print(
            f"{prog}: {len(found)} processes match {pattern!r}; acted on none:",
            file=sys.stderr,
        )
        notes = started_by_notes(found)
        for pid, cmdline in sorted(found.items()):
            print(
                f"  {pid}  {shortened(cmdline, pattern, full)}{notes[pid]}",
                file=sys.stderr,
            )
        if full and any(notes.values()):  # a wrapper shell matches only by command line
            print(
                f"{prog}: a match started by another is usually a job and the shell that"
                " launched it; anchor the pattern with ^ to the command you mean"
                " (-f '^python3 job.py'), or start jobs with bgrun and use the PID it prints",
                file=sys.stderr,
            )
        return SEVERAL_MATCHED
    ((pid, cmdline),) = found.items()
    return pid, cmdline


def command_line(pid: int) -> str | None:
    return processes().get(pid, (None, None))[1]


def running(pid: int) -> bool:
    """Whether `pid` still runs. A zombie has exited and only waits for its parent to reap it."""
    status = _status(pid)
    return status is not None and status.state != procinfo.ZOMBIE


def wait_gone(pid: int, seconds: float | None, interval: float = 0.05) -> bool:
    """Waits for `pid` to exit; `None` waits forever. False on timeout. Between two
    looks at its state, which may cost a ps (procinfo.STATUS_INTERVAL), each poll only
    asks whether the pid exists at all, which a zombie still does."""
    deadline = None if seconds is None else time.monotonic() + seconds
    look = 0.0
    while _exists(pid):
        if time.monotonic() >= look:
            if not running(pid):
                break
            look = time.monotonic() + procinfo.STATUS_INTERVAL
        if deadline is not None and time.monotonic() > deadline:
            return False
        time.sleep(interval)
    return True


def _exists(pid: int) -> bool:
    """Whether there is a process `pid`, zombie or not, asked with getpgid rather than
    `kill -0`, which signal_guard_testing.py would refuse once the pid is gone."""
    try:
        os.getpgid(pid)
    except PermissionError:  # another session's, where a system hides it
        return True
    except OSError:  # no such process, or no such pid (a negative one)
        return False
    return True
