"""conftest.py's macOS known-failures list and its `linux_only` marker, run on small
projects of their own beside a copy of conftest.py, with the platform set through
CONFTEST_PLATFORM. On macOS a listed test is xfail(strict=True): a failure is
expected, a pass fails the run. A listed id that matches no collected test fails the
run on every platform, unless pytest was given paths to collect."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent

TESTS = """\
from conftest import linux_only


def test_fails():
    assert False


def test_passes():
    pass


@linux_only("needs PID namespaces")
def test_of_namespaces():
    pass
"""

OTHER = """\
def test_other():
    pass
"""


class Project:
    """A folder holding a copy of conftest.py, test_inner.py and test_other.py, where
    `run` writes the known-failures list and runs pytest."""

    def __init__(self, folder: Path):
        self.folder = folder / "project"
        self.folder.mkdir()
        (self.folder / "conftest.py").write_text((ROOT / "conftest.py").read_text())
        (self.folder / "test_inner.py").write_text(TESTS)
        (self.folder / "test_other.py").write_text(OTHER)
        self.basetemp = folder / "basetemp"

    def run(
        self, listed: str | None, *args: str, platform: str = "darwin"
    ) -> subprocess.CompletedProcess:
        """With `listed` None, the project has no list."""
        if listed is not None:
            (self.folder / "macos-known-failures.txt").write_text(listed)
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-rxXfEs",
                "-p",
                "no:cacheprovider",
                f"--basetemp={self.basetemp}",
                *args,
            ],
            cwd=self.folder,
            env={
                **os.environ,
                "PYTHONPATH": str(ROOT),
                "PYTEST_ADDOPTS": "",
                "CONFTEST_PLATFORM": platform,
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


LISTED_FAILING = """\
# What fails on macOS.

## procmatch backend: reads /proc
test_inner.py::test_fails

"""


def test_a_listed_failing_test_is_expected_to_fail_on_macos(project):
    """Comments and blank lines are skipped; the heading above the id is the reason,
    after the list's name."""
    result = project.run(LISTED_FAILING)
    assert result.returncode == 0, result.stdout
    assert "2 passed, 1 skipped, 1 xfailed" in result.stdout
    assert (
        "XFAIL test_inner.py::test_fails - macos-known-failures.txt: procmatch"
        " backend: reads /proc" in result.stdout
    )


def test_without_a_list_every_test_runs_as_usual(project):
    """As in the copies of conftest.py other tests run beside their own tests."""
    result = project.run(None)
    assert result.returncode == 1, result.stdout
    assert "1 failed, 2 passed, 1 skipped" in result.stdout


def test_a_listed_test_runs_as_usual_off_macos(project):
    result = project.run(LISTED_FAILING, platform="linux")
    assert result.returncode == 1, result.stdout
    assert "1 failed, 3 passed" in result.stdout


def test_a_listed_test_that_passes_on_macos_fails_the_run(project):
    result = project.run("## small fixes: a cause\ntest_inner.py::test_passes\n")
    assert result.returncode == 1, result.stdout
    assert "FAILED test_inner.py::test_passes" in result.stdout
    assert "[XPASS(strict)] macos-known-failures.txt: small fixes" in result.stdout


def test_a_line_marked_flaky_may_pass_or_fail_on_macos(project):
    """`# flaky` after the id makes it xfail(strict=False): a pass is XPASS, not a
    failure."""
    result = project.run(
        "## a race: sometimes\n"
        "test_inner.py::test_passes  # flaky\n"
        "test_inner.py::test_fails # flaky: one run in three\n"
    )
    assert result.returncode == 0, result.stdout
    assert "1 passed, 1 skipped, 1 xfailed, 1 xpassed" in result.stdout


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_a_line_that_matches_no_test_fails_the_run(project, platform):
    result = project.run(
        LISTED_FAILING + "test_inner.py::test_renamed\n", platform=platform
    )
    assert result.returncode == 1, result.stdout
    assert "test_inner.py::test_renamed" in result.stdout
    assert "matches no test" in result.stdout


def test_a_line_that_matches_no_test_fails_the_run_under_xdist(project):
    """Each worker collects every test, so the check holds there too, and fails the
    run as a test rather than crash the worker."""
    result = project.run(LISTED_FAILING + "test_inner.py::test_renamed\n", "-n", "2")
    assert result.returncode == 1, result.stdout
    assert "matches no test" in result.stdout
    assert "INTERNALERROR" not in result.stdout + result.stderr
    assert "1 xfailed" in result.stdout


def test_a_test_left_out_by_k_is_not_a_line_that_matches_nothing(project):
    """-k deselects after the list is read, so the listed test still matches."""
    result = project.run(LISTED_FAILING, "-k", "other")
    assert result.returncode == 0, result.stdout
    assert "1 passed" in result.stdout


def test_lines_for_files_not_collected_are_not_checked(project):
    """Given paths, pytest collects only those, so a line for another file can't be
    told from a dead one; it is left alone."""
    result = project.run(LISTED_FAILING + "test_gone.py::test_x\n", "test_other.py")
    assert result.returncode == 0, result.stdout
    assert "1 passed" in result.stdout


def test_linux_only_skips_off_linux_naming_the_reason(project):
    result = project.run("", "-k", "namespaces")
    assert result.returncode == 0, result.stdout
    assert "Linux only: needs PID namespaces" in result.stdout


def test_linux_only_runs_on_linux(project):
    result = project.run("", "-k", "namespaces", platform="linux")
    assert result.returncode == 0, result.stdout
    assert "1 passed" in result.stdout
