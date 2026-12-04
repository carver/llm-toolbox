"""bin/us-spelling, run as an agent runs it: on throwaway git repos and folders.

The last test runs it on this repository, so a commit that adds British spelling
fails its check. The British words below are test data, allowed in this file alone
by the repo's .us-spelling-allow.
"""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SCRIPT = ROOT / "bin" / "us-spelling"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def make_repo(tmp_path: Path, files: dict[str, str | bytes]) -> Path:
    """A repo with an empty first commit and FILES staged on top: the change."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "T")
    git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    write(repo, files)
    git(repo, "add", "-A")
    return repo


def write(root: Path, files: dict[str, str | bytes]) -> None:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)


def run(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(SCRIPT), "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_each_family_is_flagged_with_its_american_form(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "a.md": (
                "The colour of its behaviours.\n"
                "We organise the organisation and analysed it.\n"
                "The centre is two kilometres off.\n"
                "It travelled whilst we learnt.\n"
                "A grey catalogue.\n"
            )
        },
    )
    write(repo, {"untracked.md": "colour\n"})

    result = run(repo)

    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        "a.md:1: colour -> color",
        "a.md:1: behaviours -> behaviors",
        "a.md:2: organise -> organize",
        "a.md:2: organisation -> organization",
        "a.md:2: analysed -> analyzed",
        "a.md:3: centre -> center",
        "a.md:3: kilometres -> kilometers",
        "a.md:4: travelled -> traveled",
        "a.md:4: whilst -> while",
        "a.md:4: learnt -> learned",
        "a.md:5: grey -> gray",
        "a.md:5: catalogue -> catalog",
    ]


def test_inflections_of_each_family_are_flagged(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "a.md": (
                "colouring honoured\n"
                "organising analysing\n"
                "centring centred metring fibres\n"
                "travelling labellers\n"
            )
        },
    )

    result = run(repo)

    assert result.stdout.splitlines() == [
        "a.md:1: colouring -> coloring",
        "a.md:1: honoured -> honored",
        "a.md:2: organising -> organizing",
        "a.md:2: analysing -> analyzing",
        "a.md:3: centring -> centering",
        "a.md:3: centred -> centered",
        "a.md:3: metring -> metering",
        "a.md:3: fibres -> fibers",
        "a.md:4: travelling -> traveling",
        "a.md:4: labellers -> labelers",
    ]


def test_prefixed_and_less_common_forms_are_flagged(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "a.md": (
                "criticise underutilised reanalyse psychoanalyse breathalyse\n"
                "mitre lacklustre pencilled arbour tranquilliser\n"
                "anaemia foetus aeroplane enquiry yoghurt titbit\n"
            )
        },
    )

    result = run(repo)

    assert [line.split(": ", 1)[1] for line in result.stdout.splitlines()] == [
        "criticise -> criticize",
        "underutilised -> underutilized",
        "reanalyse -> reanalyze",
        "psychoanalyse -> psychoanalyze",
        "breathalyse -> breathalyze",
        "mitre -> miter",
        "lacklustre -> lackluster",
        "pencilled -> penciled",
        "arbour -> arbor",
        "tranquilliser -> tranquilizer",
        "anaemia -> anemia",
        "foetus -> fetus",
        "aeroplane -> airplane",
        "enquiry -> inquiry",
        "yoghurt -> yogurt",
        "titbit -> tidbit",
    ]


def test_words_spelled_alike_in_american_are_left_alone(tmp_path):
    lookalikes = (
        "pairwise bitwise enterprise organism hour four contour advise otherwise "
        "surprise premise raise analysis analyses parallel controlled cancelled cancelling "
        "dialogue licence meter program programmed"
    )
    repo = make_repo(tmp_path, {"a.md": f"{lookalikes}\ncolour\n"})

    result = run(repo)

    assert result.stdout.splitlines() == ["a.md:2: colour -> color"]


def test_identifiers_are_split_so_a_word_inside_one_is_caught(tmp_path):
    repo = make_repo(tmp_path, {"a.py": "NEXTEST_IN_COLOUR = backgroundColour\n"})

    result = run(repo)

    assert result.stdout.splitlines() == [
        "a.py:1: COLOUR -> COLOR",
        "a.py:1: Colour -> Color",
    ]


def test_urls_are_skipped(tmp_path):
    repo = make_repo(
        tmp_path,
        {"a.md": "See https://example.com/colour and www.example.com/grey, colour.\n"},
    )

    result = run(repo)

    assert result.stdout.splitlines() == ["a.md:1: colour -> color"]


def test_listed_names_are_left_alone_but_the_word_elsewhere_is_flagged(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            "a.md": (
                "DistilBERT, DistilRoBERTa, DistilGPT2 and DistilWhisper.\n"
                "TFDistilBertModel, DistilBart and DistilBART\n"
                "set -g status-bg colour235\n"
                "We distil the data; the colour of it.\n"
                "Distil it. colour 235\n"
                "bg_colour1\n"
            )
        },
    )

    result = run(repo)

    assert result.stdout.splitlines() == [
        "a.md:4: distil -> distill",
        "a.md:4: colour -> color",
        "a.md:5: Distil -> Distill",
        "a.md:5: colour -> color",
        "a.md:6: colour -> color",
    ]
    assert result.returncode == 1


def test_fix_writes_the_american_form_in_the_same_case(tmp_path):
    repo = make_repo(
        tmp_path,
        {"a.py": "# Colour, colour and COLOUR.\nNEXTEST_IN_COLOUR = 'organised'\n"},
    )

    result = run(repo, "--fix")

    assert result.returncode == 0
    assert (repo / "a.py").read_text() == (
        "# Color, color and COLOR.\nNEXTEST_IN_COLOR = 'organized'\n"
    )
    assert run(repo).returncode == 0


def test_binary_files_are_skipped(tmp_path):
    repo = make_repo(tmp_path, {"a.bin": b"colour\x00\x01", "b.md": "colour\n"})

    result = run(repo)

    assert result.stdout.splitlines() == ["b.md:1: colour -> color"]


def test_a_folder_outside_git_is_walked(tmp_path):
    # The commit hook runs the suite in a checkout-index copy with no .git.
    write(tmp_path, {"a.md": "colour\n", "sub/b.md": "grey\n"})

    result = run(tmp_path)

    assert result.returncode == 1
    assert sorted(result.stdout.splitlines()) == [
        "a.md:1: colour -> color",
        "sub/b.md:1: grey -> gray",
    ]


def test_paths_limit_the_scan(tmp_path):
    repo = make_repo(
        tmp_path, {"a.md": "colour\n", "sub/b.md": "grey\n", "sub/c.md": "whilst\n"}
    )

    result = run(repo, "sub/b.md")

    assert result.stdout.splitlines() == ["sub/b.md:1: grey -> gray"]
    assert run(repo, "sub").stdout.splitlines() == [
        "sub/b.md:1: grey -> gray",
        "sub/c.md:1: whilst -> while",
    ]


def test_a_folder_line_allows_every_word_under_its_folder(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "skills/theirs/\t*\tvendored from upstream\n",
            "skills/theirs/SKILL.md": "colour\n",
            "skills/theirs/sub/x.md": "grey\n",
            "skills/theirs-too/SKILL.md": "whilst\n",
        },
    )

    result = run(repo)

    assert result.stdout.splitlines() == [
        "skills/theirs-too/SKILL.md:1: whilst -> while"
    ]
    assert run(repo, "--fix").returncode == 0
    assert (repo / "skills/theirs/SKILL.md").read_text() == "colour\n"


def test_a_folder_line_with_no_hits_is_not_stale(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "skills/theirs/\t*\tvendored from upstream\n",
            "skills/theirs/SKILL.md": "color\n",
        },
    )

    assert run(repo).returncode == 0


def test_a_folder_line_that_covers_no_file_is_stale(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "skills/gone/\t*\tvendored from upstream\n",
            "skills/mine/SKILL.md": "color\n",
        },
    )

    result = run(repo)

    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        ".us-spelling-allow:1: skills/gone/: covers no file checked (stale: delete it)"
    ]
    assert run(repo, "skills/mine").returncode == 0


def test_star_is_for_a_folder_and_a_folder_takes_only_star(tmp_path):
    for n, line in enumerate(("a.md\t*\twhole file\n", "skills/\tcolour\tone word\n")):
        (tmp_path / str(n)).mkdir()
        repo = make_repo(tmp_path / str(n), {".us-spelling-allow": line})

        result = run(repo)

        assert result.returncode == 2
        assert ".us-spelling-allow:1:" in result.stderr


def test_an_allow_line_allows_its_string_in_its_file_alone(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "a.py\tcatalogue\tpaperkit's citation value\n",
            "a.py": "read = 'catalogue'\n",
            "b.py": "read = 'catalogue'\n",
        },
    )

    result = run(repo)

    assert result.returncode == 1
    assert result.stdout.splitlines() == ["b.py:1: catalogue -> catalog"]


def test_an_allow_string_covers_only_the_words_inside_it(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "a.md\tNEXTEST_IN_COLOUR\tnextest's variable\n",
            "a.md": "NEXTEST_IN_COLOUR is the colour switch.\n",
        },
    )

    result = run(repo)

    assert result.stdout.splitlines() == ["a.md:1: colour -> color"]


def test_fix_leaves_allowed_words(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "a.py\tcatalogue\tpaperkit's citation value\n",
            "a.py": "read = 'catalogue'  # grey\n",
        },
    )

    assert run(repo, "--fix").returncode == 0
    assert (repo / "a.py").read_text() == "read = 'catalogue'  # gray\n"


def test_an_allow_line_that_matches_nothing_is_stale(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "a.py\tcatalogue\tpaperkit's citation value\n",
            "a.py": "read = 'catalog'\n",
        },
    )

    result = run(repo)

    assert result.returncode == 1
    assert result.stdout.splitlines() == [
        ".us-spelling-allow:1: a.py: catalogue matches nothing (stale: delete it)"
    ]


def test_an_allow_line_for_a_missing_file_is_stale(tmp_path):
    repo = make_repo(
        tmp_path, {".us-spelling-allow": "gone.py\tcatalogue\twas a value\n"}
    )

    result = run(repo)

    assert result.returncode == 1
    assert "gone.py: catalogue matches nothing" in result.stdout


def test_staleness_is_judged_only_for_files_scanned(tmp_path):
    repo = make_repo(
        tmp_path,
        {
            ".us-spelling-allow": "a.py\tcatalogue\tpaperkit's citation value\n",
            "a.py": "read = 'catalog'\n",
            "b.md": "grey\n",
        },
    )

    result = run(repo, "b.md")

    assert result.stdout.splitlines() == ["b.md:1: grey -> gray"]


def test_a_malformed_allow_line_is_a_usage_error(tmp_path):
    repo = make_repo(
        tmp_path, {".us-spelling-allow": "a.py catalogue no tabs\n", "a.py": "x\n"}
    )

    result = run(repo)

    assert result.returncode == 2
    assert ".us-spelling-allow:1:" in result.stderr


PATCH = """\
# Why: Keep the colour.
--- a/SKILL.md
+++ b/SKILL.md
@@ -1,2 +1,2 @@
 An upstream colour line.
-An old grey line.
+A new grey line.
"""


def test_a_patch_is_checked_on_its_added_lines_and_never_fixed(tmp_path):
    repo = make_repo(tmp_path, {"skill-patches/x.patch": PATCH})

    result = run(repo, "--fix")

    assert result.returncode == 1
    lines = result.stdout.splitlines()
    assert [line.split(" (")[0] for line in lines] == [
        "skill-patches/x.patch:1: colour -> color",
        "skill-patches/x.patch:7: grey -> gray",
    ]
    assert "skill-patch save" in lines[0]
    assert (repo / "skill-patches/x.patch").read_text() == PATCH


def test_a_hit_in_a_file_this_change_left_alone_names_its_last_commit(tmp_path):
    repo = make_repo(tmp_path, {"old.md": "colour\n"})
    git(repo, "commit", "-q", "-m", "Add old notes")
    sha = git(repo, "rev-parse", "--short", "HEAD").strip()
    write(repo, {"new.md": "grey\n"})
    git(repo, "add", "new.md")

    lines = run(repo).stdout.splitlines()

    assert lines[0] == "new.md:1: grey -> gray"
    assert lines[1].startswith("old.md:1: colour -> color (")
    assert sha in lines[1] and "Add old notes" in lines[1]


def test_bad_usage_exits_two(tmp_path):
    repo = make_repo(tmp_path, {"a.md": "x\n"})

    assert run(repo, "--nope").returncode == 2
    assert run(repo, "missing.md").returncode == 2


def test_help_exits_zero():
    result = subprocess.run(
        [str(SCRIPT), "-h"], capture_output=True, text=True, check=False
    )

    assert result.returncode == 0
    assert "us-spelling" in result.stdout


def test_this_repo_has_no_british_spelling():
    result = run(ROOT)

    assert result.returncode == 0, (
        f"{result.stdout}{result.stderr}"
        "Run `us-spelling --fix`, or for a value something outside relies on, add "
        "PATH<TAB>STRING<TAB>REASON to .us-spelling-allow."
    )
