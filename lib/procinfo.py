"""What the tools know of processes: names, command lines, parents, states, start
times, and which ones work in a folder.

On Linux each fact is read from /proc. The backend is chosen once, at import, by
whether /proc/self/stat exists.

Each process can be read or not: another user's may hide its facts, and any may exit
mid-read. A fact that can't be read is left out, never guessed, so a caller that
spares some processes (the caller and its ancestors) spares no fewer than it should.
"""

import os
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

LINUX = Path("/proc/self/stat").exists()
PROC = Path("/proc")
RUNNING, STOPPED, ZOMBIE = "running", "stopped", "zombie"


class Unknown(OSError):
    """The facts at hand can't say what was asked, and a guess could do harm."""


class Process(NamedTuple):
    """One process as a listing shows it."""

    name: str  # the exact name a tool matches
    cmdline: str  # its arguments, joined by spaces; "[name]" when it has none
    parent: int | None  # None when it couldn't be read
    group: int | None


class Status(NamedTuple):
    """One process's state, read on its own."""

    parent: int
    group: int
    state: str  # RUNNING, STOPPED or ZOMBIE
    start: str  # the same for the process's whole life, different for a reused pid
    age: float  # seconds since it started


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _stat_fields(pid: int | str) -> list[bytes] | None:
    """The stat fields after the name, which is in parentheses and may contain spaces or ")"."""
    stat = _read(PROC / str(pid) / "stat")
    return None if stat is None else stat[stat.rindex(b")") + 2 :].split()


def processes() -> dict[int, Process]:
    """pid -> Process for every process whose name and command line can be read."""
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
            cmdline.replace(b"\0", b" ").decode(errors="replace").strip() or f"[{name}]"
        )
        fields = _stat_fields(entry.name)
        parent, group = (None, None) if fields is None else map(int, fields[1:3])
        found[int(entry.name)] = Process(name, full, parent, group)
    return found


def status(pid: int) -> Status | None:
    """`pid`'s state, or None when there is no such process or it can't be read."""
    fields = _stat_fields(pid)
    uptime = _read(PROC / "uptime")
    if fields is None or uptime is None:
        return None
    state = {b"Z": ZOMBIE, b"T": STOPPED}.get(fields[0], RUNNING)
    start = fields[19]  # stat field 22, starttime, in clock ticks since boot
    age = max(0.0, float(uptime.split()[0]) - int(start) / os.sysconf("SC_CLK_TCK"))
    return Status(int(fields[1]), int(fields[2]), state, start.decode(), age)


def ancestors(pid: int, listed: dict[int, Process]) -> set[int]:
    """`pid`, its parent, its parent's parent and so on, from `listed`. The walk ends
    at pid 0 or a loop, and on Linux at a process `listed` lacks or couldn't read,
    as a failed read of /proc has always ended it."""
    found = {pid}
    while (process := listed.get(pid)) and process.parent:
        if process.parent in found:
            break
        found.add(process.parent)
        pid = process.parent
    return found


def inside(folder: Path) -> set[int]:
    """The pids of the processes we can read whose current folder or executable is
    `folder` or inside it, even after that was deleted."""
    folder = folder.resolve()
    return {
        int(entry.name)
        for entry in PROC.iterdir()
        if entry.name.isdigit() and _any_inside((entry / "cwd", entry / "exe"), folder)
    }


def _any_inside(links: Iterable[Path], folder: Path) -> bool:
    for link in links:
        try:
            target = os.readlink(link)
        except OSError:  # another user's, exited mid-scan, or a kernel thread
            continue
        if Path(target.removesuffix(" (deleted)")).is_relative_to(folder):
            return True
    return False
