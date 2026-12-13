"""procinfo tells the facts of real processes: each checked against what the test
started or against the os module, never against procinfo itself."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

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
    # macOS's ps tells the age in whole seconds.
    assert later.age <= time.monotonic() - started + 1.5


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
