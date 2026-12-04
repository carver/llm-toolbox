"""cc-settings: the settings and other fields Claude Code's binary describes, found by
name or description. The tests run the tool on a fake binary (--binary)."""

import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent / "bin" / "cc-settings"
FAKE = (
    b'\x00\x01junk autoCompactWindow:ut([x("auto"),Ji()]).describe(\'Auto-compact'
    b" window for this model, in tokens.') more\x00"
    b'autoCompactWindow:n().describe("Auto-compact window for this agent.")\x00'
    b"idleCompaction:M().optional().describe(`Set to false to stop idle compaction.`)"
    b"xy:M().describe('Too short a name to be a field.')\x00"
    b"braced:u({a:n()}).describe('An object field, skipped.')\x00"
    b"effortLevel:B(Q).describe('Persisted effort level.')\xff\xfe"
    b"quoted:n().describe('Can\\'t stop at an escaped quote \\u2014 really.\\nNext.')"
    b"secret:n().describe('@internal An idle compaction flag for the SDK.')\x00"
    b"longOne:n().describe('" + b"word " * 60 + b"end.')\x00"
)


@pytest.fixture
def binary(tmp_path):
    path = tmp_path / "claude"
    path.write_bytes(FAKE)
    return path


def run(*args, env=None):
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
        env=env,
    )


def test_it_prints_every_description_of_a_matching_name(binary):
    done = run("--binary", str(binary), "compactwindow")
    assert done.returncode == 0, done.stderr
    assert done.stdout == (
        "autoCompactWindow: Auto-compact window for this agent.\n"
        "autoCompactWindow: Auto-compact window for this model, in tokens.\n"
    )


def test_it_matches_descriptions_too(binary):
    done = run("--binary", str(binary), "idle|effort level")
    assert done.stdout == (
        "effortLevel: Persisted effort level.\n"
        "idleCompaction: Set to false to stop idle compaction.\n"
    )


def test_a_name_too_short_or_a_type_with_braces_is_no_field(binary):
    assert run("--binary", str(binary), "short a name|object field").returncode == 1


def test_internal_fields_show_only_with_all(binary):
    assert "secret" not in run("--binary", str(binary), "idle").stdout
    shown = run("--binary", str(binary), "--all", "idle").stdout
    assert "secret: @internal An idle compaction flag for the SDK." in shown


def test_escapes_are_read_and_an_escaped_quote_ends_nothing(binary):
    assert run("--binary", str(binary), "quoted").stdout == (
        "quoted: Can't stop at an escaped quote — really. Next.\n"
    )


def test_a_long_description_is_cut_unless_full(binary):
    short = run("--binary", str(binary), "longOne").stdout
    assert short.endswith("…\n") and len(short) <= len("longOne: ") + 201, short
    full = run("--binary", str(binary), "--full", "longOne").stdout
    assert full.endswith("end.\n"), full


def test_a_bad_pattern_is_an_error(binary):
    done = run("--binary", str(binary), "(")
    assert done.returncode == 2 and "bad pattern" in done.stderr


def test_no_claude_on_path_is_an_error(tmp_path):
    done = run("x", env={"PATH": str(tmp_path)})
    assert done.returncode == 2 and "--binary" in done.stderr


def test_no_match_says_so_and_fails(binary):
    done = run("--binary", str(binary), "nothing-like-this")
    assert (done.returncode, done.stdout) == (1, "")
    assert "no field" in done.stderr


def test_a_long_list_is_cut_with_a_count(binary, tmp_path):
    many = b"".join(
        b"field%03d:n().describe('Field number %d.')\x00" % (n, n) for n in range(45)
    )
    binary.write_bytes(many)
    done = run("--binary", str(binary), "field")
    lines = done.stdout.splitlines()
    assert len(lines) == 31, lines
    assert lines[-1] == "... 15 more: narrow the pattern"


def test_a_missing_binary_is_an_error(tmp_path):
    done = run("--binary", str(tmp_path / "gone"), "x")
    assert done.returncode == 2 and "gone" in done.stderr
