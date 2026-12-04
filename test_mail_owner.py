"""mail-owner sends a mail to the owner through the email skill's send_email.py."""

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parent / "bin" / "mail-owner"
OWNER = "owner@example.com"

# Stands in for send_email.py: records what it was given, then acts on FAKE_SEND.
FAKE_SENDER = textwrap.dedent("""
    import json, os, sys, time
    args = sys.argv[1:]
    body = open(args[args.index("--body-file") + 1]).read()
    with open(os.environ["FAKE_RECORD"], "w") as f:
        json.dump({"args": args, "body": body,
                   "address": os.environ.get("PURELYMAIL_ADDRESS"),
                   "password": os.environ.get("PURELYMAIL_PASSWORD")}, f)
    act = os.environ.get("FAKE_SEND", "ok")
    if not os.environ.get("PURELYMAIL_ADDRESS") or not os.environ.get("PURELYMAIL_PASSWORD"):
        print("PURELYMAIL_ADDRESS / PURELYMAIL_PASSWORD not set. Run setup_credentials.py first.",
              file=sys.stderr)
        sys.exit(1)
    if act == "refused":
        print("Traceback (most recent call last):", file=sys.stderr)
        print("smtplib.SMTPAuthenticationError: (535, b'auth failed')", file=sys.stderr)
        sys.exit(1)
    if act == "mute":
        sys.exit(7)
    if act == "hang":
        time.sleep(30)
    print("Sent to " + ", ".join(args[i + 1] for i, a in enumerate(args) if a == "--to"))
""")


@pytest.fixture
def run(tmp_path):
    sender = tmp_path / "send_email.py"
    sender.write_text(FAKE_SENDER)
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text(f"[llm-toolbox]\n\tnewsEmail = {OWNER}\n")
    record = tmp_path / "record.json"

    def run(subject="Subject", body="the body\n", **env):
        base = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith("PURELYMAIL_")
            and k not in ("BASH_ENV", "AGENT_SECRETS_FILE")
        }
        base |= {
            "HOME": str(tmp_path),
            "GIT_CONFIG_GLOBAL": str(gitconfig),
            "MAIL_OWNER_SENDER": str(sender),
            "FAKE_RECORD": str(record),
            "AGENT_SECRETS_FILE": str(tmp_path / "no-secrets"),
        }
        base |= env
        done = subprocess.run(
            [sys.executable, str(TOOL), subject],
            input=body,
            env=base,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        sent = json.loads(record.read_text()) if record.exists() else None
        return done, sent

    run.tmp = tmp_path
    run.gitconfig = gitconfig
    return run


def creds(**extra):
    return {
        "PURELYMAIL_ADDRESS": "robot@example.com",
        "PURELYMAIL_PASSWORD": "pw",
    } | extra


def test_it_sends_the_subject_and_body_to_the_owner_and_prints_no_address(run):
    done, sent = run("disk full", "it is full\n", **creds())
    assert done.returncode == 0
    assert sent["args"][sent["args"].index("--to") + 1] == OWNER
    assert sent["args"][sent["args"].index("--subject") + 1] == "disk full"
    assert sent["body"] == "it is full\n"
    assert OWNER not in done.stdout + done.stderr


def test_without_an_owner_address_it_sends_nothing(run):
    run.gitconfig.write_text("")
    done, sent = run(**creds())
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: no recipient",
    )
    assert sent is None


def test_without_the_sender_script_it_says_so(run):
    done, _ = run(MAIL_OWNER_SENDER=str(run.tmp / "absent.py"), **creds())
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: no sender",
    )


def test_credentials_missing_from_the_environment_come_from_the_secrets_file(run):
    secrets = run.tmp / "secrets.sh"
    secrets.write_text(
        "export PURELYMAIL_ADDRESS=robot@example.com\nexport PURELYMAIL_PASSWORD='p w'\n"
    )
    done, sent = run(AGENT_SECRETS_FILE=str(secrets))
    assert done.returncode == 0, done.stderr
    assert (sent["address"], sent["password"]) == ("robot@example.com", "p w")


def test_an_empty_secrets_setting_means_no_credentials_not_the_default_file(run):
    done, sent = run(AGENT_SECRETS_FILE="")
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: no credentials",
    )
    assert sent["address"] is None


def test_a_secrets_path_that_is_not_a_regular_file_is_not_read(run):
    fifo = run.tmp / "fifo"
    os.mkfifo(fifo)
    done, _ = run(AGENT_SECRETS_FILE=str(fifo))
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: no credentials",
    )


def test_a_failed_send_names_the_error_class_only(run):
    done, _ = run(FAKE_SEND="refused", **creds())
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: send failed (SMTPAuthenticationError)",
    )


def test_a_send_that_hangs_exits_3_since_it_may_have_gone(run):
    done, _ = run(FAKE_SEND="hang", MAIL_OWNER_TIMEOUT="1", **creds())
    assert (done.returncode, done.stderr.strip()) == (
        3,
        "mail-owner: timed out after 1s: the mail may have gone",
    )


def test_no_subject_is_a_usage_error(run):
    done = subprocess.run(
        [sys.executable, str(TOOL)], capture_output=True, text=True, check=False
    )
    assert done.returncode == 2


def secrets_that_mark_their_reading(run):
    secrets = run.tmp / "secrets.sh"
    secrets.write_text(
        f"touch {run.tmp / 'sourced'}\n"
        "export PURELYMAIL_ADDRESS=from-file@example.com\nexport PURELYMAIL_PASSWORD=file\n"
    )
    return secrets


def test_credentials_already_in_the_environment_leave_the_secrets_file_unread(run):
    done, sent = run(
        AGENT_SECRETS_FILE=str(secrets_that_mark_their_reading(run)), **creds()
    )
    assert done.returncode == 0, done.stderr
    assert sent["address"] == "robot@example.com"
    assert not (run.tmp / "sourced").exists()


def test_one_credential_missing_reads_the_secrets_file(run):
    secrets = secrets_that_mark_their_reading(run)
    done, sent = run(
        AGENT_SECRETS_FILE=str(secrets), PURELYMAIL_ADDRESS="robot@example.com"
    )
    assert done.returncode == 0, done.stderr
    assert sent["password"] == "file"


def test_a_send_through_the_secrets_file_that_hangs_still_times_out(run):
    secrets = run.tmp / "secrets.sh"
    secrets.write_text(
        "export PURELYMAIL_ADDRESS=a@example.com\nexport PURELYMAIL_PASSWORD=p\n"
    )
    started = time.monotonic()
    done, _ = run(
        FAKE_SEND="hang", MAIL_OWNER_TIMEOUT="1", AGENT_SECRETS_FILE=str(secrets)
    )
    assert done.returncode == 3
    assert time.monotonic() - started < 10


def test_a_failure_with_no_error_class_gives_the_exit_status(run):
    done, _ = run(FAKE_SEND="mute", **creds())
    assert (done.returncode, done.stderr.strip()) == (
        1,
        "mail-owner: not sent: send failed (exit 7)",
    )
