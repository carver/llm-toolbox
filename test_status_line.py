"""status-line: Claude Code's status line, the session's context size and then
machine-speed's line. The tests run the tool as a process; machine-speed reads the
state conftest gives each test, written as test_machine_speed.py's `cron` writes it."""

import json
import os
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
TOOL = ROOT / "bin" / "status-line"
sys.path.insert(0, str(ROOT / "lib"))
import machinespeed


def run(stdin, tool=TOOL):
    return subprocess.run(
        [str(tool)],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def session(tokens):
    return json.dumps(
        {"model": {"id": "x"}, "context_window": {"total_input_tokens": tokens}}
    )


def probed(factor):
    path = machinespeed.alert_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    at = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    path.write_text(json.dumps({"readings": [{"at": at, "factor": factor}]}))


@pytest.mark.parametrize(
    ("tokens", "shown"),
    [
        (0, "ctx 0"),
        (999, "ctx 999"),
        (1000, "ctx 1k"),
        (312_499, "ctx 312k"),
        (312_500, "ctx 313k"),
        (999_499, "ctx 999k"),
        (999_500, "ctx 1.0M"),
        (1_240_000, "ctx 1.2M"),
        (1_250_000, "ctx 1.3M"),
        (1_950_000, "ctx 2.0M"),
    ],
)
def test_the_line_leads_with_the_context_size(tokens, shown):
    probed(0.93)
    done = run(session(tokens))
    assert (done.returncode, done.stdout) == (0, f"{shown} · cpu 0.9x\n")


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "not json",
        "[]",
        json.dumps({"model": {"id": "x"}}),
        json.dumps({"context_window": None}),
        json.dumps({"context_window": {"total_input_tokens": None}}),
        json.dumps({"context_window": {"total_input_tokens": "12"}}),
        json.dumps({"context_window": {"total_input_tokens": True}}),
        json.dumps({"context_window": {"total_input_tokens": -5}}),
    ],
)
def test_a_context_size_it_cannot_read_shows_as_unknown(stdin):
    done = run(stdin)
    assert (done.returncode, done.stdout) == (0, "ctx ? · cpu ?\n")


def test_it_runs_the_machine_speed_beside_its_real_file(tmp_path):
    """Installed, status-line is a symlink in ~/.local/bin; machine-speed is found
    beside the file it links to, and a machine-speed that fails shows `cpu ?`."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shutil.copy(TOOL, bin_dir / "status-line")
    fake = bin_dir / "machine-speed"
    fake.write_text("#!/bin/sh\necho 'cpu 0.5x'\n")
    fake.chmod(0o755)
    link = tmp_path / "status-line"
    link.symlink_to(bin_dir / "status-line")
    assert run(session(2000), link).stdout == "ctx 2k · cpu 0.5x\n"

    fake.write_text("#!/bin/sh\necho 'cpu 0.5x'\nexit 1\n")
    assert run(session(2000), link).stdout == "ctx 2k · cpu ?\n"
    fake.write_text("#!/bin/sh\nexit 0\n")
    assert run(session(2000), link).stdout == "ctx 2k · cpu ?\n"
    os.remove(fake)
    assert run(session(2000), link).stdout == "ctx 2k · cpu ?\n"
