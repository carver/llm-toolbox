"""Fixtures shared by the tests.

Every test is kept away from the repository pytest was started in: `git rebase
--exec`, `commit -a` and hooks export GIT_DIR, GIT_INDEX_FILE and the like, and a
test's throwaway repo, or the production code under test, would inherit them and
write to the real repository instead. `shell_and_child` starts a wrapper shell and
its job, for the process tools' tests, and `started_child` finds a process's child
by an argument it was started with, and `copied_executable` copies a system program
to run it under another name or path. `wait_until` polls a condition and fails when it
times out. `wait_or_warn` polls one too but, on a busy machine only, warns instead of
failing; it is meant for tests of heavy's queue alone.

On macOS the tests macos-known-failures.txt lists are expected to fail (see
`pytest_collection_modifyitems`), `linux_only` skips a test everywhere but Linux, and
`macos_only` everywhere but macOS. `ps_without_the_callers_parent` and `failing_lsof`
put a broken `ps` or `lsof` first on PATH, for the tests of how the process tools
fail where those are their only source, and `ps_calls` one that logs its calls.
`unreadable_processes` gives a tool run in a test a lib/procinfo.py whose status()
always fails, as a broken ps would make it.

The commit hook runs the suite in a copy of the index outside any git checkout, so a test
that needs a repository makes its own rather than reading this one's."""

import os
import re
import shutil
import signal
import subprocess
import sys
import time
import warnings
from pathlib import Path
from typing import NamedTuple

import pytest

from leftover_processes import (  # noqa: F401  autouse fixtures, registered by import
    _leftover_processes_of_module,
    _leftover_processes_of_test,
)

# Not all of these are repo-local, but each can send a git call elsewhere.
ALWAYS_UNSET = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_CEILING_DIRECTORIES",
    "GIT_CONFIG",
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_PREFIX",
    "GIT_REFLOG_ACTION",
    "GIT_EXEC_PATH",
}
CONFIG_PAIR = re.compile(r"GIT_CONFIG_(KEY|VALUE)_\d+")


def repo_local_vars():
    """The variables git itself lists as repo-local, plus ALWAYS_UNSET."""
    listed = subprocess.run(
        ["git", "rev-parse", "--local-env-vars"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    return ALWAYS_UNSET | set(listed)


REPO_VARS = repo_local_vars()


def redirects_git(name):
    return name in REPO_VARS or bool(CONFIG_PAIR.fullmatch(name))


def without_repo_vars(env):
    """`env` minus every variable that could point git at another repository."""
    return {k: v for k, v in env.items() if not redirects_git(k)}


def running_platform():
    """sys.platform, or $CONFTEST_PLATFORM, which test_macos_known_failures.py sets to
    try the list and `linux_only` on a platform other than its own."""
    return os.environ.get("CONFTEST_PLATFORM") or sys.platform


def linux_only(reason):
    """A mark that skips the test on any platform but Linux: for a test of something
    with no equivalent elsewhere, such as PID namespaces, rather than one that fails
    on macOS for now, which goes in macos-known-failures.txt."""
    return pytest.mark.skipif(
        running_platform() != "linux", reason=f"Linux only: {reason}"
    )


def macos_only(reason):
    """A mark that skips the test on any platform but macOS: for a test of the `ps`
    and `lsof` the process tools read there, in place of Linux's /proc, or of a
    tool's "Linux only" refusal."""
    return pytest.mark.skipif(
        running_platform() != "darwin", reason=f"macOS only: {reason}"
    )


def tool_first_on_path(folder, monkeypatch, name, script):
    """Puts an executable `name` holding `script` first on PATH, in `folder`."""
    folder.mkdir()
    tool = folder / name
    tool.write_text(script)
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")


@pytest.fixture
def ps_without_the_callers_parent(tmp_path, monkeypatch):
    """A `ps` that runs the real one and leaves out the line of its caller's parent,
    so the listing a tool takes lacks a link of the tool's ancestors."""
    tool_first_on_path(
        tmp_path / "fake-ps",
        monkeypatch,
        "ps",
        "#!/bin/bash\n"
        'grandparent=$(/bin/ps -o ppid= -p "$PPID" | tr -d " ")\n'
        '/bin/ps "$@" | awk -v skip="$grandparent" \'$1 != skip\'\n'
        "exit ${PIPESTATUS[0]}\n",
    )


@pytest.fixture
def ps_calls(tmp_path, monkeypatch):
    """A `ps` that runs the real one and logs its arguments, a line a call, to the
    file it returns: a tool's cost there is the ps calls it makes."""
    log = tmp_path / "ps-calls"
    tool_first_on_path(
        tmp_path / "logged-ps",
        monkeypatch,
        "ps",
        f'#!/bin/sh\necho "$*" >>{log}\nexec /bin/ps "$@"\n',
    )
    return log


@pytest.fixture
def failing_lsof(tmp_path, monkeypatch):
    """An `lsof` that prints one process, then fails, as one cut short would."""
    tool_first_on_path(
        tmp_path / "fake-lsof",
        monkeypatch,
        "lsof",
        "#!/bin/sh\nprintf 'p1\\nfcwd\\nn/\\n'\necho 'lsof: cut short' >&2\nexit 1\n",
    )


@pytest.fixture
def unreadable_processes(tmp_path):
    """Variables that make a Python tool the test runs find procinfo.status() always
    failing, as on macOS when ps does: a sitecustomize.py, which Python imports at
    startup from PYTHONPATH, replaces it before the tool's own code runs."""
    folder = tmp_path / "unreadable-processes"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(Path(__file__).resolve().parent / 'lib')!r})\n"
        "import procinfo\n\n\n"
        "def status(pid):\n"
        "    raise procinfo.Unknown('ps exited 0: no output and no reason given')\n\n\n"
        "procinfo.status = status\n"
    )
    return {"PYTHONPATH": str(folder)}


KNOWN_FAILURES = Path(__file__).with_name("macos-known-failures.txt")


class KnownFailure(NamedTuple):
    reason: str
    strict: bool


def known_failures(path):
    """{node id: KnownFailure} from the list at `path`: a node id a line, under a
    `## ` heading that gives the reason; other `#` lines and blank ones are skipped.
    A comment after the id that starts `# flaky` marks a test that passes on some
    runs, which can't be strict. No file, no list, as for the copies of this file
    other tests run: a list lost from the repo turns the macOS job red, its tests
    failing there unexpected."""
    found, reason = {}, ""
    if not path.exists():
        return found
    for line in path.read_text().splitlines():
        line = line.strip()
        if line.startswith("## "):
            reason = line[3:]
        elif line and not line.startswith("#"):
            nodeid, _, comment = line.partition(" #")
            flaky = comment.strip().startswith("flaky")
            found[nodeid.strip()] = KnownFailure(reason, strict=not flaky)
    return found


class DeadKnownFailures(pytest.Item):
    """Stands in the collection for list lines that match no test, and fails. A test
    item rather than an error raised from the hook: under xdist the hook runs in each
    worker, where an exception crashes the worker instead of reporting."""

    def __init__(self, *, dead, **kwargs):
        super().__init__(**kwargs)
        self.dead = dead

    def runtest(self):
        pytest.fail(
            f"{KNOWN_FAILURES.name}: each of these lines matches no test; rename or"
            " delete it:\n" + "\n".join(f"  {nodeid}" for nodeid in self.dead),
            pytrace=False,
        )

    def reportinfo(self):
        return KNOWN_FAILURES, None, self.name


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    """Marks each test macos-known-failures.txt lists xfail on macOS, strict unless its
    line says flaky. First of the hooks, before -k and -m deselect, so `items` holds
    every test of the files collected, in each xdist worker as in a run without one. A
    line that matches none of them fails the run, unless pytest was given paths, which
    collect only part of the suite. Under -k or -m the check is off too: its own item,
    added here, is deselected with the rest."""
    listed = known_failures(KNOWN_FAILURES)
    if running_platform() == "darwin":
        for item in items:
            if item.nodeid in listed:
                known = listed[item.nodeid]
                reason = f"{KNOWN_FAILURES.name}: {known.reason}"
                item.add_marker(pytest.mark.xfail(strict=known.strict, reason=reason))
    if config.args_source == pytest.Config.ArgsSource.ARGS:
        return
    dead = sorted(set(listed) - {item.nodeid for item in items})
    if dead:
        items.append(
            DeadKnownFailures.from_parent(session, name=KNOWN_FAILURES.name, dead=dead)
        )


def path_without(tool, path=None):
    """`path` (default: this process's PATH) without the folders that hold an
    executable named `tool`, so a tool that looks for it there can't find it."""
    dirs = (os.environ["PATH"] if path is None else path).split(os.pathsep)
    return os.pathsep.join(d for d in dirs if not Path(d, tool).exists())


# Set when an agent commits; a test's pre-commit hook would rerun the suite. CHECK_BASE
# names a commit of the repo being committed, which the gate hands the suite's own check,
# and CHECK_QUEUE_EXIT asks that check to leave heavy's queue. The hook's line sets
# AGENT_CHECK_AT_COMMIT.
# AGENT_SECRETS_FILE would have each gate a test runs read the machine's real secrets
# file.
AGENT_VARS = (
    "AI_AGENT",
    "AGENT_PRE_COMMIT",
    "AGENT_CHECK_AT_COMMIT",
    "AGENT_SECRETS_FILE",
    "CHECK_BASE",
    "CHECK_QUEUE_EXIT",
)


@pytest.fixture(scope="session", autouse=True)
def no_inherited_repo():
    """Session-wide, so module-wide fixtures that make repos run without these too."""
    with pytest.MonkeyPatch.context() as monkeypatch:
        for name in list(os.environ):
            if redirects_git(name):
                monkeypatch.delenv(name)
        for name in AGENT_VARS:
            monkeypatch.delenv(name, raising=False)
        yield


@pytest.fixture(autouse=True)
def private_scratch_root(tmp_path_factory, monkeypatch):
    """Each test gets a Claude Code temp root of its own, so a gate's refusal in a test
    neither saves a command into a real session's scratchpad nor prunes real ones
    (lib/refused.py)."""
    monkeypatch.setenv("REFUSED_SCRATCH_ROOT", str(tmp_path_factory.mktemp("scratch")))


@pytest.fixture
def refused_session():
    """A session folder under the private scratch root, for a gate's refusal to save
    the command in: (the event fields that name it, the folder refused/ files land in)."""
    session = "5e55a0d-test"
    project = "-home-u-code-repo"
    root = Path(os.environ["REFUSED_SCRATCH_ROOT"]) / f"claude-{os.getuid()}"
    (root / project / session).mkdir(parents=True)
    fields = {
        "session_id": session,
        "transcript_path": f"/home/u/.claude/projects/{project}/{session}.jsonl",
    }
    return fields, root / project / session / "scratchpad" / "refused"


def saved_command(err, folder):
    """The saved file a refusal's stderr names, which must lie in folder: its text."""
    match = re.search(r"the command is in (\S+?\.txt)\b", err)
    assert match, err
    path = Path(match[1])
    assert path.parent == folder
    assert path.stat().st_mode & 0o777 == 0o600
    return path.read_text()


@pytest.fixture(autouse=True)
def private_heavy_queue(tmp_path_factory, monkeypatch):
    """Each test gets a heavy queue of its own whose cores are always quiet, so a test
    that commits through agent-commit-gate neither joins the VM's real queue (behind
    real builds) nor waits on another test's. Its free memory is too little for a job
    to share a lane, so a check waits its turn. HEAVY_SLOT goes too: the suite may be
    running inside a commit check that holds the real slot; and RUSTC_WRAPPER, so a
    test's heavy doesn't start the VM's sccache server."""
    folder = tmp_path_factory.mktemp("heavy")
    (folder / "busy").write_text("0\n")
    (folder / "meminfo").write_text("MemAvailable: 1048576 kB\n")
    monkeypatch.setenv("HEAVY_DIR", str(folder / "queue"))
    monkeypatch.setenv("HEAVY_BUSY", str(folder / "busy"))
    monkeypatch.setenv("HEAVY_MEMINFO", str(folder / "meminfo"))
    monkeypatch.setenv("HEAVY_QUIET_SECONDS", "0")
    monkeypatch.setenv("HEAVY_POLL", "0.01")
    # Perf promises' logs, and llm-toolbox's own promises, which cover every repo:
    # none, unless a test names a file of its own.
    monkeypatch.setenv("PERF_PROMISES_DIR", str(folder / "perf-promises"))
    monkeypatch.setenv("PERF_PROMISES_GLOBAL", str(folder / "no-global-promises.toml"))
    # heavy's probe after a job exits, which a test turns on only to wait for it.
    monkeypatch.setenv("HEAVY_SPEED_AFTER_EXIT", "0")
    for name in ("HEAVY_SLOT", "HEAVY_CORES_USED", "RUSTC_WRAPPER"):
        monkeypatch.delenv(name, raising=False)


def wait_or_warn(condition, what, seconds=20):
    """Poll `condition` until it holds, and return True. When `seconds` pass first,
    fail saying `what` didn't happen; but on a busy machine, its load average above its
    core count, which can stall a subprocess past any deadline, warn instead and
    return False, for the test to end there. It is meant only for tests of heavy's
    queue, since waiting on the machine is what heavy does; any other test's timeout
    should fail."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= deadline:
            message = f"{what} within {seconds} s"
            load, cores = os.getloadavg()[0], os.cpu_count()
            if load <= cores:
                pytest.fail(message)
            warnings.warn(
                f"{message}, on a busy machine (load {load:.1f}, {cores} cores), so"
                " the test ends without judging the rest"
            )
            return False
        time.sleep(0.05)
    return True


def wait_until(condition, what, seconds=60):
    """Poll `condition` until it holds; fail saying `what` didn't happen when `seconds`
    pass first, however busy the machine. For a test that waits on anything but heavy's
    queue, such as a check run outside it; the deadline covers slow process start-up
    under load."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= deadline:
            pytest.fail(f"{what} within {seconds} s")
        time.sleep(0.05)


def copied_executable(program: str, dest: Path) -> Path:
    """Copies the program named `program`, found on PATH, to `dest`, ready to run. On
    macOS it signs the copy ad hoc: macOS 26 kills a copy of an Apple-signed binary
    with SIGKILL as soon as it runs from outside the system folders (GitHub's
    macos-latest runner didn't, an Apple Silicon Mac on 26.7 did)."""
    shutil.copy(shutil.which(program), dest)
    if sys.platform == "darwin":
        subprocess.run(
            ["codesign", "--force", "--sign", "-", str(dest)],
            check=True,
            capture_output=True,
        )
    return dest


def started_child(parent: int, arg: str) -> int:
    """The pid of `parent`'s child that has `arg` as one of its arguments, waiting up
    to 5 seconds for it to start. While a shell sources $BASH_ENV it forks short-lived
    copies of itself to run commands (pgrep, say), and it forks again before exec'ing
    each job; until they exec, those copies have the shell's argv and process name, so
    `arg` must be a whole argument only the real child has, not a piece of the shell's
    command line, and hold no space, since the command line it is looked for in has
    its arguments joined by spaces."""
    lib = str(Path(__file__).resolve().parent / "lib")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    import procinfo

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        kids = procinfo.children(parent)
        listed = procinfo.processes() if kids else {}
        for pid in kids:
            if pid in listed and arg in listed[pid].cmdline.split():
                return pid
        time.sleep(0.01)
    raise AssertionError(
        f"process {parent}'s child with argument {arg!r} never started"
    )


@pytest.fixture
def shell_and_child():
    """Starts `bash -c "python3 ... MARKER; true"` and returns (shell pid, child pid): a
    wrapper shell whose own command line matches whatever its child's does, like the
    shell a background job is started from. Both are killed afterwards."""
    groups = []

    def start(marker):
        shell = subprocess.Popen(
            [
                "bash",
                "-c",
                f"{sys.executable} -c 'import time; time.sleep(300)' {marker}; true",
            ],
            start_new_session=True,
        )
        groups.append(shell)
        return shell.pid, started_child(shell.pid, marker)

    yield start
    for shell in groups:
        os.killpg(shell.pid, signal.SIGKILL)
        shell.wait()
