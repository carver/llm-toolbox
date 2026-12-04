"""Every skill the guidelines, skills and patches name is one install.py installs."""

import re
from pathlib import Path

import install

ROOT = Path(__file__).resolve().parent
OWN = {p.name for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file()}
INSTALLED = OWN | {n for names in install.THIRD_PARTY_SKILLS.values() for n in names}
# Copies of File Drawer's skills (bin/filedrawer-skill-upgrade), whose `/search` and
# the like are the site's routes, not skills.
VENDORED = ("filedrawer-search", "filedrawer-submit")
# Claude Code's own slash commands, which docs may name beside skills.
BUILTIN = {"clear", "compact", "config", "help", "init", "memory", "resume"}
# The skills that ship with Claude Code itself, as a session's skills listing shows
# them, so no install.py installs them.
BUNDLED = {
    "claude-api",
    "fewer-permission-prompts",
    "keybindings-help",
    "loop",
    "schedule",
    "security-review",
    "simplify",
    "update-config",
}

# Top-level folders of a Linux filesystem, which `/tmp` and the like name as paths.
# Not `run`, which names a skill as well.
FILESYSTEM_DIRS = {
    "bin",
    "boot",
    "dev",
    "etc",
    "home",
    "lib",
    "media",
    "mnt",
    "opt",
    "proc",
    "root",
    "srv",
    "sys",
    "tmp",
    "usr",
    "var",
}

SLASH = re.compile(r"`/([a-z][a-z0-9-]*)`")
NAMED = re.compile(r"the `([a-z][a-z0-9-]*)` skill")
PATH = re.compile(r"~/\.agents/skills/([a-z][a-z0-9-]*)(/[\w./-]*\w)?")


def broken_refs(text: str) -> list[str]:
    slashed = [name for name in SLASH.findall(text) if name not in FILESYSTEM_DIRS]
    broken = [
        f"/{name}"
        for name in slashed + NAMED.findall(text)
        if name not in INSTALLED | BUILTIN | BUNDLED
    ]
    for name, rest in PATH.findall(text):
        if name not in INSTALLED:
            broken.append(f"~/.agents/skills/{name}")
        elif rest and name in OWN and not (ROOT / "skills" / name / rest[1:]).exists():
            broken.append(f"~/.agents/skills/{name}{rest}")
    return broken


def own_lines(patch: str) -> str:
    """The lines of a patch this repo wrote: its `# Why:` notes and the lines it
    adds. Its removed and context lines are upstream's text, which this repo doesn't
    name."""
    return "".join(
        line for line in patch.splitlines(keepends=True) if line.startswith(("#", "+"))
    )


def refs_text(doc: Path) -> str:
    text = doc.read_text()
    return own_lines(text) if doc.suffix == ".patch" else text


def docs() -> list[Path]:
    return [
        ROOT / "GLOBAL_CLAUDE.md",
        ROOT / "README.md",
        *sorted(
            doc
            for doc in (ROOT / "skills").rglob("*.md")
            if doc.relative_to(ROOT / "skills").parts[0] not in VENDORED
        ),
        *sorted((ROOT / "skill-patches").glob("*.patch")),
    ]


def test_finds_each_kind_of_broken_ref() -> None:
    text = (
        "Run `/implement`, then the `nope` skill. Read "
        "~/.agents/skills/coding/missing.md and ~/.agents/skills/gone/SKILL.md, "
        "but `/build`, the `tdd` skill and ~/.agents/skills/coding/standards.md are fine."
    )
    assert broken_refs(text) == [
        "/implement",
        "/nope",
        "~/.agents/skills/coding/missing.md",
        "~/.agents/skills/gone",
    ]


def test_claude_codes_bundled_skills_are_not_broken_refs() -> None:
    text = (
        "Start `/loop` in dynamic mode, then `/schedule` it, or the `simplify` skill."
    )
    assert broken_refs(text) == []


def test_a_filesystem_path_is_not_a_skill_ref() -> None:
    text = (
        "Write it under `$TMPDIR`, else `/tmp`, never `/home` or `/var`; run `/nope`."
    )
    assert broken_refs(text) == ["/nope"]


def test_a_patch_s_upstream_lines_are_not_refs() -> None:
    patch = "@@ -1,2 +1,2 @@\n Upstream keeps it under `/nope`.\n+Then run `/nope`.\n"
    assert broken_refs(own_lines(patch)) == ["/nope"]


def test_a_patch_s_own_lines_are_its_notes_and_added_lines() -> None:
    patch = (
        "# Why: so `/build` runs first.\n"
        "--- a/SKILL.md\n"
        "+++ b/SKILL.md\n"
        "@@ -1,3 +1,3 @@\n"
        " Then run `/build`.\n"
        "-Write it to `/tmp`, then run `/retro`.\n"
        "+Publish it, then run `/upskill`.\n"
    )
    assert own_lines(patch) == (
        "# Why: so `/build` runs first.\n"
        "+++ b/SKILL.md\n"
        "+Publish it, then run `/upskill`.\n"
    )


def test_every_named_skill_is_installed() -> None:
    broken = {
        str(doc.relative_to(ROOT)): refs
        for doc in docs()
        if (refs := broken_refs(refs_text(doc)))
    }
    assert broken == {}
