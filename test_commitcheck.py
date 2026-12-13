"""lib/commitcheck.py's holds_check: whether a path in a commit's tree leads to an
executable file there, links followed as the file system would follow them once the
commit is checked out. wt-ship's tests cover what a landing does with the answer."""

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "lib"))
import commitcheck

# A file name that isn't UTF-8, as the file system reads it.
LATIN = os.fsdecode(b"caf\xe9")
# Links: each path in the commit, and the target it names.
LINKS = {
    "hooks/latin": f"../bin/{LATIN}",
    "hooks/direct": "../bin/check",
    "hooks/chain": "direct",
    "hooks/via-dir-link": "../tools/check",
    "hooks/up-from-dir-link": "../up/../check",
    # At the top, where /bin/check read as relative, or from the top, is bin/check.
    "absolute": "/bin/check",
    "hooks/above-the-top": "../../bin/check",
    "hooks/to-plain": "../bin/plain",
    "hooks/to-dir": "../bin",
    "hooks/missing": "../bin/gone",
    "hooks/through-a-file": "../bin/check/x",
    "hooks/loop-a": "loop-b",
    "hooks/loop-b": "loop-a",
    "tools": "bin",
    "up": "nested/inner",
    # A chain of 41 links: chain/l0 -> l1 -> ... -> l40 -> ../bin/check.
    **{f"chain/l{n}": f"l{n + 1}" for n in range(40)},
    "chain/l40": "../bin/check",
}


def git(cwd, *args):
    return subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def write(path, text, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def blob(repo, data: bytes) -> str:
    return (
        subprocess.run(
            ["git", "hash-object", "-w", "--stdin"],
            cwd=repo,
            input=data,
            capture_output=True,
            check=True,
        )
        .stdout.decode()
        .strip()
    )


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """A repo and the SHA of its one commit, which holds LINKS and the files they
    name. The commit is built in git's index alone, so the work tree holds none of
    them, and so a file system that refuses a name that isn't UTF-8, as macOS's does,
    still gets the commit; and an executable sits just above the repo, where the link
    above-the-top leads, so reading the machine's files instead of the commit would
    find it."""
    folder = tmp_path_factory.mktemp("tree")
    write(folder / "bin" / "check", "#!/bin/sh\n", 0o755)
    repo = folder / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.com")
    # ls-tree prints such names as they are, not quoted.
    git(repo, "config", "core.quotePath", "false")
    script = blob(repo, b"#!/bin/sh\n")
    entries = [
        (path, mode, script)
        for path, mode in [
            ("bin/check", "100755"),
            (f"bin/{LATIN}", "100755"),
            ("bin/plain", "100644"),
            ("nested/check", "100755"),
            ("nested/inner/file", "100644"),
            ("hooks/real", "100755"),
        ]
    ]
    for path, target in LINKS.items():
        entries.append((path, "120000", blob(repo, os.fsencode(target))))
    subprocess.run(
        ["git", "update-index", "-z", "--index-info"],
        cwd=repo,
        input=b"".join(
            f"{mode} {sha}\t".encode() + os.fsencode(path) + b"\0"
            for path, mode, sha in entries
        ),
        check=True,
    )
    git(repo, "commit", "-qm", "The tree")
    return repo, git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    ("path", "holds"),
    [
        ("hooks/real", True),
        ("hooks/direct", True),
        # A link to a link that leads to the file.
        ("hooks/chain", True),
        # A target whose name isn't UTF-8 reaches git byte for byte.
        ("hooks/latin", True),
        # A directory link on the way is followed too.
        ("hooks/via-dir-link", True),
        # `..` after a directory link climbs from where the link leads, nested/inner,
        # to nested, as the kernel does: nested/check, not a top-level check.
        ("hooks/up-from-dir-link", True),
        # Out of the tree, though the tree has bin/check: an absolute target isn't
        # read from the top, and a climb above the top doesn't stop there. The
        # machine has an executable where above-the-top leads, too.
        ("absolute", False),
        ("hooks/above-the-top", False),
        ("hooks/to-plain", False),
        ("hooks/to-dir", False),
        ("hooks/missing", False),
        ("hooks/through-a-file", False),
        ("hooks/loop-a", False),
        ("hooks/gone", False),
        ("bin", False),
        # 40 links, Linux's limit, then the file.
        ("chain/l1", True),
        # 41 links: one past it.
        ("chain/l0", False),
    ],
)
def test_holds_check_follows_links_within_the_commit(tree, monkeypatch, path, holds):
    repo, commit = tree
    monkeypatch.chdir(repo)

    assert commitcheck.holds_check(commit, path) == holds


def test_holds_check_fails_on_a_commit_git_cant_read(tree, monkeypatch):
    repo, _ = tree
    monkeypatch.chdir(repo)

    with pytest.raises(commitcheck.GitError):
        commitcheck.holds_check("0" * 40, "hooks/real")


def test_holds_check_reads_paths_from_the_top_in_a_subdirectory(tree, monkeypatch):
    repo, commit = tree
    (repo / "sub").mkdir(exist_ok=True)
    monkeypatch.chdir(repo / "sub")

    assert commitcheck.holds_check(commit, "hooks/direct")


BASE = datetime(2026, 12, 4, tzinfo=UTC).timestamp()


def probed_at(monkeypatch, *minutes, cron=True):
    """Probes in the speed file at these minutes past BASE; with cron, machine-speed's
    state holds the newest 10 as its readings, as it keeps them."""
    import machinespeed

    stamps = [datetime.fromtimestamp(BASE + 60 * m, UTC).isoformat() for m in minutes]
    path = machinespeed.speed_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = "\t0.016\t0.016\t-\t0\t0\t1.00\tprobe\t1.00\n"
    path.write_text("".join(stamp + row for stamp in stamps))
    readings = [{"at": stamp, "factor": 1.0} for stamp in stamps[-10:]] if cron else []
    monkeypatch.setattr(machinespeed, "alert_state", lambda: {"readings": readings})


def printed_on_failure(monkeypatch, capsys, begun, now, beside=()):
    """What a check that ran from minute begun to minute now prints as it fails, with
    beside as heavy's lines on what ran beside it."""
    monkeypatch.setattr(commitcheck.heavyjobs, "beside", lambda *a, **k: list(beside))
    monkeypatch.setattr(commitcheck.time, "time", lambda: BASE + 60 * now)
    commitcheck.print_load_beside(BASE + 60 * begun)
    return capsys.readouterr().out


AFTER = tuple(
    range(730, 805, 5)
)  # 15 probes after the gap: the readings hold none before


@pytest.mark.parametrize(
    ("minutes", "now", "lasted"),
    [
        ((0, 5, 10, 15, 730, 735), 736, "11h55m"),
        ((0, 5, 10, 15), 736, "12h01m"),  # no probe since: the gap runs to now
        ((0, 5, 10, 15, *AFTER), 806, "11h55m"),  # older than the readings reach
    ],
)
def test_a_failure_across_a_gap_in_the_probes_says_the_vm_was_paused(
    monkeypatch, capsys, minutes, now, lasted
):
    probed_at(monkeypatch, *minutes)
    out = printed_on_failure(monkeypatch, capsys, 2, now)
    assert "paused" in out and "run it again" in out, out
    assert f"for {lasted}" in out, out


@pytest.mark.parametrize(
    ("minutes", "cron", "begun", "now"),
    [
        ((0, 5, 10, 15, 20, 25, 30), True, 2, 31),  # steady
        ((0, 600), False, 2, 601),  # no cron, as off the sandbox: heavy's probes alone
        ((0, 5, 10, 15, 200, 205, 210), True, 202, 211),  # a gap before the check
    ],
)
def test_no_pause_is_claimed_without_a_gap_while_the_check_ran(
    monkeypatch, capsys, minutes, cron, begun, now
):
    probed_at(monkeypatch, *minutes, cron=cron)
    assert "paused" not in printed_on_failure(monkeypatch, capsys, begun, now)


def test_after_a_pause_the_failure_isnt_put_down_to_load(monkeypatch, capsys):
    beside = ["heavy: 1 job overlapped it (1 at full priority)."]
    probed_at(monkeypatch, 0, 5, 10, 15, 730)
    paused = printed_on_failure(monkeypatch, capsys, 2, 731, beside)
    probed_at(monkeypatch, 0, 5, 10, 15, 20)
    loaded = printed_on_failure(monkeypatch, capsys, 2, 21, beside)

    assert "load may be why" not in paused and beside[0] in paused, paused
    assert "load may be why" in loaded, loaded
