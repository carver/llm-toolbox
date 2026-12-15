"""install.py against a temp copy of the repo layout and a temp
~/.claude/skills. Never touches the real one."""

import json
import os
import subprocess
from pathlib import Path

import pytest

import install
from conftest import without_repo_vars


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    src = tmp_path / "repo" / "skills"
    dst = tmp_path / "home" / ".claude" / "skills"
    src.mkdir(parents=True)
    monkeypatch.setattr(install, "SKILLS_SRC", src)
    monkeypatch.setattr(install, "SKILLS_DST", dst)
    monkeypatch.setattr(
        install, "AGENTS_SKILLS_DST", tmp_path / "home" / ".agents" / "skills"
    )
    # Pruning walks every destination, so keep it off the real ~/.local/bin.
    monkeypatch.setattr(install, "BIN_SRC", tmp_path / "repo" / "bin")
    monkeypatch.setattr(install, "BIN_DST", tmp_path / "home" / ".local" / "bin")
    return src, dst


@pytest.fixture
def guidelines(tmp_path, monkeypatch):
    """A guidelines file in a temp repo, and a temp HOME for its two links."""
    src = tmp_path / "repo" / "GLOBAL_CLAUDE.md"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_text("# Guidelines\n")
    home = tmp_path / "home"
    monkeypatch.setattr(install, "GUIDELINES_SRC", src)
    monkeypatch.setattr(
        install,
        "GUIDELINES_DSTS",
        [home / ".claude" / "CLAUDE.md", home / ".agents" / "AGENTS.md"],
    )
    return src, home


@pytest.fixture
def tools(tmp_path, monkeypatch):
    src = tmp_path / "repo" / "bin"
    dst = tmp_path / "home" / ".local" / "bin"
    src.mkdir(parents=True)
    monkeypatch.setattr(install, "BIN_SRC", src)
    monkeypatch.setattr(install, "BIN_DST", dst)
    return src, dst


def make_tool(src, name, executable=True):
    path = src / name
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755 if executable else 0o644)
    return path


def test_links_executable_tools_only(tools):
    src, dst = tools
    make_tool(src, "gui-shot")
    make_tool(src, "notes.txt", executable=False)
    assert install.link_tools() == 0
    assert (dst / "gui-shot").resolve() == src / "gui-shot"
    assert not (dst / "notes.txt").exists()
    assert install.link_tools() == 0, "idempotent"


def test_a_tool_that_links_to_another_tool_is_linked_once_and_then_left_alone(
    tools, capsys
):
    src, dst = tools
    make_tool(src, "claude-fresh")
    (src / "claude-json").symlink_to("claude-fresh")
    assert install.link_tools() == 0
    assert install.link_tools() == 0, "idempotent"
    assert "CONFLICT" not in capsys.readouterr().out
    assert (dst / "claude-json").resolve() == src / "claude-fresh"


def test_tool_name_taken_by_another_file_is_a_conflict(tools, capsys):
    src, dst = tools
    make_tool(src, "gui-shot")
    dst.mkdir(parents=True)
    (dst / "gui-shot").write_text("someone else's")
    assert install.link_tools() == 1
    assert "CONFLICT" in capsys.readouterr().out
    assert (dst / "gui-shot").read_text() == "someone else's"


def test_prune_removes_link_to_deleted_tool(dirs, tools):
    src, dst = tools
    make_tool(src, "gone")
    install.link_tools()
    (src / "gone").unlink()
    install.prune_stale_links()
    assert not (dst / "gone").is_symlink()


def make_skill(src, name, with_md=True):
    d = src / name
    d.mkdir()
    if with_md:
        (d / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
    return d


def test_links_skills_and_skips_dirs_without_skill_md(dirs, capsys):
    src, dst = dirs
    make_skill(src, "good")
    make_skill(src, "bare", with_md=False)
    assert install.link_skills() == 0
    assert (dst / "good").is_symlink() and (dst / "good").resolve() == src / "good"
    assert not (dst / "bare").exists()
    assert "skipped bare: no SKILL.md" in capsys.readouterr().out


def test_prune_removes_link_to_deleted_skill(dirs):
    src, dst = dirs
    gone = make_skill(src, "gone")
    install.link_skills()
    (gone / "SKILL.md").unlink()
    gone.rmdir()
    install.prune_stale_links()
    assert not (dst / "gone").is_symlink()


def test_prune_removes_link_to_skill_that_lost_its_skill_md(dirs):
    # Same rule as link_skills: a dir without SKILL.md is not a skill, so a
    # link to it is stale even though the dir still exists.
    src, dst = dirs
    skill = make_skill(src, "hollow")
    install.link_skills()
    (skill / "SKILL.md").unlink()
    install.prune_stale_links()
    assert not (dst / "hollow").is_symlink()
    assert (src / "hollow").is_dir()


def test_prune_leaves_links_into_other_repos_alone(dirs, tmp_path):
    _src, dst = dirs
    dst.mkdir(parents=True)
    other = tmp_path / "elsewhere" / "theirs"
    other.mkdir(parents=True)
    (dst / "theirs").symlink_to(other)
    other.rmdir()  # dangling, but not ours to prune
    install.prune_stale_links()
    assert (dst / "theirs").is_symlink()


def test_link_reports_conflicts(dirs, capsys):
    src, dst = dirs
    make_skill(src, "taken")
    dst.mkdir(parents=True)
    (dst / "taken").mkdir()
    assert install.link_skills() == 1
    assert "CONFLICT" in capsys.readouterr().out
    assert (dst / "taken").is_dir() and not (dst / "taken").is_symlink()


def test_skills_are_linked_into_agents_skills_too(dirs, tmp_path):
    src, _dst = dirs
    make_skill(src, "good")
    install.link_skills()
    agents = tmp_path / "home" / ".agents" / "skills" / "good"
    assert agents.is_symlink() and agents.resolve() == src / "good"


def test_guidelines_reach_claude_and_agents_files(guidelines):
    src, home = guidelines
    install.link_guidelines()
    for dst in (home / ".claude" / "CLAUDE.md", home / ".agents" / "AGENTS.md"):
        assert dst.is_symlink() and dst.resolve() == src, dst


def test_guidelines_link_keeps_a_real_file_as_bak(guidelines, capsys):
    src, home = guidelines
    real = home / ".claude" / "CLAUDE.md"
    real.parent.mkdir(parents=True)
    real.write_text("mine\n")
    install.link_guidelines()
    assert real.is_symlink() and real.resolve() == src
    assert (home / ".claude" / "CLAUDE.md.bak").read_text() == "mine\n"
    assert "moved" in capsys.readouterr().out


def test_guidelines_link_replaces_a_link_that_points_elsewhere(guidelines):
    src, home = guidelines
    dst = home / ".agents" / "AGENTS.md"
    dst.parent.mkdir(parents=True)
    dst.symlink_to(home / "somewhere-else.md")
    install.link_guidelines()
    assert dst.resolve() == src
    assert not (home / ".agents" / "AGENTS.md.bak").exists()


@pytest.fixture(autouse=True)
def private_settings(tmp_path, monkeypatch):
    """No test writes the owner's settings: main() runs the settings steps even with
    --links, and a test without the settings fixture once added 32 hooks to the real
    file."""
    monkeypatch.setattr(
        install, "SETTINGS", tmp_path / "home" / ".claude" / "settings.json"
    )


@pytest.fixture
def settings(tmp_path, monkeypatch):
    path = install.SETTINGS
    monkeypatch.setattr(install, "BIN_DST", tmp_path / "home" / ".local" / "bin")
    return path


def test_hooks_register_once_beside_existing_settings(settings):
    settings.parent.mkdir(parents=True)
    other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "log-it"}]}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"PreToolUse": [other]}}))
    assert install.register_hooks() == 0
    assert install.register_hooks() == 0
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    groups = data["hooks"]["PreToolUse"]
    assert groups[0] == other
    assert [g["hooks"][0]["command"] for g in groups[1:]] == [
        str(install.BIN_DST / "agent-commit-gate"),
        str(install.BIN_DST / "edit-script-gate"),
        str(install.BIN_DST / "heredoc-gate"),
        str(install.BIN_DST / "heavy-gate"),
        str(install.BIN_DST / "pipe-status-gate"),
        str(install.BIN_DST / "gh-body-gate"),
        str(install.BIN_DST / "wrong-tree-gate"),
        str(install.BIN_DST / "skill-change-hint"),
    ]
    assert groups[-1]["matcher"] == "Bash|Agent"


def test_the_skill_change_hint_registers_for_loads_and_for_the_check(settings):
    assert install.register_hooks() == 0
    assert install.register_hooks() == 0
    hooks = json.loads(settings.read_text())["hooks"]
    command = str(install.BIN_DST / "skill-change-hint")
    registered = sorted(
        (event, group["matcher"])
        for event, groups in hooks.items()
        for group in groups
        for hook in group["hooks"]
        if hook["command"] == command
    )
    assert registered == [
        ("PostToolUse", "Skill"),
        ("PreToolUse", "Bash|Agent"),
        ("UserPromptSubmit", "*"),
    ]


def test_the_session_start_hooks_register_once_each_on_every_source(settings):
    settings.parent.mkdir(parents=True)
    other = {"matcher": "startup", "hooks": [{"type": "command", "command": "greet"}]}
    settings.write_text(json.dumps({"hooks": {"SessionStart": [other]}}))
    assert install.register_hooks() == 0
    assert install.register_hooks() == 0
    groups = json.loads(settings.read_text())["hooks"]["SessionStart"]
    assert groups == [
        other,
        {
            "matcher": "compact",
            "hooks": [
                {
                    "type": "command",
                    "command": str(install.BIN_DST / "repo-docs-hint"),
                    "timeout": 10,
                }
            ],
        },
        {
            "matcher": "*",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{install.BIN_DST / 'scratch-usage'} --warn-if-full",
                    "timeout": 10,
                }
            ],
        },
        {
            "matcher": "*",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{install.BIN_DST / 'ci-status'} --session-start",
                    "timeout": 10,
                }
            ],
        },
        {
            "matcher": "*",
            "hooks": [
                {
                    "type": "command",
                    "command": f"{install.BIN_DST / 'perf-promises'} --session-start",
                    "timeout": 10,
                }
            ],
        },
    ]


def test_hooks_create_a_missing_settings_file(settings):
    assert install.register_hooks() == 0
    assert "agent-commit-gate" in settings.read_text()


def test_hooks_leave_a_broken_settings_file_alone(settings, capsys):
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json")
    assert install.register_hooks() == 1
    assert settings.read_text() == "{not json" and "CONFLICT" in capsys.readouterr().out


AGENTS_MD_OPTION = [
    "pluginConfigs",
    "cc-plugin-agents-md@builtin",
    "options",
    "instructionFiles",
]


def at(data, keys):
    for key in keys:
        data = data[key]
    return data


def test_settings_turn_on_agents_md_beside_existing_settings(settings):
    settings.parent.mkdir(parents=True)
    other_plugin = {"options": {"x": 1}}
    settings.write_text(
        json.dumps({"model": "opus", "pluginConfigs": {"other@builtin": other_plugin}})
    )
    assert install.set_settings() == 0
    assert install.set_settings() == 0
    data = json.loads(settings.read_text())
    assert (
        data["model"] == "opus"
        and data["pluginConfigs"]["other@builtin"] == other_plugin
    )
    assert at(data, AGENTS_MD_OPTION) == "claude-md-and-agents-md"


def test_settings_create_a_missing_settings_file(settings):
    assert install.set_settings() == 0
    assert (
        at(json.loads(settings.read_text()), AGENTS_MD_OPTION)
        == "claude-md-and-agents-md"
    )


def test_settings_leave_a_value_set_by_hand_alone(settings, capsys):
    settings.parent.mkdir(parents=True)
    by_hand = {
        "pluginConfigs": {
            "cc-plugin-agents-md@builtin": {
                "options": {"instructionFiles": "agents-md"}
            }
        }
    }
    settings.write_text(json.dumps(by_hand))
    assert install.set_settings() == 1
    assert (
        json.loads(settings.read_text()) == by_hand
        and "CONFLICT" in capsys.readouterr().out
    )


def test_settings_leave_a_broken_settings_file_alone(settings, capsys):
    settings.parent.mkdir(parents=True)
    settings.write_text("{not json")
    assert install.set_settings() == 1
    assert settings.read_text() == "{not json" and "CONFLICT" in capsys.readouterr().out


@pytest.fixture
def third_party(tmp_path, monkeypatch):
    """A temp ~/.agents/skills, and a record of the installer commands run.
    The fake installer creates every skill it is asked for, as the real one does."""
    dst = tmp_path / "home" / ".agents" / "skills"
    dst.mkdir(parents=True)
    monkeypatch.setattr(install, "AGENTS_SKILLS_DST", dst)
    monkeypatch.setattr(install.thirdparty, "INSTALLED", dst)
    monkeypatch.setattr(
        install,
        "THIRD_PARTY_SKILLS",
        {"someone/skills": ["tdd", "retro"], "other/skills": ["find"]},
    )
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        for name in cmd[cmd.index("-s") + 1 : cmd.index("-a")]:
            (dst / name).mkdir()
        return install.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install.subprocess, "run", fake_run)
    return dst, calls


def test_third_party_installs_only_missing_skills(third_party):
    dst, calls = third_party
    (dst / "tdd").mkdir()
    (dst / "find").mkdir()
    assert install.install_third_party_skills() == 0
    assert len(calls) == 1
    cmd = calls[0]
    assert "someone/skills" in cmd and "-g" in cmd
    assert cmd[cmd.index("-s") + 1 : cmd.index("-a")] == ["retro"]


def test_third_party_runs_nothing_when_all_present(third_party):
    dst, calls = third_party
    for name in ("tdd", "retro", "find"):
        (dst / name).mkdir()
    assert install.install_third_party_skills() == 0
    assert calls == []


def test_third_party_reports_a_failed_install(third_party, monkeypatch, capsys):
    def failing_run(cmd, **kw):
        return install.subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(install.subprocess, "run", failing_run)
    assert install.install_third_party_skills() == 2
    assert "FAILED" in capsys.readouterr().out


def test_third_party_reports_a_skill_the_source_no_longer_has(
    third_party, monkeypatch, capsys
):
    # The real CLI exits 0 when a requested skill isn't in the source.
    def skips_everything(cmd, **kw):
        return install.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install.subprocess, "run", skips_everything)
    assert install.install_third_party_skills() == 2
    out = capsys.readouterr().out
    assert "FAILED someone/skills" in out and "tdd, retro" in out


def test_third_party_reports_missing_npx(third_party, monkeypatch, capsys):
    def no_npx(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    monkeypatch.setattr(install.subprocess, "run", no_npx)
    assert install.install_third_party_skills() == 2
    assert "npx" in capsys.readouterr().out


def test_git_hooks_point_at_githooks(tmp_path, monkeypatch):
    env = without_repo_vars(os.environ)
    install.subprocess.run(["git", "init", "-q", str(tmp_path)], check=True, env=env)
    monkeypatch.setattr(install, "REPO", tmp_path)
    assert install.enable_git_hooks() == 0
    hooks = install.subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "--git-path", "hooks"],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    ).stdout.strip()
    assert hooks == ".githooks"


def test_crontab_keeps_other_jobs_and_replaces_ours():
    current = (
        "7 * * * * other-job # rental-finder scan\n"
        "1 1 * * 1 old skills-news # llm-toolbox weekly skills-news\n"
    )
    ours = install.cron_lines("me@example.org", sandbox=True)
    merged = install.merged_crontab(current, ours)
    assert merged.splitlines() == ["7 * * * * other-job # rental-finder scan", *ours]
    assert install.merged_crontab(merged, ours) == merged


def test_crontab_from_empty():
    ours = install.cron_lines("me@example.org", sandbox=True)
    assert install.merged_crontab("", ours) == "\n".join(ours) + "\n"


def test_the_skills_news_job_mails_the_configured_address():
    (line,) = install.cron_lines("me@example.org", sandbox=False)
    assert "skills-news --email me@example.org " in line
    assert line.endswith(f"{install.CRON_MARKER} weekly skills-news")


def test_the_machine_speed_probe_runs_every_5_minutes_in_the_sandbox_only():
    _news, probe = install.cron_lines("me@example.org", sandbox=True)
    assert probe.startswith("*/5 * * * * bash -lc '")
    assert "machine-speed probe" in probe
    assert probe.endswith(f"{install.CRON_MARKER} machine-speed probe")
    assert install.cron_lines(None, sandbox=True) == [probe]
    assert install.cron_lines(None, sandbox=False) == []
    assert "@" not in probe  # it reads the address when it mails, not from here


def test_with_no_address_there_is_no_job_and_ours_go():
    current = "1 1 * * 1 old skills-news # llm-toolbox weekly skills-news\n"
    assert install.cron_lines(None, sandbox=False) == []
    assert install.merged_crontab(current, []) == ""


def test_with_no_address_and_no_job_the_crontab_stays_empty():
    assert install.merged_crontab("", []) == ""


def test_the_address_comes_from_the_global_git_config(tmp_path, monkeypatch):
    config = tmp_path / "gitconfig"
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    assert install.news_email() is None
    config.write_text("[llm-toolbox]\n\tnewsEmail = me@example.org\n")
    assert install.news_email() == "me@example.org"
    config.write_text('[llm-toolbox]\n\tnewsEmail = "me\'; rm -rf ~ #@x.org"\n')
    assert install.news_email() is None
    config.write_text("[llm-toolbox]\n\tnewsEmail = --help@x.org\n")
    assert install.news_email() is None


@pytest.fixture
def crontab(tmp_path, monkeypatch):
    """A fake crontab on PATH over a file, a global git config with or without an
    address, and the sandbox's marks set by the test: (table file, git config)."""
    table, fake = tmp_path / "crontab.txt", tmp_path / "bin" / "crontab"
    fake.parent.mkdir()
    fake.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = -l ]; then cat "{table}" 2>/dev/null || exit 1;'
        f' else cat > "{table}"; fi\n'
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    config = tmp_path / "gitconfig"
    config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.delenv("SANDBOX_VM_ID", raising=False)
    monkeypatch.setattr(install, "SANDBOX_SECRETS", tmp_path / "no-secrets.sh")
    return table, config


def test_the_sandbox_gets_the_probe_without_an_address(crontab, monkeypatch, capsys):
    table, _ = crontab
    table.write_text("7 * * * * other-job # rental-finder scan\n")
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    assert install.install_cron() == 0
    lines = table.read_text().splitlines()
    assert lines[0] == "7 * * * * other-job # rental-finder scan"
    assert [line.rsplit("# ", 1)[1] for line in lines[1:]] == [
        "llm-toolbox machine-speed probe"
    ]
    out = capsys.readouterr().out
    assert "installed the cron job: machine-speed probe" in out
    assert "removed" not in out

    assert install.install_cron() == 0
    assert table.read_text().splitlines() == lines
    assert "installed" not in capsys.readouterr().out


def test_the_secrets_file_marks_the_sandbox_too(crontab, monkeypatch, tmp_path):
    table, _ = crontab
    secrets = tmp_path / "secrets.sh"
    secrets.write_text("")
    monkeypatch.setattr(install, "SANDBOX_SECRETS", secrets)
    assert install.install_cron() == 0
    assert "machine-speed probe" in table.read_text()


def test_off_the_sandbox_only_the_news_job_goes_and_says_so(crontab, capsys):
    table, config = crontab
    probe = install.cron_lines(None, sandbox=True)[0]
    config.write_text("[llm-toolbox]\n\tnewsEmail = me@example.org\n")
    table.write_text(probe + "\n")
    assert install.install_cron() == 0
    assert "skills-news" in table.read_text()
    assert "machine-speed" not in table.read_text()
    out = capsys.readouterr().out
    assert "installed the cron job: weekly skills-news" in out
    assert "removed the cron job: machine-speed probe" in out


def test_a_removed_job_with_no_name_is_named_without_its_line(crontab, capsys):
    table, _ = crontab
    table.write_text("17 8 * * 1 skills-news --email me@example.com # llm-toolbox\n")
    assert install.install_cron() == 0
    assert table.read_text() == ""
    out = capsys.readouterr().out
    assert "removed the cron job: (unnamed)" in out
    assert "example.com" not in out


def test_the_status_line_is_set_when_none_is(settings, monkeypatch, capsys):
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"model": "opus"}))
    assert install.set_status_line() == 0
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    assert data["statusLine"] == {
        "type": "command",
        "command": str(install.BIN_DST / "status-line"),
        "refreshInterval": 60,
    }
    assert "statusLine" in capsys.readouterr().out
    assert install.set_status_line() == 0
    assert capsys.readouterr().out == ""


def test_the_status_line_install_py_set_before_is_replaced(settings, monkeypatch):
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    settings.parent.mkdir(parents=True)
    old = {
        "type": "command",
        "command": f"{install.BIN_DST / 'machine-speed'} line",
        "refreshInterval": 60,
    }
    settings.write_text(json.dumps({"statusLine": old}))
    assert install.set_status_line() == 0
    line = json.loads(settings.read_text())["statusLine"]
    assert line == old | {"command": str(install.BIN_DST / "status-line")}


def test_a_status_line_of_its_own_is_left_with_a_hint(settings, monkeypatch, capsys):
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    settings.parent.mkdir(parents=True)
    existing = {"type": "command", "command": "my-line"}
    settings.write_text(json.dumps({"statusLine": existing}))
    assert install.set_status_line() == 0
    assert json.loads(settings.read_text())["statusLine"] == existing
    assert "status-line" in capsys.readouterr().out


def test_off_the_sandbox_no_status_line_is_set(settings, monkeypatch, tmp_path):
    monkeypatch.delenv("SANDBOX_VM_ID", raising=False)
    monkeypatch.setattr(install, "SANDBOX_SECRETS", tmp_path / "no-secrets.sh")
    assert install.set_status_line() == 0
    assert not settings.exists()


def test_update_passes_every_listed_skill(third_party, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return install.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install.subprocess, "run", fake_run)
    assert install.update_third_party_skills()[0] == 0
    cmd = calls[0]
    assert cmd[:4] == ["npx", "-y", "skills", "update"] and "-g" in cmd
    assert cmd[-3:] == ["tdd", "retro", "find"]


def test_update_reports_failure(third_party, monkeypatch, capsys):
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda cmd, **kw: install.subprocess.CompletedProcess(cmd, 1),
    )
    assert install.update_third_party_skills()[0] == 1
    assert "FAILED update" in capsys.readouterr().out


def test_skill_patches_go_back_on_and_unfit_ones_are_named(
    tmp_path, monkeypatch, capsys
):
    from skill_testing import make_skill

    tp = install.thirdparty
    monkeypatch.setattr(tp, "INSTALLED", tmp_path / "installed")
    monkeypatch.setattr(tp, "PATCHES", tmp_path / "skill-patches")
    upstream = make_skill(tmp_path, "upstream/pr")
    edited = make_skill(tmp_path, "edited/pr", body="do the thing\nmine\n")
    make_skill(tmp_path, "installed/pr")
    tp.write_patch("pr", ["w"], tp.diff(upstream, edited)[1])
    tp.write_patch("absent", ["w"], "")
    assert install.apply_skill_patches() == []
    assert "mine" in (tmp_path / "installed/pr/SKILL.md").read_text()
    (tmp_path / "installed/pr/SKILL.md").write_text("rewritten\n")
    assert install.apply_skill_patches() == ["pr"]
    assert (tmp_path / "installed/pr/SKILL.md").read_text() == "rewritten\n"
    out = capsys.readouterr().out
    assert "PATCH NOT APPLIED pr: pr.patch doesn't fit the installed version" in out
    assert "CONFLICT" not in out


@pytest.fixture
def quiet_main_steps(monkeypatch):
    """Every step of a full install.py run but the patches, doing nothing."""
    for name in (
        "prune_stale_links",
        "link_skills",
        "link_tools",
        "link_guidelines",
        "register_hooks",
        "set_settings",
        "set_status_line",
        "install_third_party_skills",
        "enable_git_hooks",
        "install_cron",
        "check_environment",
    ):
        monkeypatch.setattr(install, name, lambda **kw: 0)


def test_unapplied_patches_are_summed_up_last(quiet_main_steps, monkeypatch, capsys):
    monkeypatch.setattr(install, "link_skills", lambda: 1)

    def update():
        print("  skills-news report")
        return 0, ["grilling", "tdd"]

    monkeypatch.setattr(install, "update_third_party_skills", update)
    assert install.main(["--update"]) == 1
    out = capsys.readouterr().out
    assert "link(s) not made" in out
    last = out.strip().splitlines()[-1]
    assert last.strip() == (
        "2 skill patch(es) not applied, so these skills run without your edits: "
        "grilling, tdd. Rerunning install.py won't change that: redo each edit on "
        f"{install.thirdparty.INSTALLED}/NAME, then "
        "`skill-patch save NAME -C WORKTREE` in an llm-toolbox worktree"
    )


def test_a_run_whose_patches_all_fit_prints_no_summary(
    quiet_main_steps, monkeypatch, capsys
):
    monkeypatch.setattr(install, "apply_skill_patches", list)
    assert install.main([]) == 0
    assert "not applied" not in capsys.readouterr().out
    monkeypatch.setattr(install, "apply_skill_patches", lambda: ["tdd"])
    assert install.main([]) == 1
    assert "1 skill patch(es) not applied" in capsys.readouterr().out


def test_update_reports_what_it_changed_after_the_patches_go_back_on(
    third_party, monkeypatch, tmp_path
):
    dst, _ = third_party
    (dst / "tdd").mkdir()
    (dst / "tdd" / "SKILL.md").write_text("old\n")
    patched = []
    monkeypatch.setattr(install, "apply_skill_patches", lambda: patched.append(1) or [])
    seen = {}

    def fake_run(cmd, **kw):
        if cmd[0] == "npx":
            (dst / "tdd" / "SKILL.md").write_text("new\n")
        else:
            since = Path(cmd[cmd.index("--since") + 1])
            seen["cmd"] = cmd
            seen["before"] = (since / "tdd" / "SKILL.md").read_text()
            seen["patched first"] = bool(patched)
        return install.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install.subprocess, "run", fake_run)

    assert install.update_third_party_skills() == (0, [])
    assert Path(seen["cmd"][0]).name == "skills-news"
    assert seen["before"] == "old\n" and seen["patched first"]


def test_a_failed_update_report_does_not_fail_the_update(
    third_party, monkeypatch, capsys
):
    monkeypatch.setattr(install, "apply_skill_patches", list)

    def fake_run(cmd, **kw):
        return install.subprocess.CompletedProcess(cmd, 0 if cmd[0] == "npx" else 1)

    monkeypatch.setattr(install.subprocess, "run", fake_run)

    assert install.update_third_party_skills()[0] == 0
    assert "skills-news" in capsys.readouterr().out


def test_an_update_report_that_cannot_run_does_not_fail_the_update(
    third_party, monkeypatch, capsys
):
    monkeypatch.setattr(install, "apply_skill_patches", list)

    def fake_run(cmd, **kw):
        if cmd[0] != "npx":
            raise PermissionError(cmd[0])
        return install.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(install.subprocess, "run", fake_run)

    assert install.update_third_party_skills()[0] == 0
    assert "skills-news" in capsys.readouterr().out


def test_links_only_links_and_sets_settings_and_nothing_else(dirs, tools, monkeypatch):
    skills, skill_dst = dirs
    make_skill(skills, "new-skill")
    src, dst = tools
    make_tool(src, "new-tool")
    quiet = []
    for name in ("register_hooks", "set_settings", "set_status_line"):
        monkeypatch.setattr(
            install, name, lambda quiet=False, name=name: ran(name, quiet)
        )

    def ran(name, was_quiet):
        quiet.append((name, was_quiet))
        return 0

    for name in (
        "link_guidelines",
        "install_third_party_skills",
        "enable_git_hooks",
        "install_cron",
        "apply_skill_patches",
    ):
        monkeypatch.setattr(install, name, lambda name=name: pytest.fail(f"{name} ran"))

    assert install.main(["--links"]) == 0

    assert (dst / "new-tool").is_symlink() and (skill_dst / "new-skill").is_symlink()
    assert quiet == [
        ("register_hooks", True),
        ("set_settings", True),
        ("set_status_line", True),
    ]


def commit_in(path, env):
    return subprocess.run(
        ["git", "-C", str(path), "commit", "-q", "--allow-empty", "-m", "x"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def run_git(path, env, *args):
    subprocess.run(
        ["git", "-C", str(path), *args], check=True, env=env, capture_output=True
    )


@pytest.fixture
def hooked(tmp_path):
    """A repo with the link hooks committed, a stand-in install.py that logs its
    arguments, and a detached worktree beside it."""
    repo = tmp_path / "repo"
    env = without_repo_vars(os.environ) | {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    run_git(tmp_path, env, "init", "-q", str(repo))
    run_git(repo, env, "config", "core.hooksPath", ".githooks")
    hooks = repo / ".githooks"
    hooks.mkdir()
    for name in ("post-commit", "post-merge"):
        source = Path(install.__file__).parent / ".githooks" / name
        (hooks / name).write_bytes(source.read_bytes())
        (hooks / name).chmod(0o755)
    ran = tmp_path / "ran"
    (repo / "install.py").write_text(
        f"import sys\nopen({str(ran)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
    )
    run_git(repo, env, "add", ".")
    assert commit_in(repo, env).returncode == 0
    worktree = tmp_path / "wt"
    run_git(repo, env, "worktree", "add", "-q", "--detach", str(worktree))
    return repo, worktree, env, ran


def runs(ran):
    return ran.read_text().splitlines() if ran.exists() else []


def test_a_commit_in_the_main_tree_runs_install_links(hooked):
    _, _, _, ran = hooked
    assert runs(ran) == ["--links"]


def test_a_commit_in_a_linked_worktree_runs_nothing(hooked):
    _, worktree, env, ran = hooked

    assert commit_in(worktree, env).returncode == 0

    assert runs(ran) == ["--links"]


def test_a_merge_runs_install_links_in_the_main_tree_only(hooked):
    repo, worktree, env, ran = hooked
    run_git(repo, env, "checkout", "-q", "-b", "side")
    assert commit_in(repo, env).returncode == 0  # the main tree's commit: a second run
    run_git(repo, env, "checkout", "-q", "-")
    run_git(worktree, env, "merge", "-q", "--ff-only", "side")
    assert runs(ran) == ["--links", "--links"]

    run_git(repo, env, "merge", "-q", "--ff-only", "side")

    assert runs(ran) == ["--links", "--links", "--links"]


def test_links_moves_the_status_line_install_py_set_before(
    dirs, tools, settings, monkeypatch, capsys
):
    """A landing that changes what install.py sets takes effect at the next commit or
    pull, as the status line's move to status-line needed a full install.py run."""
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    settings.parent.mkdir(parents=True)
    old = {"type": "command", "command": f"{install.BIN_DST / 'machine-speed'} line"}
    settings.write_text(json.dumps({"statusLine": old}))

    assert install.main(["--links"]) == 0

    command = json.loads(settings.read_text())["statusLine"]["command"]
    assert command == str(install.BIN_DST / "status-line")
    assert "statusLine" in capsys.readouterr().out


def test_links_says_nothing_of_settings_left_alone(
    dirs, tools, settings, monkeypatch, capsys
):
    """A statusLine of the owner's, or a value set by hand, is reported by a full run,
    not at every commit."""
    monkeypatch.setenv("SANDBOX_VM_ID", "box")
    install.main(["--links"])
    data = json.loads(settings.read_text())
    data["statusLine"] = {"type": "command", "command": "my-line"}
    keys, value, _ = install.SETTINGS_VALUES[0]
    parent = data
    for key in keys[:-1]:
        parent = parent[key]
    parent[keys[-1]] = f"not {value!r}"
    settings.write_text(json.dumps(data))
    capsys.readouterr()

    assert install.main(["--links"]) == 0

    assert capsys.readouterr().out == ""
    assert install.set_status_line() == 0 and install.set_settings() == 1
    out = capsys.readouterr().out
    assert "left alone" in out and "CONFLICT" in out


def test_links_prints_nothing_when_nothing_changed(dirs, tools, capsys):
    skills, _ = dirs
    make_skill(skills, "a-skill")
    make_tool(tools[0], "a-tool")
    install.main(["--links"])
    capsys.readouterr()

    assert install.main(["--links"]) == 0

    assert capsys.readouterr().out == ""


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A PATH of fake folders, a python3 that says it is the version written to
    `version`, and BIN_DST at a home of the test's own: (bin_dst, path, version)."""
    bin_dst = tmp_path / "home" / ".local" / "bin"
    bin_dst.mkdir(parents=True)
    monkeypatch.setattr(install, "BIN_DST", bin_dst)
    fake = tmp_path / "fakebin"
    fake.mkdir()
    version = tmp_path / "version"
    version.write_text("3.12\n")
    (fake / "python3").write_text(f'#!/bin/sh\ncat "{version}"\n')
    (fake / "python3").chmod(0o755)
    path = [str(fake), "/usr/bin", "/bin"]
    return bin_dst, path, version


@pytest.mark.parametrize("version", ["3.11", "3.12"])
def test_a_machine_with_what_the_tools_need_gets_no_warning(
    machine, monkeypatch, capsys, version
):
    bin_dst, path, written = machine
    written.write_text(f"{version}\n")
    monkeypatch.setenv("PATH", os.pathsep.join([*path, str(bin_dst)]))
    install.check_environment()
    assert capsys.readouterr().out == ""


def test_local_bin_off_path_gets_one_warning_naming_the_fix(
    machine, monkeypatch, capsys
):
    bin_dst, path, _ = machine
    monkeypatch.setenv("PATH", os.pathsep.join(path))
    install.check_environment()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert "WARNING" in out[0] and str(bin_dst) in out[0]
    assert 'export PATH="$HOME/.local/bin:$PATH"' in out[0]


def test_a_literal_tilde_on_path_does_not_count_as_local_bin(
    machine, monkeypatch, tmp_path, capsys
):
    """Shells and execvp don't expand a ~ in PATH."""
    bin_dst, path, _ = machine
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("PATH", os.pathsep.join([*path, "~/.local/bin"]))
    install.check_environment()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert "WARNING" in out[0] and str(bin_dst) in out[0]


@pytest.mark.parametrize("version", ["3.9", "3.10"])
def test_a_python3_older_than_3_11_gets_one_warning_naming_the_fix(
    machine, monkeypatch, capsys, version
):
    bin_dst, path, written = machine
    written.write_text(f"{version}\n")
    monkeypatch.setenv("PATH", os.pathsep.join([*path, str(bin_dst)]))
    install.check_environment()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert f"python3 on PATH is {version}" in out[0]
    assert "3.11" in out[0] and "brew install python" in out[0]


def test_no_python3_on_path_gets_one_warning(machine, monkeypatch, tmp_path, capsys):
    bin_dst, _, _ = machine
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", os.pathsep.join([str(empty), str(bin_dst)]))
    install.check_environment()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert "no python3 on PATH" in out[0]


def test_a_python3_that_prints_no_version_is_named_as_such(
    machine, monkeypatch, capsys
):
    """As a pyenv shim with no version selected."""
    bin_dst, path, written = machine
    written.write_text("")
    monkeypatch.setenv("PATH", os.pathsep.join([*path, str(bin_dst)]))
    install.check_environment()
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 1
    assert "gave no version" in out[0]
    assert "no python3 on PATH" not in out[0]
