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
# What a script's process is named for where procinfo.NAMES_SCRIPTS is false.
BY_INTERPRETER = "its interpreter (Python, bash, uv)"
SEVERAL_MATCHED = 2
UNLISTED = 5  # the processes couldn't be listed well enough to spare the caller's
LISTED_CHARS = 200
LISTED_HEAD = 80  # of those, the command line's start
LISTED_CONTEXT = 40  # on each side of the match


def elapsed(pid: int) -> float | None:
    """Seconds since `pid` started, or None if it is gone or can't be read."""
    try:
        status = procinfo.status(pid)
    except OSError:
        return None
    return None if status is None else status.age


def parents(pid: int, listed: dict[int, procinfo.Process]) -> Iterator[int]:
    """`pid`'s parent, then its parent's, and so on up the tree, stopping at a loop or
    a process `listed` lacks."""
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


def matches(
    pattern: str, full: bool, listed: dict[int, procinfo.Process]
) -> dict[int, str]:
    """pid -> command line of every match in `listed`: exact name, or with `full` a
    regex over the command line. Never the caller or its ancestors."""
    regex = re.compile(pattern) if full else None
    skip = procinfo.ancestors(os.getpid(), listed)
    return {
        pid: process.cmdline
        for pid, process in listed.items()
        if pid not in skip
        and (regex.search(process.cmdline) if regex else process.name == pattern)
    }


def started_by_notes(
    found: dict[int, str], listed: dict[int, procinfo.Process]
) -> dict[int, str]:
    """pid -> "  (started by PID)" for each match that another match started, directly
    or further up its tree in `listed`, naming the nearest; "" for the rest. The usual
    case is a job and the wrapper shell that launched it, `bash -c "... job ..."`,
    whose own command line matches too."""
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


def none_matched(
    pattern: str, prog: str, full: bool, listed: dict[int, procinfo.Process]
) -> int:
    """Says nothing in `listed` matched, on stderr, and returns the exit status for it.
    A name that matches nothing but would match command lines with -f gets those
    listed: a common slip is passing a command line without -f. Where a script goes
    by its interpreter's name (procinfo.NAMES_SCRIPTS), a name gets a line saying
    so, since the script's own name is the other one that matches nothing."""
    print(f"{prog}: no process matches {pattern!r}", file=sys.stderr)
    if not full:
        try:
            would = matches(pattern, True, listed)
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
        if not procinfo.NAMES_SCRIPTS:
            print(
                f"{prog}: a script's process is named for {BY_INTERPRETER} here,"
                " not for the script: match it with -f",
                file=sys.stderr,
            )
    return NONE_MATCHED


def exactly_one(pattern: str, full: bool, prog: str) -> tuple[int, str] | int:
    """The single match as (pid, command line), from one listing, or, after explaining
    on stderr, the exit status for none (NONE_MATCHED) or several (SEVERAL_MATCHED)."""
    listed = procinfo.processes()
    found = matches(pattern, full, listed)
    if not found:
        return none_matched(pattern, prog, full, listed)
    if len(found) > 1:
        print(
            f"{prog}: {len(found)} processes match {pattern!r}; acted on none:",
            file=sys.stderr,
        )
        notes = started_by_notes(found, listed)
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
    """Whether `pid` still runs. A zombie has exited and only waits for its parent to
    reap it. A state that can't be read (a ps that failed) counts as running while the
    pid exists: only a definite "no such process" or zombie means it's gone."""
    try:
        status = procinfo.status(pid)
    except OSError:
        return procinfo.exists(pid)
    return status is not None and status.state != procinfo.ZOMBIE


def wait_gone(pid: int, seconds: float | None, interval: float = 0.05) -> bool:
    """Waits for `pid` to exit; `None` waits forever. False on timeout. Between two
    looks at its state, which may cost a ps (procinfo.STATUS_INTERVAL), each poll only
    asks whether the pid exists at all, which a zombie still does."""
    deadline = None if seconds is None else time.monotonic() + seconds
    look = 0.0
    while procinfo.exists(pid):
        if time.monotonic() >= look:
            if not running(pid):
                break
            look = time.monotonic() + procinfo.STATUS_INTERVAL
        if deadline is not None and time.monotonic() > deadline:
            return False
        time.sleep(interval)
    return True
