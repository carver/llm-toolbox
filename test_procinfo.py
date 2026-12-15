"""procinfo tells the facts of real processes: each checked against what the test
started or against the os module, never against procinfo itself."""

import errno
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import macos_only, tool_first_on_path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lib"))
import procinfo


@pytest.fixture
def child() -> Iterator[subprocess.Popen[bytes]]:
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(300)", "procinfo-marker"]
    )
    yield process
    process.kill()
    process.wait()


def wait_for(condition, what: str, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"{what} within {seconds} s"
        time.sleep(0.02)


def test_the_listing_holds_a_child_with_its_command_line_parent_and_group(
    child,
) -> None:
    wait_for(
        lambda: (
            "procinfo-marker"
            in getattr(procinfo.processes().get(child.pid), "cmdline", "")
        ),
        "the child's command line",
    )
    listed = procinfo.processes()[child.pid]
    assert listed.cmdline.endswith("import time; time.sleep(300) procinfo-marker")
    assert listed.parent == os.getpid()
    assert listed.group == os.getpgrp()
    assert listed.name


def test_the_listing_ages_a_process_from_its_start(child) -> None:
    started = time.monotonic()
    wait_for(lambda: procinfo.processes()[child.pid].age >= 1, "a second to pass", 5)
    listed = procinfo.processes()
    # macOS's ps tells the age in whole seconds.
    assert listed[child.pid].age <= time.monotonic() - started + 1.5
    assert listed[os.getpid()].age >= listed[child.pid].age


def test_the_listing_holds_this_process_with_its_parent_and_group() -> None:
    listed = procinfo.processes()[os.getpid()]
    assert listed.parent == os.getppid()
    assert listed.group == os.getpgrp()


def test_status_tells_running_stopped_and_ended_apart(child) -> None:
    running = procinfo.status(child.pid)
    assert running is not None
    assert (running.parent, running.group) == (os.getpid(), os.getpgrp())
    assert running.state == procinfo.RUNNING
    os.kill(child.pid, signal.SIGSTOP)  # SIGSTOP: the stopped state is what's tested
    wait_for(lambda: procinfo.status(child.pid).state == procinfo.STOPPED, "stopped")
    os.kill(child.pid, signal.SIGKILL)
    wait_for(lambda: procinfo.status(child.pid).state == procinfo.ZOMBIE, "a zombie")
    child.wait()
    assert procinfo.status(child.pid) is None


def test_a_start_stays_the_same_and_the_age_grows_from_the_start(child) -> None:
    started = time.monotonic()
    first = procinfo.status(child.pid)
    wait_for(
        lambda: procinfo.status(child.pid).age >= first.age + 1, "a second to pass"
    )
    later = procinfo.status(child.pid)
    assert later.start == first.start and later.start
    assert later.start.split() == [later.start], "one word, as fifo's holder line needs"
    # macOS's ps tells the age in whole seconds.
    assert later.age <= time.monotonic() - started + 1.5


@macos_only("Linux's start is clock ticks since boot")
def test_a_start_is_the_epoch_second_it_started_whatever_the_callers_time_zone(
    monkeypatch,
) -> None:
    """ps prints lstart in its own time zone, the caller's: a start read under one
    zone must equal one read under another, or one session would take another's
    live holder for one that has ended."""
    before = time.time()
    process = subprocess.Popen(["sleep", "30"])
    after = time.time()
    try:
        monkeypatch.setenv("TZ", "Asia/Kolkata")
        east = procinfo.status(process.pid).start
        monkeypatch.setenv("TZ", "America/New_York")
        west = procinfo.status(process.pid).start
    finally:
        process.kill()
        process.wait()
    assert east == west
    assert int(before) - 1 <= int(east) <= after + 1


def test_status_of_no_such_process_is_none(child) -> None:
    child.kill()
    child.wait()
    assert procinfo.status(child.pid) is None


def test_ancestors_hold_the_pid_its_parent_and_its_parents_parent() -> None:
    listed = procinfo.processes()
    grandparent = listed[os.getppid()].parent
    found = procinfo.ancestors(os.getpid(), listed)
    assert {os.getpid(), os.getppid(), grandparent} <= found


def test_a_child_is_not_among_its_parents_ancestors(child) -> None:
    assert child.pid not in procinfo.ancestors(os.getpid(), procinfo.processes())


def test_an_unlisted_parent_ends_the_walk_on_linux_and_is_an_error_elsewhere() -> None:
    """Linux ends the walk where a read failed, as it always has; without /proc, a
    snapshot that lacks the caller's parent can't say which processes to spare."""
    me = procinfo.processes()[os.getpid()]
    alone = {os.getpid(): me}
    if procinfo.LINUX:
        assert procinfo.ancestors(os.getpid(), alone) == {os.getpid(), os.getppid()}
    else:
        with pytest.raises(procinfo.Unknown):
            procinfo.ancestors(os.getpid(), alone)


def test_a_process_working_in_a_folder_is_inside_it(tmp_path: Path) -> None:
    inner = tmp_path / "tree" / "sub"
    inner.mkdir(parents=True)
    process = subprocess.Popen(["sleep", "30"], cwd=inner)
    try:
        wait_for(
            lambda: process.pid in procinfo.inside(tmp_path / "tree"),
            "the sleep listed",
        )
        assert process.pid not in procinfo.inside(tmp_path / "elsewhere")
    finally:
        process.kill()
        process.wait()


def test_a_hashbang_script_is_named_for_itself_on_linux_and_its_interpreter_elsewhere(
    tmp_path: Path,
) -> None:
    script = tmp_path / "named-script"
    script.write_text("#!/bin/bash\nsleep 300; true\n")
    script.chmod(0o755)
    process = subprocess.Popen([str(script)], start_new_session=True)
    try:
        wait_for(lambda: process.pid in procinfo.processes(), "the script listed")
        name = procinfo.processes()[process.pid].name
        assert name == ("named-script" if procinfo.LINUX else "bash"), name
    finally:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()


# The parsers of ps's output. FIELDS and ARGS are lines GitHub's macOS runner printed
# (2026-12-13) for `ps -ax -o pid=,ppid=,pgid=,stat=,etime=,lstart=,ucomm=` and
# `ps -ax -ww -o pid=,lstart=,args=`, with the padding ps put after a name; lines a
# test builds itself are marked as constructed where they are.

PY = (
    "/opt/homebrew/Cellar/python@3.15/3.15.2/Frameworks/Python.framework/Versions/3.15"
    "/Resources/Python.app/Contents/MacOS/Python"
)
TMP = "/var/folders/jn/h2s6tv791h76hrvb66f711gm0000gn/T/tmpqt_uq6r1"
FIELDS = (
    "    1     0     1 Ss   02:15 Sun Dec 13 23:33:24 2026     launchd         \n"
    " 1788  1538  1001 S<   00:02 Sun Dec 13 23:35:37 2026     bash            \n"
    " 1789  1788  1001 S<   00:02 Sun Dec 13 23:35:37 2026     Python          \n"
    " 1790  1789  1001 S<   00:01 Sun Dec 13 23:35:38 2026     my sleep        \n"
    " 1791  1789  1001 S<   00:01 Sun Dec 13 23:35:38 2026     a) b            \n"
    " 1792  1789  1001 S<   00:01 Sun Dec 13 23:35:38 2026     Python          \n"
    " 1793  1789  1001 T<   00:01 Sun Dec 13 23:35:38 2026     sleep           \n"
    " 1794  1789  1001 Z<   00:01 Sun Dec 13 23:35:38 2026     true            \n"
    " 1846  1789  1001 R<   00:00 Sun Dec 13 23:35:39 2026     ps              \n"
)
ARGS = (
    "    1 Sun Dec 13 23:33:24 2026     /sbin/launchd\n"
    " 1788 Sun Dec 13 23:35:37 2026     /bin/bash -e"
    " /Users/runner/work/_temp/fe9b151c-192b-4491-af28-f8beb7b35161.sh\n"
    f" 1789 Sun Dec 13 23:35:37 2026     {PY} -u probe_macos.py\n"
    f" 1790 Sun Dec 13 23:35:38 2026     {TMP}/my sleep 60\n"
    f" 1791 Sun Dec 13 23:35:38 2026     {TMP}/a) b 60\n"
    f" 1792 Sun Dec 13 23:35:38 2026     {PY} -c import time; time.sleep(60)"
    " a\\012b\\011c\n"
    " 1793 Sun Dec 13 23:35:38 2026     /bin/sleep 60\n"
    " 1794 Sun Dec 13 23:35:38 2026     <defunct>\n"
    " 1847 Sun Dec 13 23:35:39 2026     ps -ax -ww -o pid=,lstart=,args=\n"
)


def test_a_listing_reads_names_with_spaces_and_parentheses() -> None:
    listed = procinfo.parse_listing(FIELDS, ARGS)
    assert listed[1790] == procinfo.Process(
        "my sleep", f"{TMP}/my sleep 60", 1789, 1001, 1.0
    )
    assert listed[1791].name == "a) b"
    assert listed[1] == procinfo.Process("launchd", "/sbin/launchd", 0, 1, 135.0)


def test_a_listing_holds_only_the_processes_both_calls_saw() -> None:
    """1846 is the first call's own ps, gone by the second, and 1847 the second's."""
    assert sorted(procinfo.parse_listing(FIELDS, ARGS)) == [
        1,
        1788,
        1789,
        1790,
        1791,
        1792,
        1793,
        1794,
    ]


def test_a_pid_reused_between_the_two_calls_is_left_out() -> None:
    """Constructed: 1790's second line has another start, as a new process given the
    same pid would."""
    reused = ARGS.replace(
        " 1790 Sun Dec 13 23:35:38 2026", " 1790 Sun Dec 13 23:35:41 2026"
    )
    listed = procinfo.parse_listing(FIELDS, reused)
    assert 1790 not in listed
    assert listed[1791].name == "a) b"


def test_a_zombie_or_a_process_whose_arguments_ps_cant_read_has_its_name_bracketed() -> (
    None
):
    """The second process is constructed: on the runner ps showed every process's
    arguments, other users' included, but prints `(NAME)` for one it can't read."""
    fields = (
        FIELDS + " 1964  1963  1963 S<   00:03 Sun Dec 13 23:35:36 2026     sleep\n"
    )
    args = ARGS + " 1964 Sun Dec 13 23:35:36 2026     (sleep)\n"
    listed = procinfo.parse_listing(fields, args)
    assert listed[1794].cmdline == "[true]"
    assert listed[1964].cmdline == "[sleep]"


def test_an_escaped_newline_stays_on_the_command_line_as_ps_wrote_it() -> None:
    listed = procinfo.parse_listing(FIELDS, ARGS)
    assert listed[1792].cmdline.endswith("time.sleep(60) a\\012b\\011c")


def test_a_long_command_line_is_read_whole() -> None:
    """Constructed: the runner's ps printed a 6000-character argument whole, but the
    test builds its own line rather than hold that one."""
    fields = " 1951  1789  1001 S<   00:01 Sun Dec 13 23:35:38 2026     Python\n"
    args = f" 1951 Sun Dec 13 23:35:38 2026     {PY} -c pass {'L' * 6000}TAIL\n"
    assert procinfo.parse_listing(fields, args)[1951].cmdline.endswith(
        "L" * 6000 + "TAIL"
    )


def test_a_status_reads_state_start_and_age() -> None:
    """The first two as the runner printed them; the third, with days, constructed.
    The start is lstart, which ps prints in UTC here, as epoch seconds: one word."""
    zombie = procinfo.parse_status(
        " 1924  1008 Z<   00:01 Sun Dec 13 23:34:18 2026    \n"
    )
    assert zombie == procinfo.Status(1924, 1008, procinfo.ZOMBIE, "1797204858", 1.0)
    stopped = procinfo.parse_status(
        " 1789  1001 T<   00:01 Sun Dec 13 23:35:38 2026    \n"
    )
    assert stopped.state == procinfo.STOPPED
    old = procinfo.parse_status(" 1 1 Ss 1-02:03:04 Sun Dec  6 22:18:45 2026")
    assert old.age == 86400 + 2 * 3600 + 3 * 60 + 4
    assert old.start == "1796595525"  # 2026-12-06 22:18:45 UTC


@pytest.mark.parametrize(
    "line",
    [
        " 1790  17x9  1001 S<   00:01 Sun Dec 13 23:35:38 2026     my sleep\n",
        " 1790  1789  1001 S<   0x:01 Sun Dec 13 23:35:38 2026     my sleep\n",
        " 1790  1789  1001 S<   00:01 Sun Dec 13\n",
        "garbage\n",
    ],
)
def test_a_listing_line_that_doesnt_parse_is_unknown(line: str) -> None:
    """Constructed lines: a ps column that isn't what it should be can't say which
    processes to spare, so it fails rather than drop or misread the process."""
    with pytest.raises(procinfo.Unknown):
        procinfo.parse_listing(FIELDS + line, ARGS)


def test_an_arguments_line_that_doesnt_parse_is_unknown() -> None:
    with pytest.raises(procinfo.Unknown):
        procinfo.parse_listing(
            FIELDS, ARGS + "x1790 Sun Dec 13 23:35:38 2026     sleep\n"
        )


@pytest.mark.parametrize(
    "text",
    [
        " 1789  10x1 T<   00:01 Sun Dec 13 23:35:38 2026\n",
        " 1789  1001 T<   00:0: Sun Dec 13 23:35:38 2026\n",
        " 1789  1001 T<\n",
        " 1789  1001 T<   00:01 Sun Dex 13 23:35:38 2026\n",
        " 1789  1001 T<   00:01 Sun Dec 13 2x:35:38 2026\n",
    ],
)
def test_a_status_that_doesnt_parse_is_unknown(text: str) -> None:
    with pytest.raises(procinfo.Unknown):
        procinfo.parse_status(text)


def test_a_name_holding_a_newline_and_fields_is_unknown() -> None:
    """ps prints ucomm as it is: on the runner an executable named
    `a\\n4242 1 1 S 1 x` gave its line, ending in `a`, then the line `4242 1 1 S 1 x`
    (captured from a listing without lstart; with it, the first line was as here).
    Sixteen characters can't forge a whole line with lstart in it."""
    forged = (
        " 1949  1924  1949 S<s  00:01 Sun Dec 13 23:34:17 2026     a\n4242 1 1 S 1 x\n"
    )
    with pytest.raises(procinfo.Unknown):
        procinfo.parse_listing(FIELDS + forged, ARGS)


@pytest.mark.parametrize("listing", ["fields", "args"])
def test_a_pid_listed_twice_is_unknown(listing: str) -> None:
    """Constructed: a second line for this test's parent, 1789, as a forged one would
    give it, with parent 1 to end the walk early."""
    fields, args = FIELDS, ARGS
    if listing == "fields":
        fields += " 1789     1     1 S<   00:02 Sun Dec 13 23:35:37 2026     Python\n"
    else:
        args += " 1789 Sun Dec 13 23:35:37 2026     /bin/sh\n"
    with pytest.raises(procinfo.Unknown):
        procinfo.parse_listing(fields, args)


def test_a_strict_walk_of_a_listing_that_lacks_a_link_is_unknown() -> None:
    """The runner's listing lacks 1788's parent, 1538: it held only what the probe
    printed. A walk that isn't strict ends there, as Linux's does."""
    listed = procinfo.parse_listing(FIELDS, ARGS)
    with pytest.raises(procinfo.Unknown):
        procinfo.ancestors(1790, listed, strict=True)
    assert procinfo.ancestors(1790, listed, strict=False) == {1790, 1789, 1788, 1538}


def test_a_status_of_no_such_process_is_none() -> None:
    assert procinfo.parse_status("") is None


def test_procs_status_says_gone_only_when_the_stat_read_does(
    tmp_path, monkeypatch
) -> None:
    """A /proc that has the process's stat but fails on the clock read: the process
    exists, so the failure is an error, never "no such process"."""
    (tmp_path / "4242").mkdir()
    (tmp_path / "4242" / "stat").write_text(
        "4242 (sleep) S 1 4242 4242 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 555 0 0\n"
    )
    monkeypatch.setattr(procinfo, "PROC", tmp_path)

    with pytest.raises(OSError):
        procinfo._ProcBackend().status(4242)
    assert procinfo._ProcBackend().status(4243) is None


def fake_ps(tmp_path, monkeypatch, body: str) -> None:
    """A `ps` first on PATH whose shell script is `body`."""
    tool_first_on_path(tmp_path / "fake-ps", monkeypatch, "ps", f"#!/bin/sh\n{body}\n")


def test_a_ps_that_exits_1_printing_nothing_says_there_is_no_such_process(
    tmp_path, monkeypatch
) -> None:
    """What `ps -p 99998` did on the runner: exit 1, both streams empty."""
    fake_ps(tmp_path, monkeypatch, "exit 1")

    assert procinfo._PsBackend().status(99998) is None


@pytest.mark.parametrize(
    "body",
    [
        "echo 'ps: Failure calling sysctl' >&2; exit 0",
        "exit 0",
        "echo 'ps: illegal option' >&2; exit 1",
        "exit 2",
    ],
    ids=["sysctl-failed-exit-0", "silent-exit-0", "message-exit-1", "exit-2"],
)
def test_a_ps_that_failed_printing_no_status_is_unknown_not_no_such_process(
    tmp_path, monkeypatch, body: str
) -> None:
    """Apple's ps returns 0 after "Failure calling sysctl" (adv_cmds ps.c), and its
    errx paths exit 1 with a message: none of these says the process is gone, and a
    holder read as gone lets a second job into its lane."""
    fake_ps(tmp_path, monkeypatch, body)

    with pytest.raises(procinfo.Unknown):
        procinfo._PsBackend().status(os.getpid())


def test_a_ps_that_failed_for_a_pid_the_system_has_no_process_for_says_none(
    tmp_path, monkeypatch, child
) -> None:
    """macOS's ps fails for a pid past its PID_MAX (99999): on the runner, the tests'
    jobs with pid 999999 read as still running once a failed ps was Unknown.
    getpgid, which the kernel answers, then says there is no such process, so the
    failure says nothing a caller must fear."""
    child.kill()
    child.wait()
    fake_ps(tmp_path, monkeypatch, "echo 'ps: process id too large' >&2; exit 1")

    assert procinfo._PsBackend().status(child.pid) is None
    assert procinfo._PsBackend().status(999999999) is None


def test_a_ps_that_hangs_is_unknown_once_its_time_is_up(tmp_path, monkeypatch) -> None:
    """fifo asks inside its lock: a ps that never answers would stall every queue."""
    fake_ps(tmp_path, monkeypatch, "exec sleep 5")
    monkeypatch.setattr(procinfo, "PS_SECONDS", 0.2)
    began = time.monotonic()

    with pytest.raises(procinfo.Unknown):
        procinfo._PsBackend().status(os.getpid())
    assert time.monotonic() - began < 3


# `lsof -a -u UID -d cwd,txt -Fpfn` as the runner printed it for two processes, with
# its $TMPDIR shortened to /private/var/folders/jn/T; the last line, a mapped
# lib.dylib, is constructed.
LSOF = """\
p1949
fcwd
n/Users/runner/work/llm-toolbox/llm-toolbox
ftxt
n/private/var/folders/jn/T/tmp2sutc0q_/my sleep
ftxt
n/usr/lib/dyld
p1956
fcwd
n/private/var/folders/jn/T/tmp2sutc0q_/gone
ftxt
n/bin/sleep
ftxt
n/usr/lib/dyld
ftxt
n/private/var/folders/jn/T/tmp2sutc0q_/lib.dylib
"""


def test_lsof_gives_each_process_its_folder_and_executable_not_its_libraries() -> None:
    assert procinfo.parse_lsof(LSOF) == {
        1949: [
            "/Users/runner/work/llm-toolbox/llm-toolbox",
            "/private/var/folders/jn/T/tmp2sutc0q_/my sleep",
        ],
        1956: ["/private/var/folders/jn/T/tmp2sutc0q_/gone", "/bin/sleep"],
    }


def test_a_process_exists_while_it_runs_and_a_zombie_only_on_linux(child) -> None:
    assert procinfo.exists(child.pid)
    child.kill()
    wait_for(lambda: procinfo.status(child.pid).state == procinfo.ZOMBIE, "a zombie")
    assert procinfo.exists(child.pid) == procinfo.LINUX
    child.wait()
    assert not procinfo.exists(child.pid)


def test_children_are_this_processs_own_and_not_its_grandchildren() -> None:
    shell = subprocess.Popen(["bash", "-c", "sleep 300 & wait"], start_new_session=True)
    try:
        wait_for(lambda: procinfo.children(shell.pid), "the shell's sleep")
        (sleep,) = procinfo.children(shell.pid)
        assert shell.pid in procinfo.children(os.getpid())
        assert sleep not in procinfo.children(os.getpid())
        assert procinfo.processes()[sleep].parent == shell.pid
    finally:
        os.killpg(shell.pid, signal.SIGKILL)
        shell.wait()


def test_lsof_with_files_gives_the_folder_and_the_open_files_not_the_executable() -> (
    None
):
    # Constructed: two open files, as lsof without -d lists them.
    text = LSOF + "f3\nn/private/var/folders/jn/T/held.txt\nf255\nn/dev/null\n"
    assert procinfo.parse_lsof(text, files=True)[1956] == [
        "/private/var/folders/jn/T/tmp2sutc0q_/gone",
        "/private/var/folders/jn/T/held.txt",
        "/dev/null",
    ]


def test_a_process_with_a_file_open_in_a_folder_is_using_it(tmp_path: Path) -> None:
    held = tmp_path / "tree" / "held.txt"
    held.parent.mkdir()
    with held.open("w") as output:
        process = subprocess.Popen(["sleep", "30"], stdout=output, cwd=tmp_path)
    try:
        wait_for(lambda: process.pid in procinfo.using(tmp_path / "tree"), "the sleep")
        assert procinfo.using(tmp_path / "tree")[process.pid] == [str(held.resolve())]
    finally:
        process.kill()
        process.wait()


def test_pid_0_and_a_pid_too_big_for_the_system_name_no_process() -> None:
    """getpgid(0) is the caller's own group, and a pid past the C type overflows."""
    assert not procinfo.exists(0)
    assert not procinfo.exists(2**80)


def getpgid_failing(monkeypatch, error: OSError) -> None:
    def getpgid(pid: int) -> int:
        raise error

    monkeypatch.setattr(procinfo.os, "getpgid", getpgid)


def test_a_process_whose_group_this_session_may_not_read_exists(monkeypatch) -> None:
    """getpgid's EPERM is a process there, another session's on a system that hides
    its group."""
    getpgid_failing(
        monkeypatch, PermissionError(errno.EPERM, "Operation not permitted")
    )

    assert procinfo.exists(4242)


def test_a_getpgid_that_fails_without_saying_no_such_process_never_reads_as_gone(
    tmp_path, monkeypatch
) -> None:
    """Only ESRCH says there is no process. Any other failure says nothing, so the
    pid counts as there: a failed ps then stays Unknown rather than calling a live
    holder gone, which would let a second job into its lane."""
    getpgid_failing(monkeypatch, OSError(errno.EIO, "Input/output error"))
    fake_ps(tmp_path, monkeypatch, "echo 'ps: process id too large' >&2; exit 1")

    assert procinfo.exists(4242)
    with pytest.raises(procinfo.Unknown):
        procinfo._PsBackend().status(4242)
