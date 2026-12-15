#!/usr/bin/env python3
"""Link this repo into the home directory: every skill into ~/.claude/skills and
~/.agents/skills as a global skill, every tool in bin/ into ~/.local/bin, and
GLOBAL_CLAUDE.md to ~/.claude/CLAUDE.md and ~/.agents/AGENTS.md, one set of
guidelines whichever convention a tool reads. Registers the Claude Code hooks in
HOOKS and the values in SETTINGS_VALUES in ~/.claude/settings.json. Installs the other authors' skills in
THIRD_PARTY_SKILLS with the `skills` CLI (npx), so a recreated sandbox gets them back.
Points this repo's git at the hooks in .githooks.

Symlinks rather than copies, so editing here takes effect immediately and
`git pull` is the whole update story.

Idempotent: safe to re-run. Skills: it only ever touches links that point into
this repo. A real directory, or a link to someone else's skill of the same
name, gets reported and left alone. It removes links into this repo whose
source is no longer a skill (renamed, deleted, or missing its SKILL.md).
Guidelines: a real file moves aside to .bak, a link is replaced wherever it
points, since a link is cheap to put back. Hooks: added once, beside whatever
else the settings hold; a settings file that is not valid JSON is left alone.
Settings values: set when missing; one already set to something else is
reported and left alone.
Third-party skills: only missing ones are installed; it never removes one,
and updates them only with --update, which then prints what the update
changed in each skill (bin/skills-news --since). Installs a weekly cron job that runs
bin/skills-news, which emails what changed upstream, so you know when an
--update is worth running. In the sbx sandbox (SANDBOX_VM_ID set, or
/etc/sandbox-secrets.sh there) it also installs a cron job that runs
`machine-speed probe` every 5 minutes, which emails when the host throttles the
CPU, and sets Claude Code's statusLine to `status-line` (context size and the
machine's speed) when none is set, or when it is the `machine-speed line` set before.
Prints a WARNING line for ~/.local/bin missing from PATH, and for a python3 on
PATH missing, giving no version or older than the tools need (3.11), before the
count of links it couldn't make; it installs either way.

    python3 install.py [--update]
"""

# Postponed annotations, so an old python3 (macOS's own is 3.9) runs this far
# enough to warn that it is too old for the tools.
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent
sys.path.insert(0, str(REPO / "lib"))
import thirdparty

SKILLS_SRC = REPO / "skills"
SKILLS_DST = Path.home() / ".claude" / "skills"
# The AGENTS.md convention's home for skills. Tools that read ~/.agents/AGENTS.md look here.
AGENTS_SKILLS_DST = Path.home() / ".agents" / "skills"
BIN_SRC = REPO / "bin"
BIN_DST = Path.home() / ".local" / "bin"
# The oldest python3 the tools in bin/ run on: tomllib, datetime.UTC and
# contextlib.chdir came in 3.11.
MIN_PYTHON = (3, 11)
GUIDELINES_SRC = REPO / "GLOBAL_CLAUDE.md"
GUIDELINES_DSTS = [
    Path.home() / ".claude" / "CLAUDE.md",
    Path.home() / ".agents" / "AGENTS.md",
]
SETTINGS = Path.home() / ".claude" / "settings.json"
# (event, matcher, tool in bin/ with its arguments, hook fields beyond the command)
HOOKS = [
    (
        "PreToolUse",
        "Bash",
        "agent-commit-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "edit-script-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "heredoc-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "heavy-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "pipe-status-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "gh-body-gate",
        {"timeout": 10},
    ),
    (
        "PreToolUse",
        "Bash",
        "wrong-tree-gate",
        {"timeout": 10},
    ),
    (
        "PostToolUse",
        "Bash",
        "issue-view-hint",
        {
            "timeout": 10,
            "if": "Bash(gh issue *)",
        },  # starts the script only for gh issue
    ),
    # A note beside an edit or a Bash write into a main tree. No `if`: it takes one
    # rule, and whether Edit(...) matches Write and NotebookEdit there is unverified.
    (
        "PostToolUse",
        "Edit|Write|NotebookEdit|MultiEdit|Bash",
        "main-tree-hint",
        {"timeout": 10},
    ),
    # A note naming another workspace repo's CLAUDE.md or AGENTS.md when a session
    # works there; a compaction clears which repos it was told of.
    (
        "PostToolUse",
        "Read|Edit|Write|NotebookEdit|MultiEdit|Grep|Glob|Bash",
        "repo-docs-hint",
        {"timeout": 10},
    ),
    ("SessionStart", "compact", "repo-docs-hint", {"timeout": 10}),
    ("SessionStart", "*", "scratch-usage --warn-if-full", {"timeout": 10}),
    # A line per workflow failing on the default branch on GitHub; its own deadline
    # (CI_STATUS_TIMEOUT, 5 s) comes well before this one.
    ("SessionStart", "*", "ci-status --session-start", {"timeout": 10}),
    # A line per broken or flagged perf promise of the session's repo and
    # llm-toolbox's; it reads only local files and runs two git calls.
    ("SessionStart", "*", "perf-promises --session-start", {"timeout": 10}),
    # Records each skill loaded (by the Skill tool or a slash command), then notes the
    # ones changed on disk since, before the agent's next Bash or Agent call.
    ("PostToolUse", "Skill", "skill-change-hint", {"timeout": 10}),
    ("UserPromptSubmit", "*", "skill-change-hint", {"timeout": 10}),
    ("PreToolUse", "Bash|Agent", "skill-change-hint", {"timeout": 10}),
    # Refuses a subagent's stop while a background job it started still runs.
    ("SubagentStop", "*", "subagent-wait-gate", {"timeout": 10}),
]
# (key path, value, why). Claude Code reads these only at user scope.
SETTINGS_VALUES = [
    (
        ["pluginConfigs", "cc-plugin-agents-md@builtin", "options", "instructionFiles"],
        "claude-md-and-agents-md",
        "read a repo's AGENTS.md even though the workspace has a CLAUDE.md",
    ),
]
# Other authors' skills, by GitHub source. Installed into ~/.agents/skills with a
# link from ~/.claude/skills, the layout `npx skills add -g` gives Claude Code and Codex.
THIRD_PARTY_SKILLS = {
    "DannyMac180/skills": [
        "be-ambitious",
        "be-delusional",
        "be-superintelligent",
        "move-37",
    ],
    "humanlayer/skills": ["show-me"],
    "mattpocock/skills": [
        "code-review",
        "codebase-design",
        "diagnosing-bugs",
        "domain-modeling",
        "grilling",
        "improve-codebase-architecture",
        "pr",
        "prototype",
        "research",
        "setup-matt-pocock-skills",
        "tdd",
        "wayfinder",
        "wizard",
        "writing-for-agents",
    ],
}
CRON_MARKER = "# llm-toolbox"
# The global git config key holding the address the weekly skills-news email goes
# to; this repo names no one's address (sandbox-setup sets the owner's).
NEWS_EMAIL_KEY = "llm-toolbox.newsEmail"


# Its presence, or SANDBOX_VM_ID, marks the sbx sandbox, where the machine-speed
# probe runs; the owner's host gets neither it nor its status line.
SANDBOX_SECRETS = Path("/etc/sandbox-secrets.sh")
# Claude Code's status line: the session's context size and the machine's speed
# (bin/status-line). OLD_STATUS_LINE_TOOL's line, which install.py set before,
# is replaced by it.
STATUS_LINE_TOOL = "status-line"
OLD_STATUS_LINE_TOOL = "machine-speed"
STATUS_LINE_REFRESH = 60


def in_sandbox() -> bool:
    return bool(os.environ.get("SANDBOX_VM_ID")) or SANDBOX_SECRETS.exists()


def cron_lines(address: str | None, sandbox: bool) -> list[str]:
    """This repo's cron lines: the weekly skills-news job, when there's an address
    to mail it to, and in the sandbox the machine-speed probe every 5 minutes, which
    reads its address when it mails."""
    lines = []
    if address:
        lines.append(
            "17 8 * * 1 bash -lc 'mkdir -p ~/.cache/skills-news && skills-news"
            f" --email {address} >> ~/.cache/skills-news/cron.log 2>&1'"
            f" {CRON_MARKER} weekly skills-news"
        )
    if sandbox:
        lines.append(
            "*/5 * * * * bash -lc 'mkdir -p ~/.cache/machine-speed && machine-speed"
            " probe >> ~/.cache/machine-speed/cron.log 2>&1'"
            f" {CRON_MARKER} machine-speed probe"
        )
    return lines


def set_status_line(quiet: bool = False) -> int:
    """In the sandbox, set Claude Code's statusLine to status-line when none is
    set, or when it is the machine-speed line install.py set before; any other
    is left, with how to add the segments unless quiet. Returns 1 when the settings
    file cannot be read as JSON."""
    if not in_sandbox():
        return 0
    settings = load_settings("status line not set", quiet)
    if settings is None:
        return 1
    command = str(BIN_DST / STATUS_LINE_TOOL)
    old = f"{BIN_DST / OLD_STATUS_LINE_TOOL} line"
    existing = settings.get("statusLine")
    if "statusLine" in settings:
        ours = isinstance(existing, dict) and existing.get("command") in (command, old)
        if not ours:
            if quiet:
                return 0
            say(
                "statusLine is set already -- left alone; to show the context size"
                " and the machine's speed, have its command print the output of"
                f" `{STATUS_LINE_TOOL}` too, with Claude Code's JSON on its stdin"
            )
            return 0
        if existing.get("command") == command:
            return 0
    settings["statusLine"] = (existing or {}) | {
        "type": "command",
        "command": command,
        "refreshInterval": STATUS_LINE_REFRESH,
    }
    save_settings(settings)
    say(f"set statusLine to `{command}`, the context size and the machine's speed")
    return 0


def news_email() -> str | None:
    """The skills-news address from the global git config, or None. One with
    anything but an address's plain characters is refused, since the cron line puts
    it inside a quoted shell command."""
    found = subprocess.run(
        ["git", "config", "--global", "--get", NEWS_EMAIL_KEY],
        capture_output=True,
        text=True,
        check=False,
    )
    address = found.stdout.strip()
    if address and not re.fullmatch(r"[\w.+][\w.+-]*@[\w.-]+", address):
        say(f"ignoring {NEWS_EMAIL_KEY} {address!r}: not a plain email address")
        return None
    return address or None


def say(msg):
    print(f"  {msg}")


def is_skill(path: Path) -> bool:
    """The one rule for what gets linked and what gets pruned."""
    return (path / "SKILL.md").is_file()


def link_skills() -> int:
    """Returns the number of skills that could not be linked."""
    if not SKILLS_SRC.is_dir():
        say(f"no skills directory at {SKILLS_SRC}")
        return 0

    conflicts = 0
    for dst_dir in (SKILLS_DST, AGENTS_SKILLS_DST):
        dst_dir.mkdir(parents=True, exist_ok=True)
        for skill in sorted(p for p in SKILLS_SRC.iterdir() if p.is_dir()):
            if not is_skill(skill):
                if dst_dir == SKILLS_DST:
                    say(f"skipped {skill.name}: no SKILL.md")
                continue
            conflicts += link_one(skill, dst_dir / skill.name)
    return conflicts


def python3_version() -> tuple[int, int] | None:
    """The (major, minor) the python3 on PATH prints, or None when it prints none."""
    try:
        run = subprocess.run(
            ["python3", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    major, _, minor = run.stdout.strip().partition(".")
    if not (major.isdigit() and minor.isdigit()):
        return None
    return int(major), int(minor)


def check_environment() -> None:
    """Says, a WARNING line each, what the tools need that this machine lacks:
    ~/.local/bin on PATH, and a python3 there new enough for them. It never stops
    the install."""
    # No expanduser: shells and execvp don't expand a ~ in PATH.
    on_path = {
        Path(p).resolve() for p in os.environ.get("PATH", "").split(os.pathsep) if p
    }
    if BIN_DST.resolve() not in on_path:
        say(
            f"WARNING {BIN_DST} is not on PATH, so shells won't find the tools: add"
            ' export PATH="$HOME/.local/bin:$PATH" to your shell\'s profile'
        )
    need = ".".join(map(str, MIN_PYTHON))
    if (found := shutil.which("python3")) is None:
        say(
            f"WARNING no python3 on PATH; the tools need Python {need} or later:"
            " brew install python"
        )
    elif (version := python3_version()) is None:
        say(
            f"WARNING python3 on PATH ({found}) gave no version, as a pyenv shim"
            f" with none selected does; the tools need Python {need} or later"
        )
    elif version < MIN_PYTHON:
        say(
            f"WARNING python3 on PATH is {version[0]}.{version[1]}; the tools need"
            f" {need} or later: brew install python, and put it first on PATH"
        )


def is_tool(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def link_tools() -> int:
    """Returns the number of tools that could not be linked."""
    if not BIN_SRC.is_dir():
        return 0
    BIN_DST.mkdir(parents=True, exist_ok=True)
    return sum(
        link_one(tool, BIN_DST / tool.name)
        for tool in sorted(BIN_SRC.iterdir())
        if is_tool(tool)
    )


def link_one(src: Path, dst: Path) -> int:
    """Returns 1 when something else already holds the name."""
    if dst.is_symlink():
        # resolve() on a dangling link still gives the intended target. Both sides are
        # resolved because a tool may itself be a link to another (claude-json).
        if dst.resolve() == src.resolve():
            return 0
        say(f"CONFLICT {dst} already links to {dst.resolve()} -- left alone")
        return 1
    if dst.exists():
        say(f"CONFLICT {dst} already exists and is not a link -- left alone")
        return 1
    dst.symlink_to(src)
    say(f"linked {dst} -> {src}")
    return 0


def link_guidelines() -> int:
    """Returns the number of destinations that could not be linked."""
    conflicts = 0
    for dst in GUIDELINES_DSTS:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.is_symlink():
            if dst.resolve() == GUIDELINES_SRC:
                continue
            dst.unlink()
        elif dst.exists():
            bak = dst.with_name(dst.name + ".bak")
            if bak.exists():
                say(
                    f"CONFLICT {dst} is a real file and {bak} already exists -- left alone"
                )
                conflicts += 1
                continue
            dst.rename(bak)
            say(f"moved {dst} to {bak}")
        dst.symlink_to(GUIDELINES_SRC)
        say(f"linked {dst} -> {GUIDELINES_SRC}")
    return conflicts


def load_settings(what: str, quiet: bool = False) -> dict | None:
    """None, after reporting it unless quiet, when the settings file is not valid
    JSON."""
    try:
        return json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {}
    except json.JSONDecodeError:
        if not quiet:
            say(f"CONFLICT {SETTINGS} is not valid JSON -- {what}")
        return None


def save_settings(settings: dict):
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(settings, indent=2) + "\n")


def register_hooks(quiet: bool = False) -> int:
    """Returns 1 when the settings file cannot be read as JSON; quiet says nothing
    of that."""
    settings = load_settings("hooks not registered", quiet)
    if settings is None:
        return 1
    changed = False
    for event, matcher, tool, fields in HOOKS:
        command = str(BIN_DST / tool)
        groups = settings.setdefault("hooks", {}).setdefault(event, [])
        if any(
            h.get("command") == command
            for g in groups
            if g.get("matcher") == matcher
            for h in g.get("hooks", [])
        ):
            continue
        groups.append(
            {
                "matcher": matcher,
                "hooks": [{"type": "command", "command": command, **fields}],
            }
        )
        say(f"registered {tool} as a {event} hook on {matcher}")
        changed = True
    if changed:
        save_settings(settings)
    return 0


def set_settings(quiet: bool = False) -> int:
    """Returns the number of values not set: a broken settings file, or a value set by
    hand, which quiet doesn't report."""
    settings = load_settings("settings values not set", quiet)
    if settings is None:
        return 1
    conflicts = 0
    changed = False
    for keys, value, why in SETTINGS_VALUES:
        parent = settings
        for key in keys[:-1]:
            parent = parent.setdefault(key, {})
        name = ".".join(keys)
        if keys[-1] not in parent:
            parent[keys[-1]] = value
            say(f"set {name} = {value!r}, to {why}")
            changed = True
        elif parent[keys[-1]] != value:
            if not quiet:
                say(
                    f"CONFLICT {name} is {parent[keys[-1]]!r}, not {value!r} -- left alone"
                )
            conflicts += 1
    if changed:
        save_settings(settings)
    return conflicts


def install_third_party_skills() -> int:
    """Returns the number of sources whose missing skills could not be installed."""
    failures = 0
    for source, names in THIRD_PARTY_SKILLS.items():
        missing = [n for n in names if not (AGENTS_SKILLS_DST / n).exists()]
        if not missing:
            continue
        cmd = [
            "npx",
            "-y",
            "skills",
            "add",
            source,
            "-g",
            "-y",
            "-s",
            *missing,
            "-a",
            "claude-code",
            "codex",
        ]
        try:
            exited = subprocess.run(
                cmd, cwd=Path.home(), stdout=subprocess.DEVNULL, check=False
            ).returncode
        except FileNotFoundError:
            say(f"FAILED {source}: npx not found -- install Node, then re-run")
            failures += 1
            continue
        # The CLI exits 0 even when the source no longer has a skill, so look for each one.
        still_missing = [n for n in missing if not (AGENTS_SKILLS_DST / n).exists()]
        if exited or still_missing:
            say(
                f"FAILED {source}: `{' '.join(cmd)}` exited {exited}, still missing: {', '.join(still_missing)}"
            )
            failures += 1
        else:
            say(f"installed {', '.join(missing)} from {source}")
    return failures


def update_third_party_skills() -> tuple[int, list[str]]:
    """Returns 1 when the update fails, else 0, and the skills whose patch no
    longer fits. `npx skills` replaces a skill only when its upstream folder
    changed, overwriting any hand edits to it; the patches then go back on.
    Prints what the update changed in each skill (bin/skills-news --since)."""
    names = [n for names in THIRD_PARTY_SKILLS.values() for n in names]
    cmd = ["npx", "-y", "skills", "update", "-g", "-y", *names]
    with tempfile.TemporaryDirectory(prefix="skills-before-update-") as before:
        for name in names:
            if (thirdparty.INSTALLED / name).is_dir():
                shutil.copytree(
                    thirdparty.INSTALLED / name, Path(before) / name, symlinks=True
                )
        try:
            exited = subprocess.run(cmd, cwd=Path.home(), check=False).returncode
            problem = f"`{' '.join(cmd)}` exited {exited}" if exited else ""
        except FileNotFoundError:
            problem = "npx not found -- install Node, then re-run"
        unpatched = apply_skill_patches()
        if problem:
            say(f"FAILED update: {problem}")
            return 1, unpatched
        # Both sides carry the patches, so the report shows the upstream change.
        report = [str(BIN_SRC / "skills-news"), "--since", before]
        try:
            reported = subprocess.run(report, check=False).returncode == 0
        except OSError:
            reported = False
        if not reported:
            say(
                f"the update worked, but `{' '.join(report)}` had a problem (see above)"
            )
        return 0, unpatched


def merged_crontab(current: str, ours: list[str]) -> str:
    """`current` with this repo's lines replaced by `ours`, others kept."""
    lines = [line for line in current.splitlines() if CRON_MARKER not in line]
    lines += ours
    return "\n".join(lines) + "\n" if lines else ""


def install_cron() -> int:
    """Returns 1 when crontab refuses the new table."""
    try:
        listed = subprocess.run(
            ["crontab", "-l"], capture_output=True, text=True, check=False
        )
    except FileNotFoundError:
        say("FAILED cron: no crontab command")
        return 1
    current = listed.stdout if listed.returncode == 0 else ""
    address = news_email()
    if address is None:
        say(
            "no weekly skills-news cron job: give it an address with"
            f" `git config --global {NEWS_EMAIL_KEY} ADDRESS`"
        )
    wanted = merged_crontab(current, cron_lines(address, in_sandbox()))
    if wanted == current:
        return 0
    written = subprocess.run(
        ["crontab", "-"], input=wanted, text=True, capture_output=True, check=False
    )
    if written.returncode:
        say(f"FAILED cron: {written.stderr.strip()}")
        return 1
    before, after = set(current.splitlines()), set(wanted.splitlines())
    for line in wanted.splitlines():
        if CRON_MARKER in line and line not in before:
            say(f"installed the cron job: {cron_name(line)}")
    for line in current.splitlines():
        if CRON_MARKER in line and line not in after:
            say(f"removed the cron job: {cron_name(line)}")
    return 0


def cron_name(line: str) -> str:
    """What one of this repo's cron lines is, from the words after its marker, or
    `(unnamed)`: never the line, which can hold the owner's address."""
    return line.rpartition(CRON_MARKER)[2].strip() or "(unnamed)"


def apply_skill_patches() -> list[str]:
    """Put skill-patches/ back on the skills they patch, after an install or
    update replaced them. Returns the skills whose patch no longer fits, which
    are left as installed."""
    unpatched = []
    for patch in sorted(thirdparty.PATCHES.glob("*.patch")):
        skill = thirdparty.INSTALLED / patch.stem
        if not skill.is_dir():
            continue
        status = thirdparty.apply(skill, patch)
        if status == "applied":
            say(f"patched {patch.stem}")
        elif status == "conflict":
            say(thirdparty.not_applied_line(patch.stem))
            unpatched.append(patch.stem)
    return unpatched


def enable_git_hooks() -> int:
    """Returns 1 when git refuses the setting."""
    cmd = ["git", "-C", str(REPO), "config", "core.hooksPath", ".githooks"]
    if subprocess.run(cmd, check=False).returncode != 0:
        say("FAILED to point git at .githooks")
        return 1
    return 0


def prune_stale_links():
    """Remove links into this repo whose target is no longer a skill or a
    tool, by the same rules link_skills and link_tools use to create them."""
    rules = [
        (SKILLS_DST, SKILLS_SRC, is_skill),
        (AGENTS_SKILLS_DST, SKILLS_SRC, is_skill),
        (BIN_DST, BIN_SRC, is_tool),
    ]
    for dst_dir, src_dir, still_valid in rules:
        if not dst_dir.is_dir():
            continue
        for dst in sorted(dst_dir.iterdir()):
            if not dst.is_symlink():
                continue
            target = dst.resolve()
            if target.parent == src_dir and not still_valid(target):
                dst.unlink()
                say(f"removed stale link {dst}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="also update the third-party skills whose upstream changed",
    )
    parser.add_argument(
        "--links",
        action="store_true",
        help="only prune stale links, link the tools and skills and set Claude Code's "
        "settings, printing only what changed (the post-commit and post-merge hooks "
        "run this)",
    )
    args = parser.parse_args(argv)
    if args.links:
        prune_stale_links()
        failed = link_skills() + link_tools()
        # Settings left alone are a full run's to report, not every commit's.
        for step in (register_hooks, set_settings, set_status_line):
            step(quiet=True)
        return 1 if failed else 0
    print("[llm-toolbox]")
    prune_stale_links()
    conflicts = (
        link_skills()
        + link_tools()
        + link_guidelines()
        + register_hooks()
        + set_settings()
        + set_status_line()
    )
    failures = install_third_party_skills() + enable_git_hooks() + install_cron()
    if args.update:
        failed, unpatched = update_third_party_skills()
        failures += failed
    else:
        unpatched = apply_skill_patches()
    check_environment()
    if conflicts:
        say(f"{conflicts} link(s) not made -- resolve the conflicts above by hand")
    if unpatched:
        # Last, so the update's report can't scroll it away.
        say(
            f"{len(unpatched)} skill patch(es) not applied, so these skills run "
            f"without your edits: {', '.join(unpatched)}. Rerunning install.py won't "
            f"change that: redo each edit on {thirdparty.INSTALLED}/NAME, then "
            "`skill-patch save NAME -C WORKTREE` in an llm-toolbox worktree"
        )
    return 1 if conflicts or failures or unpatched else 0


if __name__ == "__main__":
    sys.exit(main())
