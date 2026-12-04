"""bin/repo-docs-hint: the note naming another repo's instruction file, run as a
subprocess fed Claude Code's hook JSON, against a workspace of repos in tmp_path."""

import json
import os
import subprocess
from pathlib import Path

import pytest

from conftest import without_repo_vars

SCRIPT = Path(__file__).resolve().parent / "bin" / "repo-docs-hint"


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        check=True,
        env=without_repo_vars(os.environ),
    )


def make_repo(path, files):
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    for name, text in {"a.py": "a\n", **files}.items():
        (path / name).write_text(text)
    git(path, "add", ".")
    git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "a")
    return path


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    """A workspace: the session's repo `home` and its worktree, `tool` (CLAUDE.md)
    and its worktree, `agents` (AGENTS.md alone), `imports` (a CLAUDE.md that only
    imports AGENTS.md), `bare` (neither file), a clone under cache/, and a folder
    that is no repo."""
    root = tmp_path_factory.mktemp("ws")
    make_repo(root / "home", {"CLAUDE.md": "home rules\n"})
    git(root / "home", "worktree", "add", "-q", "--detach", str(root / "home-wt-x"))
    make_repo(root / "tool", {"CLAUDE.md": "Run tests through ./t\n"})
    git(root / "tool", "worktree", "add", "-q", "--detach", str(root / "tool-wt-x"))
    make_repo(root / "agents", {"AGENTS.md": "rules\n"})
    make_repo(root / "imports", {"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": "rules\n"})
    make_repo(root / "bare", {})
    make_repo(root / "cache" / "clone", {"CLAUDE.md": "third party\n"})
    (root / "loose").mkdir()
    (root / "loose" / "CLAUDE.md").write_text("not a repo\n")
    # As the workspace's CLAUDE.md links into sandbox-setup.
    (root / "CLAUDE.md").symlink_to(root / "home" / "CLAUDE.md")
    return root


@pytest.fixture
def state(tmp_path):
    return tmp_path / "state"


def run(ws, state, event, project="home"):
    """The note the hook adds, or None when it prints nothing; it always exits 0.
    `project` is the session's repo in `ws`, or None for no CLAUDE_PROJECT_DIR."""
    env = without_repo_vars(os.environ)
    env.pop("CLAUDE_PROJECT_DIR", None)
    env.update(XDG_STATE_HOME=str(state), REPO_DOCS_HINT_WORKSPACE=str(ws))
    if project:
        env["CLAUDE_PROJECT_DIR"] = str(ws / project)
    proc = subprocess.run(
        [str(SCRIPT)],
        input=event if isinstance(event, str) else json.dumps(event),
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert proc.returncode == 0 and proc.stderr == "", proc.stderr
    if not proc.stdout:
        return None
    output = json.loads(proc.stdout)["hookSpecificOutput"]
    return output["additionalContext"]


def post(cwd, tool, tool_input, session="s", agent=None):
    event = {
        "session_id": session,
        "cwd": str(cwd),
        "hook_event_name": "PostToolUse",
        "tool_name": tool,
        "tool_input": tool_input,
        "tool_response": {},
    }
    if agent:
        event["agent_id"] = agent
    return event


def read(ws, path, **kw):
    return post(ws / "home", "Read", {"file_path": str(path)}, **kw)


def bash(cwd, command, **kw):
    return post(cwd, "Bash", {"command": command}, **kw)


def test_a_read_in_another_repos_worktree_names_its_claude_md(ws, state):
    note = run(ws, state, read(ws, ws / "tool-wt-x" / "a.py"))
    assert note is not None
    assert f"Read {ws / 'tool-wt-x' / 'CLAUDE.md'} " in note
    assert "works in tool " in note and "tool-wt-x" in note
    assert "\n" not in note


@pytest.mark.parametrize(
    ("tool", "key"),
    [
        ("Edit", "file_path"),
        ("Write", "file_path"),
        ("MultiEdit", "file_path"),
        ("NotebookEdit", "notebook_path"),
    ],
)
def test_the_file_tools_count_by_their_file(ws, state, tool, key):
    event = post(ws / "home", tool, {key: str(ws / "tool" / "a.py")})
    assert str(ws / "tool" / "CLAUDE.md") in run(ws, state, event)


@pytest.mark.parametrize("tool", ["Grep", "Glob"])
def test_grep_and_glob_count_by_their_path(ws, state, tool):
    event = post(ws / "home", tool, {"pattern": "x", "path": str(ws / "tool")})
    assert str(ws / "tool" / "CLAUDE.md") in run(ws, state, event)


def test_a_relative_file_path_counts_from_the_cwd(ws, state):
    event = post(ws / "home", "Read", {"file_path": "../tool/a.py"})
    assert str(ws / "tool" / "CLAUDE.md") in run(ws, state, event)


def test_once_per_repo_per_agent(ws, state):
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is not None
    # The same repo through its worktree is the same repo.
    assert run(ws, state, read(ws, ws / "tool-wt-x" / "a.py")) is None
    assert run(ws, state, read(ws, ws / "agents" / "a.py")) is not None
    # A subagent shares its parent's session id but not its context.
    assert run(ws, state, read(ws, ws / "tool" / "a.py", agent="ag1")) is not None
    assert run(ws, state, read(ws, ws / "tool" / "a.py", agent="ag1")) is None
    assert run(ws, state, read(ws, ws / "tool" / "a.py", session="t")) is not None


def test_a_compaction_clears_what_the_session_was_told(ws, state):
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is not None
    start = {
        "session_id": "s",
        "cwd": str(ws / "home"),
        "hook_event_name": "SessionStart",
        "source": "compact",
    }
    resume = {**start, "source": "resume"}
    assert run(ws, state, resume) is None
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is None
    assert run(ws, state, start) is None
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is not None


def test_a_compaction_keeps_the_sessions_first_cwd(ws, state):
    assert run(ws, state, bash(ws / "home", "ls"), project=None) is None
    assert run(ws, state, bash(ws / "tool", "ls"), project=None) is not None
    start = {
        "session_id": "s",
        "cwd": str(ws / "tool"),
        "hook_event_name": "SessionStart",
        "source": "compact",
    }
    assert run(ws, state, start, project=None) is None
    # The session is still home's, so tool is still another repo.
    assert run(ws, state, bash(ws / "tool", "ls"), project=None) is not None


@pytest.mark.parametrize(
    "path",
    [
        "home/a.py",  # the session's own repo
        "home-wt-x/a.py",  # its worktree
        "bare/a.py",  # no instruction file
        "cache/clone/a.py",  # a clone under cache/: untrusted text
        "loose/CLAUDE.md",  # no repo
        "a.py",  # the workspace itself
    ],
)
def test_no_note(ws, state, path):
    assert run(ws, state, read(ws, ws / path)) is None


def test_a_repo_outside_the_workspace_gets_none(ws, state, tmp_path):
    outside = make_repo(tmp_path / "far", {"CLAUDE.md": "x\n"})
    assert run(ws, state, read(ws, outside / "a.py")) is None


@pytest.mark.parametrize("name", ["a.py", "CLAUDE.md"])
def test_a_link_from_outside_into_a_repo_gets_none(ws, state, tmp_path, name):
    # As ~/.agents/skills/coding/SKILL.md and ~/.claude/CLAUDE.md link into
    # llm-toolbox: reading a shared skill or doc isn't working in that repo.
    link = tmp_path / "dotdir" / name
    link.parent.mkdir()
    link.symlink_to(ws / "tool" / name)
    assert run(ws, state, read(ws, link)) is None
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is not None


def test_the_workspace_claude_md_linking_into_a_repo_gets_none(ws, state):
    # A session in tool reads the workspace's CLAUDE.md, a link into home.
    event = post(ws / "tool", "Read", {"file_path": str(ws / "CLAUDE.md")})
    assert run(ws, state, event, project="tool") is None
    note = run(ws, state, read(ws, ws / "home" / "a.py"), project="tool")
    assert str(ws / "home" / "CLAUDE.md") in note


def test_agents_md_alone_is_named(ws, state):
    note = run(ws, state, read(ws, ws / "agents" / "a.py"))
    assert f"Read {ws / 'agents' / 'AGENTS.md'} " in note


def test_a_claude_md_that_only_imports_is_named_by_what_it_imports(ws, state):
    note = run(ws, state, read(ws, ws / "imports" / "a.py"))
    assert f"Read {ws / 'imports' / 'AGENTS.md'} " in note
    assert "CLAUDE.md" not in note


def test_reading_the_instruction_file_itself_gets_no_note_and_counts(ws, state):
    assert run(ws, state, read(ws, ws / "tool" / "CLAUDE.md")) is None
    assert run(ws, state, read(ws, ws / "tool" / "a.py")) is None
    assert run(ws, state, read(ws, ws / "imports" / "AGENTS.md")) is None
    assert run(ws, state, read(ws, ws / "imports" / "a.py")) is None


@pytest.mark.parametrize(
    "command",
    [
        "cd ../tool-wt-x && ls",
        "git -C ../tool status",
        "ls; (cd ../agents && true)",
    ],
)
def test_bash_counts_by_its_cds_and_git_c(ws, state, command):
    assert run(ws, state, bash(ws / "home", command)) is not None


def test_bash_counts_by_the_cwd(ws, state):
    note = run(ws, state, bash(ws / "tool-wt-x", "ls"))
    assert str(ws / "tool-wt-x" / "CLAUDE.md") in note


def test_bash_from_the_workspace_folder_counts_its_cds(ws, state):
    note = run(ws, state, bash(ws, "cd tool && ls"))
    assert str(ws / "tool" / "CLAUDE.md") in note


def test_bash_in_the_sessions_repo_gets_none(ws, state):
    assert run(ws, state, bash(ws / "home", "cd ../home-wt-x && ls")) is None


def test_one_call_into_two_repos_names_both(ws, state):
    note = run(ws, state, bash(ws / "home", "cd ../tool && ls; cd ../agents && ls"))
    assert str(ws / "tool" / "CLAUDE.md") in note
    assert str(ws / "agents" / "AGENTS.md") in note


def test_without_claude_project_dir_the_first_cwd_is_the_sessions(ws, state):
    assert run(ws, state, bash(ws / "home", "ls"), project=None) is None
    note = run(ws, state, bash(ws / "tool", "ls"), project=None)
    assert str(ws / "tool" / "CLAUDE.md") in note
    assert run(ws, state, bash(ws / "home", "ls"), project=None) is None


def test_a_path_that_fails_skips_only_itself(ws, state):
    dot = ws / "unreadable" / ".git"
    dot.parent.mkdir()
    dot.write_text("gitdir: elsewhere\n")
    dot.chmod(0)
    try:
        command = "cd ../unreadable && ls; cd ../agents && ls"
        note = run(ws, state, bash(ws / "home", command))
        assert str(ws / "agents" / "AGENTS.md") in note
        # And what it told was recorded.
        assert run(ws, state, read(ws, ws / "agents" / "a.py")) is None
    finally:
        dot.chmod(0o644)


@pytest.mark.parametrize("event", ["", "not json", "[]", '{"tool_name": "Read"}'])
def test_input_it_cant_read_says_nothing(ws, state, event):
    assert run(ws, state, event) is None


def test_an_old_state_file_is_pruned(ws, state):
    folder = state / "repo-docs-hint"
    folder.mkdir(parents=True)
    old = folder / "old.json"
    old.write_text("{}")
    os.utime(old, (0, 0))
    run(ws, state, read(ws, ws / "tool" / "a.py"))
    assert not old.exists()


def test_help_prints_the_docstring_without_reading_stdin():
    result = subprocess.run(
        [SCRIPT, "-h"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "repo-docs-hint < hook-input.json" in result.stdout
