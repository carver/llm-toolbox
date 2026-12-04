"""Check the tip of a branch with the repo's agent check, in place, as wt-ship does
before it lands or pushes.

An older wt-ship checked each earlier commit too, checked out in turn, and wrote a
marker in the worktree's own git dir naming the branch's tip and the process checking
(lib/fifo.py's Holder: host, PID and start time). Nothing writes one now, but one an
older run left, killed before it put the tip back, still means the work tree may hold
an earlier commit: `marker` reads it, and wt-ship refuses to land until the tip is back.

The caller makes a stop unwind through the check (wt-ship turns SIGTERM, SIGHUP and
SIGINT into SystemExit), which stops the check's process group too. A git command that
fails raises GitError, whose message says which and what git said; wt-ship uses this
module's git() for its own commands too.
"""

import os
import signal
import subprocess
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import NamedTuple

import heavyjobs
import heavyqueue
import passrecord
from fifo import Holder

HOOK_NAME = "agent-pre-commit"
MARKER = "checking-earlier-commits"
# Modes of the entries in a git tree.
EXECUTABLE, LINK, DIRECTORY = "100755", "120000", "040000"
# The links one path may pass through, as Linux's MAXSYMLINKS and git's own
# `cat-file --follow-symlinks` allow; a path that needs more counts as a loop.
MAX_LINKS = 40


class GitError(Exception):
    """A git command failed; the message names it and what git printed."""


def git(*args, check=True, text=True):
    """Run git; with text=False its output stays bytes, for file names that needn't
    be UTF-8."""
    run = subprocess.run(["git", *args], capture_output=True, text=text, check=False)
    if check and run.returncode != 0:
        said = run.stdout + run.stderr
        said = said if text else os.fsdecode(said)
        raise GitError(f"git {' '.join(args)} failed:\n{said}".rstrip())
    return run


def out(*args):
    return git(*args).stdout.strip()


def gate_env():
    """The environment to run agent-commit-gate --run in for a landing's check: as a
    git hook runs it, and never with AGENT_CHECK_AT_COMMIT, which would let the commit
    check stand in for the full one."""
    env = {k: v for k, v in os.environ.items() if k != "AGENT_CHECK_AT_COMMIT"}
    return env | {"AGENT_PRE_COMMIT": "1"}


def run_stoppable(argv, env=None, cwd=None):
    """Run argv to its end, in a process group of its own, and return its exit status.
    When this run is stopped meanwhile, that whole group is stopped too, so no check
    outlives it."""
    process = subprocess.Popen(argv, env=env, cwd=cwd, start_new_session=True)
    try:
        return process.wait()
    except BaseException:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        process.wait()
        raise


def hook_path():
    """Where the repo's agent check lives, whether or not it's there: the hooks
    directory git uses (`core.hooksPath`, else the common git dir's hooks)."""
    # --git-path is relative to the current directory, which may be a subdirectory.
    # No links resolved: a hooks directory that is a link in the work tree is each
    # commit's to follow (holds_check), not the tip's.
    return Path(os.path.abspath(out("rev-parse", "--git-path", "hooks"))) / HOOK_NAME


def runnable(hook):
    return hook.is_file() and os.access(hook, os.X_OK)


def in_tree(hook):
    """The hook's path in the work tree's commits, when the repo keeps its hooks
    there; None when they live outside it, as in .git/hooks."""
    top = Path(out("rev-parse", "--show-toplevel")).resolve()
    try:
        return hook.relative_to(top).as_posix()
    except ValueError:
        return None


def holds_check(commit, path):
    """Whether `path` leads to an executable file in `commit`'s tree, read from git's
    objects alone, since the commit isn't checked out. It walks the path as the file
    system will once the commit is: a link's relative target goes from the link's own
    directory, `..` climbs from where the links so far led, and a link on the way,
    such as a directory link, is followed too, up to MAX_LINKS in all. A link out of
    the tree doesn't count, be its target absolute or one that climbs above the top:
    the commit doesn't hold what it names, which is whatever the machine checking it
    has there."""
    todo = path.split("/")
    walked = []  # the directories the walk is in, from the top, none of them a link
    links = 0
    while todo:
        name = todo.pop(0)
        if name in ("", "."):
            continue
        if name == "..":
            if not walked:
                return False  # above the top of the tree
            walked.pop()
            continue
        here = "/".join([*walked, name])
        mode = entry_mode(commit, here)
        if mode == DIRECTORY:
            walked.append(name)
        elif mode == LINK and links < MAX_LINKS:
            links += 1
            blob = git("cat-file", "blob", f"{commit}:{here}", text=False).stdout
            target = os.fsdecode(blob)  # back to the same bytes when git reads it
            if target.startswith("/"):
                return False
            todo[:0] = target.split("/")
        else:
            # Missing, past MAX_LINKS, or a file, which must end the path.
            return mode == EXECUTABLE and not todo
    return False  # a directory


def entry_mode(commit, path):
    """The mode of the entry at `path` in `commit`'s tree, as ls-tree prints it; None
    when there's none."""
    # --full-tree: ls-tree reads paths relative to the current directory otherwise.
    # --literal-pathspecs: a link's target is a path, never pathspec magic.
    listed = git(
        "--literal-pathspecs", "ls-tree", "--full-tree", commit, "--", path, text=False
    ).stdout.split()
    return listed[0].decode() if listed else None


def dropping_check(upstream, hook):
    """The first commit in upstream..HEAD, oldest first, without the agent check, when
    the repo keeps it in its tree and upstream has it; None otherwise. Such a commit
    would land with nothing to check."""
    path = in_tree(hook)
    if path is None or not holds_check(upstream, path):
        return None
    for sha in out("rev-list", "--reverse", f"{upstream}..HEAD").split():
        if not holds_check(sha, path):
            return sha
    return None


def passed(commit, hook):
    """Whether `commit`'s tree passed the agent check at `hook`, as its bytes are now,
    by agent-commit-gate's record."""
    return passrecord.passed(out("rev-parse", f"{commit}^{{tree}}"), hook)


def unchecked(upstream, hook):
    """The commits in upstream..HEAD, HEAD included, oldest first, whose trees have no
    pass of the agent check at `hook`, as its bytes are now."""
    # rev-list, not log, which a config such as log.showSignature adds lines to.
    commits = out("rev-list", "--reverse", f"{upstream}..HEAD").split()
    return [sha for sha in commits if not passed(sha, hook)]


# The exit status agent-commit-gate --run --no-queue gives a check that needs heavy's
# queue (agent-commit-gate's QUEUE_EXIT).
QUEUE_EXIT = 75
# The seconds this waited for the heavy job a landing's check runs in, for the gate
# to record (agent-commit-gate's WAITED_NAME).
WAITED_NAME = "AGENT_CHECK_WAITED"


class Marker(NamedTuple):
    """The marker an older wt-ship wrote while the work tree held an earlier commit."""

    path: Path
    holder: Holder
    tip: str
    branch: str  # empty for a detached worktree

    def restore_command(self):
        """The command that puts the worktree back at its tip."""
        if self.branch:
            return f"git checkout --force {self.branch}"
        return f"git checkout --force --detach {self.tip}"


def marker_path():
    """The marker's path in this worktree's own git dir; None outside a repository."""
    run = git("rev-parse", "--absolute-git-dir", check=False)
    return Path(run.stdout.strip(), MARKER) if run.returncode == 0 else None


def marker():
    """This worktree's marker; None when there's none or it can't be read."""
    path = marker_path()
    try:
        text = path.read_text() if path else None
    except (OSError, UnicodeDecodeError):
        return None
    if text is None:
        return None
    fields = dict(line.split("=", 1) for line in text.splitlines()[1:] if "=" in line)
    return Marker(
        path, Holder.parse(text), fields.get("tip", ""), fields.get("branch", "")
    )


def head_passes(hook, gate, front=False):
    """Run the agent check at `hook` on HEAD, in place, through `gate --run`, at the
    top of the work tree, as git runs a hook; whether it passed. First with
    --no-queue, which runs a check that needs no build or test, such as a docs-only
    change's, outside heavy's queue; then, when it needs the queue, in a heavy job,
    `front` putting it at the queue's front. The caller made sure no tracked file has
    changes, and that HEAD has the hook."""
    top = out("rev-parse", "--show-toplevel")
    env = gate_env()
    argv = [str(gate), "--run", str(hook)]
    code = run_stoppable([*argv, "--no-queue"], env, cwd=top)
    if code == QUEUE_EXIT:
        return passes_in_a_job(argv, env, top, front)
    return code == 0


def named(sha):
    """A commit as messages name it: its SHA's first 12 digits and its subject."""
    return out("log", "-1", "--format=%h %s", "--abbrev=12", sha)


def passes_in_a_job(argv, env, top, front):
    """Run the check `argv` inside a heavy job, where the gate's run starts at once;
    whether it passed. A queue that can't be used leaves the check to queue for
    itself, as the gate does. One that fails in a job names what ran beside it, from
    heavy's record."""
    print(
        f"It needs heavy's queue, so it runs in a job{' at its front' if front else ''}.",
        flush=True,
    )
    cores = os.sched_getaffinity(0)
    begun = time.time()
    with ExitStack() as stack:
        stack.callback(restore_cores, cores)
        asked = time.monotonic()
        try:
            turn = heavyqueue.turn(command="wt-ship's checks", hint=False, front=front)
            job = stack.enter_context(turn)
        except heavyqueue.QueueError as error:
            print(f"heavy: can't use its queue ({error}), so the check queues alone.")
            job = None
        if job is not None:
            job.pin()
            env = env | {
                key: job.env[key]
                for key in ("HEAVY_SLOT", "CARGO_BUILD_JOBS")
                if key in job.env
            }
            # The gate inside the job starts at once, so it records this wait instead.
            env[WAITED_NAME] = f"{time.monotonic() - asked:.1f}"
        passed = run_stoppable(argv, env, cwd=top) == 0
        if job is not None:
            job.exited(0 if passed else 1)  # a passing run goes into heavy's history
    if job is not None and not passed:
        print_load_beside(begun)
    return passed


def print_load_beside(begun):
    """For a check that failed in this process's heavy job, begun no earlier than
    `begun` and now ended, so on heavy's record with the CPU other work used on its
    cores: any pause of the VM while it ran, then a summary of what ran beside it and
    its heaviest jobs, so a test that ran out of time reads as a pause or load, not a
    flaky test. Nothing here may stop the landing's cleanup: any failure is a one-line
    note."""
    pid = os.getpid()
    paused = print_pauses(begun)
    try:
        lines = heavyjobs.beside(heavyqueue.base(), pid, begun)
    except Exception as error:  # noqa: BLE001 - a bad record mustn't skip cleanup
        print(f"heavy: can't read its record ({type(error).__name__}: {error}).")
        return
    if not lines:
        return
    load = (
        "The check failed in a heavy job; if a test ran past its time limit, load may"
        " be why: say so and run it again before calling the test flaky."
    )
    print(
        *([] if paused else [load]),
        *lines,
        f"`heavy history --overlapping {pid}` lists them all.",
        sep="\n",
        flush=True,
    )


def print_pauses(begun):
    """Say so when the speed probes stopped while the check ran: the VM was most
    likely paused (the host asleep), and tests that timed out on waking say nothing of
    the code. Whether it said so; any failure here is silent."""
    try:
        import machinespeed  # only a failed check needs it

        found = machinespeed.pauses(begun, time.time())
    except Exception:  # noqa: BLE001 - a bad state mustn't skip cleanup
        return False
    for start, end in found:
        print(
            f"The VM looks paused from {heavyjobs.clock(start)} to"
            f" {heavyjobs.clock(end)}, for {heavyjobs.seconds(end - start)}: cron's"
            " 5-minute speed probes stopped. Tests that ran out of time on waking say"
            " nothing of the code: run it again.",
            flush=True,
        )
    return bool(found)


def restore_cores(cores):
    """Give this process back the cores it had before a job pinned it; a failure only
    leaves it on fewer, as on_one_core's does in agent-commit-gate."""
    with suppress(OSError):
        os.sched_setaffinity(0, cores)
