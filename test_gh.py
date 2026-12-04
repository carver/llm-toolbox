"""bin/gh, the shim in front of the real gh, run as an agent's shell runs it: found
first on PATH, with a fake real gh after it, a fake cache folder in XDG_CACHE_HOME and
HOME in tmp_path.

gh caches an API response as the raw HTTP dump of it, its status line first
(go-gh's pkg/api/cache.go), in $XDG_CACHE_HOME/gh, else ~/.cache/gh, in folders
named for the first two pairs of the key's hex digits."""

import os
import shutil
import signal
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "bin" / "gh"
CACHED_401 = (
    b"HTTP/1.1 401 Unauthorized\r\nContent-Type: application/json\r\n\r\n"
    b'{"message":"Bad credentials","status":"401"}'
)
CACHED_200 = b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"login":"x"}'

# The real gh, faked: it notes each run in runs.log, with its pid and the cache files
# it finds, then prints its arguments, one per line, then whatever stdin held.
FAKE_GH = """#!/bin/sh
{ echo "run $$"; find "$FAKE_CACHE" -type f | sort; } >> "$FAKE_DIR/runs.log"
for arg in "$@"; do printf '[%s]\\n' "$arg"; done
cat
exit "${FAKE_EXIT:-0}"
"""


def make_fake(folder: Path, body: str = FAKE_GH) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    fake = folder / "gh"
    fake.write_text(body)
    fake.chmod(0o755)
    return folder


def python_only(folder: Path) -> Path:
    """A folder holding only python3, for a PATH with no gh but the shim on it."""
    folder.mkdir()
    (folder / "python3").symlink_to(shutil.which("python3"))
    return folder


class Setup:
    def __init__(self, tmp_path: Path):
        self.tmp = tmp_path
        self.fakes = make_fake(tmp_path / "fakes")
        self.home = tmp_path / "home"
        self.home.mkdir()
        self.cache = tmp_path / "xdg-cache" / "gh"
        self.cache.mkdir(parents=True)
        self.path = [str(SCRIPT.parent), str(self.fakes), os.environ["PATH"]]
        self.env = {
            "PATH": os.pathsep.join(self.path),
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(self.cache.parent),
            "FAKE_DIR": str(self.fakes),
            "FAKE_CACHE": str(self.cache),
        }

    def cached(self, key: str, content: bytes, cache: Path | None = None) -> Path:
        entry = (cache or self.cache) / key[:2] / key[2:4] / key[4:]
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(content)
        return entry

    def log(self) -> list[str]:
        log = self.fakes / "runs.log"
        return log.read_text().splitlines() if log.exists() else []

    def runs(self) -> int:
        return sum(line.startswith("run ") for line in self.log())

    def seen_by_gh(self) -> set[str]:
        """The cache files the fake gh found when it ran."""
        return {line for line in self.log() if not line.startswith("run ")}

    def full_env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k != "LLM_TOOLBOX_GH_SHIM"}
        return {**env, **self.env}

    def run(self, *args: str, input=None, unset=(), **env):
        """Runs the shim with ``args``; ``env`` adds to its environment, and the names
        in ``unset`` are left out of it."""
        merged = {**self.full_env(), **env}
        return subprocess.run(
            [str(SCRIPT), *args],
            env={k: v for k, v in merged.items() if k not in unset},
            stdin=subprocess.DEVNULL if input is None else None,
            input=input,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )


def test_cached_401s_are_deleted_and_the_rest_kept_before_gh_runs(tmp_path):
    setup = Setup(tmp_path)
    entries = [
        setup.cached("ab12cd34", CACHED_401),
        setup.cached("ab12ee99", CACHED_401),
        setup.cached("0099ff00", CACHED_401.replace(b"HTTP/1.1", b"HTTP/2.0")),
    ]
    fresh = setup.cached("ef56aa00", CACHED_200)

    result = setup.run("api", "user")

    assert result.returncode == 0, result.stderr
    assert setup.runs() == 1
    assert setup.seen_by_gh() == {str(fresh)}
    assert not any(entry.exists() for entry in entries)
    assert fresh.read_bytes() == CACHED_200
    assert len(result.stderr.splitlines()) == 1
    assert "3 cached 401" in result.stderr


def test_a_401_outside_an_http_status_line_is_kept(tmp_path):
    setup = Setup(tmp_path)
    kept = [
        setup.cached("ab12cd34", b"HTTPS 401 Unauthorized\r\n\r\n"),
        setup.cached("ab12ee99", b"Status: 401 Unauthorized\r\n\r\n"),
    ]

    result = setup.run("api", "user")

    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert setup.seen_by_gh() == {str(entry) for entry in kept}


def test_a_fifo_in_the_cache_is_passed_over(tmp_path):
    """Opening a FIFO with no writer blocks, so the shim would hang every gh call."""
    setup = Setup(tmp_path)
    fifo = setup.cache / "ab" / "12" / "cd34"
    fifo.parent.mkdir(parents=True)
    os.mkfifo(fifo)
    stale = setup.cached("ef56cd34", CACHED_401)

    result = setup.run("api", "user")

    assert result.returncode == 0, result.stderr
    assert setup.runs() == 1
    assert fifo.exists()
    assert not stale.exists()


def test_gh_runs_when_stderr_is_a_closed_pipe(tmp_path):
    """The shim's note about deleted 401s can't be written; gh runs anyway."""
    setup = Setup(tmp_path)
    stale = setup.cached("ab12cd34", CACHED_401)
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        result = subprocess.run(
            [str(SCRIPT), "api", "user"],
            env=setup.full_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=write_end,
            timeout=15,
            check=False,
        )
    finally:
        os.close(write_end)

    assert result.returncode == 0
    assert setup.runs() == 1
    assert not stale.exists()


def test_gh_dies_of_sigpipe_even_when_the_caller_ignores_it(tmp_path):
    """restore_signals=False passes on the test's ignored SIGPIPE, as a caller that
    ignores it would; gh writing into a closed pipe must still die of it."""
    setup = Setup(tmp_path)
    make_fake(setup.fakes, "#!/bin/sh\necho x\necho x\nexit 0\n")
    read_end, write_end = os.pipe()
    os.close(read_end)
    try:
        shim = subprocess.Popen(
            [str(SCRIPT), "api", "user"],
            env=setup.full_env(),
            stdin=subprocess.DEVNULL,
            stdout=write_end,
            restore_signals=False,
        )
    finally:
        os.close(write_end)

    assert shim.wait(timeout=15) == -signal.SIGPIPE


def test_gh_dies_of_sigxfsz_even_when_the_caller_ignores_it(tmp_path):
    """As for SIGPIPE: a write past the file size limit must end gh with SIGXFSZ."""
    setup = Setup(tmp_path)
    make_fake(
        setup.fakes, f'#!/bin/sh\nulimit -f 0\necho x > "{tmp_path}/big"\nexit 0\n'
    )

    shim = subprocess.Popen(
        [str(SCRIPT), "api", "user"],
        env=setup.full_env(),
        stdin=subprocess.DEVNULL,
        restore_signals=False,
    )

    assert shim.wait(timeout=15) == -signal.SIGXFSZ


def test_with_no_cached_401_it_adds_nothing(tmp_path):
    setup = Setup(tmp_path)
    kept = setup.cached("ef56aa00", CACHED_200)

    result = setup.run("pr", "view", "9")

    assert result.returncode == 0
    assert result.stderr == ""
    assert setup.seen_by_gh() == {str(kept)}


def test_without_xdg_cache_home_the_cache_is_under_home(tmp_path):
    setup = Setup(tmp_path)
    home_cache = setup.home / ".cache" / "gh"
    stale = setup.cached("ab12cd34", CACHED_401, cache=home_cache)
    setup.env["FAKE_CACHE"] = str(home_cache)

    result = setup.run("api", "user", unset={"XDG_CACHE_HOME"})

    assert result.returncode == 0, result.stderr
    assert not stale.exists()
    assert setup.seen_by_gh() == set()


def test_arguments_environment_stdin_output_and_exit_status_pass_through(tmp_path):
    setup = Setup(tmp_path)

    result = setup.run(
        "-h", "with space", "", "--body=a\nb", input='{"body": "x"}', FAKE_EXIT="3"
    )

    assert result.returncode == 3
    assert result.stdout == '[-h]\n[with space]\n[]\n[--body=a\nb]\n{"body": "x"}'
    assert result.stderr == ""


def test_gh_runs_in_the_shims_process_and_its_signal_death_shows(tmp_path):
    setup = Setup(tmp_path)
    pid_file = tmp_path / "gh.pid"
    make_fake(setup.fakes, f'#!/bin/sh\necho $$ > "{pid_file}"\nkill -TERM $$\n')

    shim = subprocess.Popen(
        [str(SCRIPT), "run", "watch"], env=setup.full_env(), stdin=subprocess.DEVNULL
    )

    assert shim.wait(timeout=15) == -signal.SIGTERM
    assert int(pid_file.read_text()) == shim.pid


def test_a_cache_file_it_cannot_delete_is_skipped(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root deletes from a read-only folder")
    setup = Setup(tmp_path)
    stuck = setup.cached("ab12cd34", CACHED_401)
    gone = setup.cached("ef56cd34", CACHED_401)
    stuck.parent.chmod(0o555)
    try:
        result = setup.run("api", "user")
    finally:
        stuck.parent.chmod(0o755)

    assert result.returncode == 0, result.stderr
    assert setup.runs() == 1
    assert stuck.exists()
    assert not gone.exists()
    assert "Traceback" not in result.stderr
    assert "1 cached 401" in result.stderr


def test_a_shim_further_down_path_execs_straight_through(tmp_path):
    """A worktree's bin/gh ahead of the installed one: each would find the other as
    the next gh, but the real gh runs once, and the cache is cleared once."""
    setup = Setup(tmp_path)
    other = tmp_path / "other-shim"
    other.mkdir()
    shutil.copy(SCRIPT, other / "gh")
    linked = tmp_path / "linked-shim"
    linked.mkdir()
    (linked / "gh").symlink_to(SCRIPT)
    setup.env["PATH"] = os.pathsep.join([str(linked), str(other), *setup.path])
    setup.cached("ab12cd34", CACHED_401)

    result = setup.run("api", "user")

    assert result.returncode == 0, result.stderr
    assert result.stdout == "[api]\n[user]\n"
    assert setup.runs() == 1
    assert setup.seen_by_gh() == set()
    assert result.stderr.count("cached 401") == 1


def test_with_no_other_gh_on_path_it_exits_127(tmp_path):
    setup = Setup(tmp_path)
    setup.env["PATH"] = os.pathsep.join(
        [str(SCRIPT.parent), str(python_only(tmp_path / "py"))]
    )

    result = setup.run("api", "user")

    assert result.returncode == 127
    assert setup.runs() == 0
    assert len(result.stderr.splitlines()) == 1
    assert "gh" in result.stderr
