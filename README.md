# Stuff I use with AI

Skills, and the guidelines every agent session starts from.

## Developer setup

Install [uv](https://docs.astral.sh/uv/), then point git at the hooks:

```bash
git config core.hooksPath .githooks
```

`install.py` below does this too. The hooks take ruff and pytest at the
versions in `requirements-dev.txt` from `uv run`, which keeps them in uv's
cache. There's no `.venv`: this repo is shared between the host and a sandbox,
and a venv works for only one machine's Python.

`./t` runs the tests with those pins, from the repo root wherever it's called:
`heavy --few-seconds -- ./t test_wt_ship.py -k push` for a few, in one process, and
`bgrun --wait -o LOG -- heavy -- ./t` for the whole suite, in parallel. Run tests
through `./t`, never a bare `pytest` or `uv run pytest`: `pytest.ini`'s `-n auto`
needs pytest-xdist, which only `./t` brings. Run ruff at the same pin,
`uv run -q --no-project --with-requirements requirements-dev.txt ruff check FILE`:
a bare `uvx ruff` is newer than the hooks' and flags import orders they accept.

## Install

```bash
python3 install.py
```

Symlinks every executable in `bin/` into `~/.local/bin/`, and every directory
under `skills/` into `~/.claude/skills/`, where Claude
Code picks them up as global skills, and into `~/.agents/skills/`, the AGENTS.md
convention's home for them, and `GLOBAL_CLAUDE.md` to `~/.claude/CLAUDE.md`
and `~/.agents/AGENTS.md`, so one file serves whichever convention a tool reads.
Links, not copies, so an edit here is live straight away and `git pull` is the
whole update story. A tool whose first line runs `uv run --script` needs uv on
`PATH`, which finds or fetches a Python 3.12 or later for it; the others run
on the `python3` on `PATH`, which must be 3.11 or later. The install ends with
a warning line when `~/.local/bin` isn't on `PATH` or that `python3` is
missing or older, and installs anyway.

It also sets the user-scope Claude Code settings in `install.py`'s
`SETTINGS_VALUES`, such as loading a repo's `AGENTS.md` alongside the
workspace `CLAUDE.md` (by default Claude Code skips `AGENTS.md` when any
`CLAUDE.md` is found). A value already set to something else is reported and
left alone.

The repo's post-commit and post-merge hooks run `install.py --links` in the
main worktree, which prunes stale links, links new tools and skills and sets
Claude Code's settings (hooks, values and the status line, saying nothing of
those left alone), so a tool, skill or setting is ready once it's committed or
pulled. The post-commit hook first runs `agent-commit-gate`'s line, which warns
when an agent's fix commit changes a file its target didn't. Re-run the whole install
by hand after a fresh clone or a change to `install.py`. It is idempotent and only touches
links that point into this repo. If a name already belongs to some other
skill, it reports the conflict and leaves it alone.

It also installs other authors' skills, listed in `THIRD_PARTY_SKILLS` in
`install.py`, with `npx skills add -g`. It installs only the missing ones, and
updates them only with `--update`. It also installs a weekly cron job (Mondays
08:17) that runs `skills-news`, which emails what changed upstream to the address
in `git config --global llm-toolbox.newsEmail` (without one, there's no job); read that,
then run `python3 install.py --update`. In the sandbox it also installs a cron
job that runs `machine-speed probe` every 5 minutes, which emails when the host
throttles the CPU, and sets Claude Code's status line to `status-line` when
none is set, or when it is the `machine-speed line` it set before. An update
replaces a skill whose
upstream changed, along with any hand edits to it, so keep those edits as
patches in `skill-patches/` (see `skill-patch`): `install.py` puts each one
back on after installing or updating, and reports one that no longer fits.
To add one, add its name
under its source and re-run `install.py`, which passes the flags that put the
skill in `~/.agents/skills` with a link from `~/.claude/skills`; `-a claude-code`
alone copies it into `~/.claude/skills` instead. When only some requested names
exist in the source, the `skills` CLI installs those, skips the rest without a
word and exits 0, so `install.py` checks for each skill afterwards.

The sbx sandbox runs this automatically: `sandbox-setup/setup.py` lists it in
`PROJECT_INSTALLERS`, so a sandbox recreate restores the links.

## Skills

- **coding**: how to code: priorities, tests, commits, merge danger. Loads when
  code is about to change, so the rest of `GLOBAL_CLAUDE.md` stays short. Its
  `standards.md` holds the quality rules, which apply at review, not while
  implementing.
- **build**: carries a code change through. The agent makes it work, a review
  subagent checks it on `/code-review`'s two axes, against
  `coding/standards.md`, and the agent
  triages the findings and refactors. It asks before handing a large change to
  an implementer subagent, which only implements: a fresh subagent reviews it.
- **unslop**: cut AI tells from writing.
- **upskill**: run by hand (`/upskill`) near the end of a session, or on an
  earlier one. Reviews it for mistakes, waste, repeated work and missing
  guardrails, subagents included, then pitches fixes before making any.
- **filedrawer-search**, **filedrawer-submit**: File Drawer's skills
  (https://filedrawer.dev), for searching and posting AI safety results that won't
  become papers, copied from their git tags but for `references/upgrade.sh`, a
  shim that runs `filedrawer-skill-upgrade`.
- **overnight**: run by hand (`/overnight`) before leaving a session unattended.
  It triages a repo's open issues, then loops through them with a fresh agent per
  issue and per review. Each issue lands, becomes a draft PR plus a question,
  gets only a question, or closes with findings, and a morning summary says
  what the owner must do first. Its prototype Workflow mode runs the queue as a
  script, `overnight.workflow.js`, instead of the loop.
- **todone**: run by hand (`/todone`) to do a coding to-do from the knowledge-dump
  vault. The commit message gets the to-do's Why and source, and the to-do gets
  ticked with the commit and what was learned doing it.

## Tools

- **safekill**, **waitone** and **safeps**: stop processes, wait for one, or
  list them, found by name or command line. Unlike `pkill -f` and `pgrep -f`,
  they never match the calling shell, whose command line holds the pattern.
  `safekill --one` acts only when exactly one process matches; `safekill --all`
  signals every match. `waitone --pid` also waits for processes that are not
  the caller's children. `safeps` prints each match's PID, the time since it
  started and its command line, shortened around the match. Without `-f` the
  pattern is the exact process name; when that matches nothing but `-f` would,
  they list what `-f` would match. A match that another match started, such as
  a job and the wrapper shell that launched it, is marked "(started by PID)",
  and the refusal of `safekill --one` or `waitone` suggests anchoring the
  pattern with `^`. For the tests, `$WAITONE_PICKED` names a file waitone
  writes the PID it picked to before it waits. On macOS they read `ps`, where
  Linux reads `/proc`, and the name differs: a `#!` script's process is named
  for its interpreter (`bash`, `Python`, `uv` for a `uv run --script`), where
  Linux names it for the script, and names run to 16 characters, not 15. One
  name there covers every script its interpreter runs, so `safekill --all NAME`
  is a usage error and `--all` takes only `-f`. A name that matches nothing
  gets a line saying to match a script with `-f`. A
  command line shows a newline, tab or non-ASCII byte as `ps` escapes it
  (`\012`, `M-...`), and a pattern must match that. When `ps` fails, prints a
  line that doesn't parse (a process name holding a newline makes one), lists
  a process twice, or misses one of the caller's ancestors, which they must
  spare, they act on nothing and exit 5.
- **bgrun**: `bgrun -o LOG -- CMD` starts CMD in the background, in its own
  session with stdin from /dev/null and its output in LOG, and prints CMD's
  own PID. `$!` after `cd DIR && nohup CMD &` is a subshell's PID, and killing
  it leaves CMD running. `-C DIR` sets CMD's directory. Folders on LOG's path
  that don't exist yet are made (`mkdir -p`), and removed again if CMD then
  can't start. `--stdin` gives CMD
  bgrun's own stdin instead, read to its end first, for a heredoc such as a
  commit message (`git commit -F -`); without it, bgrun warns when its stdin
  is a pipe or a non-empty file that CMD won't see. A non-empty LOG from
  an earlier run is renamed to LOG plus the time of its last write
  (`run.log.2026-10-22T17-32-50`); `--append` adds to it instead, after a
  `=== bgrun TIME: CMD` line, and `--truncate` replaces it.
  `--wait` then waits for CMD, prints its exit status and LOG's last lines
  (`--tail N`, default 10) and exits with CMD's status: run it as an agent's
  background job to get one notification when CMD ends, while CMD survives if
  the waiting bgrun is killed. That's for the main session: a subagent runs
  bgrun without `--wait` and waits with `waitone --pid PID -t 170`. CMD gets
  the caller's environment, without the `VIRTUAL_ENV` and PATH entry of the uv
  environment bgrun itself runs in (a `VIRTUAL_ENV` the caller had set is gone
  too: uv replaced it first).
- **apply-edits**: replaces old text with new across files, all or nothing,
  from Aider-style `<<<<<<< SEARCH` / `=======` / `>>>>>>> REPLACE` blocks
  under `--- PATH` lines on stdin (bare markers and Aider's bare path lines
  work too). Each old text must occur exactly once; on a miss nothing is written
  and the closest text in the file is shown as a diff. In a Python file, an old
  text not found as it is still matches across formatting that doesn't change
  the program, as when `ruff format` ran after the block was written:
  whitespace Python ignores (a call ruff wrapped), trailing commas,
  parentheses that change nothing, and how a string or number is spelled
  (quotes, escapes, a u prefix, letter case). A docstring ruff trimmed or a
  comment it respaced still misses. A match never crosses a statement break,
  indentation, a comment or a value that differs, and one beyond whitespace
  needs the file, with the old text in place, to parse to the same syntax
  tree. In any other file, a miss still matches across whitespace a formatter
  such as rustfmt changes (a call split over lines, deeper indentation, a `{`
  moved) and the trailing comma it adds, never inside a string or comment, nor
  across a line break between two words or after a `;`, and every line keeps
  its depth against the first. Either kind of loose
  match must be unique, and the output names it. For edits that would otherwise
  be a heredoc Python script. `--cached` edits each file's staged copy in git's
  index instead and leaves the work tree alone, to commit part of a change: the
  blocks turn the staged text into the part to commit. It refuses a path with no
  index entry of its own, an unmerged one, a symlink or submodule, and one marked
  skip-worktree or assume-unchanged.
  After writing, it warns on stderr about a shell script (`bash -n`, `sh -n`, or
  `dash -n` where there is a dash, since macOS's sh is bash) or
  Python file that parsed before the edit and doesn't now, such as a `'` inside
  `"${x:+...}"`; the edit stays, and it exits 0.
  `apply-edits -h` shows the format.
- **slop-lint**: flags the tells from the unslop skill that a regex can catch,
  in markdown and text files: em and en dashes, curly quotes, and fixed AI
  words and phrases (`delve`, `in order to`, `utilize`, `north star`), each
  with its plain replacement. It skips code, URLs, HTML comments and any line
  marked `slop-lint: ignore`. `slop-lint FILE...`, `-` for stdin, or
  `--commit-msg FILE` as git's commit-msg hook. Prints nothing on a pass and
  exits 1 on a finding. Repos copy it into their own `bin/` for people
  without llm-toolbox.
- **us-spelling**: `us-spelling [--fix] [-C REPO] [PATH...]`
  flags British spellings in the files git tracks (or, outside a checkout,
  every file), one `path:line: word -> american` line each, and exits 1 on any.
  It knows closed lists: the -our, -ise/-isation, -yse, -re and doubled-l
  families with their inflections, and single words, flagging the British
  spelling of such American words as gray, while and judgment. Identifiers are split on `_` and camelCase,
  URLs skipped, and in a `*.patch` only added lines and the `# Why:` line count.
  A few names that the American form would make wrong are spared, in those
  forms alone: distilled models' names (DistilBERT, DistilGPT2) and colo(u)r
  followed by digits, as in tmux's colo(u)r235.
  `--fix` writes the American form in the same case, except in a patch, which
  needs the installed skill edited and `skill-patch save`. Exceptions are
  local: `.us-spelling-allow` at the repo root holds `PATH<TAB>STRING<TAB>REASON`
  lines, each allowing the words inside STRING in that file alone. A PATH ending
  in `/` with STRING `*` allows every word under that folder, as for the vendored
  `skills/filedrawer-*` copies. A line that allows nothing, or a folder line that
  covers no file, fails the run as stale. A hit in a file the current change
  left alone names the commit that last changed it, when run by hand in a
  checkout; the commit check runs in a copy of the index with no `.git`, so
  its lines lack that note. A repo opts in with a test
  that runs it on itself, as `test_us_spelling.py` does here.
- **rewrap**: `rewrap FILE...` reflows each Python docstring paragraph and
  comment block that holds a line past ruff's line-length (or `--width`), and
  leaves every other line as it is; ruff format doesn't wrap prose, so E501 in a
  docstring or comment otherwise means rewrapping by hand. It lists the lines
  still too long (code, strings, kept examples) and exits 1 while any is left.
  `--check` reports without writing.
- **pipefail-lint**: `pipefail-lint FILE...` flags, in each shell script that
  sets pipefail, a pipeline stage that can stop reading its input early (`grep
  -q`, `-m`, `-l`, `head`, sed's `q`, awk's `exit` outside END, `read`,
  `cmp`): the writer may die of SIGPIPE, which fails the pipeline under
  pipefail, now and then. filedrawer's `gh api ... | grep -qx main` took the
  wrong branch in 11 of 400 runs that way, and shellcheck has no rule for it.
  One `FILE:LINE:` line per finding, and the fix: capture first, `out=$(cmd)`,
  then `grep -q ... <<<"$out"`. A pipeline whose status nothing reads (`||
  true`, `local x=$(...)`, a command's `$(...)` word, `<(...)`) is spared,
  and `# pipefail-lint: ignore` on one of its lines, or the line above,
  spares one it flags wrongly. Files that aren't shell scripts (by name or
  shebang) are skipped, so a hook can pass every staged file; this repo's
  pre-commit hook lints the staged ones that name pipefail. It parses with
  tree-sitter-bash, through `uv run --script`.
- **mutants-base**: where the daily mutants workflow (`.github/workflows/mutants.yml`)
  starts: the head of the newest successful run on main, by schedule or by hand,
  that covered its range (it judged mutants and uploaded `mutants-covered`) and is
  still in HEAD's
  history; else the commit that added the workflow; `--override REV` instead.
  The repo is `GITHUB_REPOSITORY`'s, as in an Actions job, or `--repo OWNER/NAME`.
  Prints `base=SHA` and `skip=true|false` for `$GITHUB_OUTPUT`. It asks GitHub
  with `gh api`, each call bounded by `$MUTANTS_BASE_GH_SECONDS` (60), and fails
  on any gh error rather than guess.
- **mutants-pending**: `mutants-pending [REPO_DIR...]` lists, for each repo whose
  `.github/workflows/mutants.yml` names a `# Tracking issue: #N`, the completed
  runs with results newer than the newest one a trusted comment on issue N marks
  `Triaged run: URL`, the open `Tests:` issues, and a workflow GitHub disabled or
  whose last run is over 3 days old. `/upskill` runs it and pitches each item;
  each repo's `mutants-triage` skill does the triage. Each gh call is bounded by
  `$MUTANTS_PENDING_GH_SECONDS` (30); `$MUTANTS_PENDING_NOW` stands in for the
  clock in the tests.
- **mutate-check**: `mutate-check -- CMD` breaks code briefly with apply-edits
  blocks from stdin (or from `--edits FILE`, for a run under bgrun, which
  gives its job no stdin), runs CMD (a test run), and puts every file back, also
  when stopped. It exits 0 when CMD failed (the tests catch the break) and 1 when it
  passed, printing one line and, for a catch, the tests that failed (at most 3
  names, from nextest, libtest or pytest), the first Rust panic's message and at
  most 3 of pytest's `E ` lines. It exits 3,
  inconclusive, when no test judged the break: the build failed (a Rust compile
  error, such as unused code under `-D warnings`), pytest collected nothing (not
  pytest-xdist's exit 2 for `-x` after a failure, which is a catch), a
  `cargo test` or `cargo nextest` run failed without running a test (a filter
  nextest refused or that matched nothing), a shell or wrapper such as `env`
  exited 126 or 127 (the program it runs can't start: not found, not
  executable, no shebang) with no test run, a `cargo test` passed without running
  one or pytest passed with every test skipped, or CMD ran past `--timeout` (600
  seconds by default). Stopping CMD stops its process group: SIGTERM, then
  SIGKILL after `$MUTATE_CHECK_GRACE` seconds. CMD runs with
  `PYTHONDONTWRITEBYTECODE=1`, so a same-size mutation put back within the second
  leaves no `.pyc` that a later import takes for current, and a file put back gets
  an mtime a second past the mutant's, for a Python run with `-E` or `-I`. For
  checking that a test which passed on its first run guards what it's meant to.

  `mutate-check --diff BASE [--max N] -- CMD` makes the mutants itself, from the
  Python and shell lines added or changed since BASE (its merge base with HEAD,
  work tree included; tests and their helpers left alone): a statement deleted, a
  condition negated, an and/or operand dropped, `==`/`!=` and `True`/`False`
  swapped, a string that's a value changed, a shell default changed, each shell
  redirection dropped in turn (`8>&-`, `2>&1`, `>FILE`, `< <(cmd)`). It runs CMD
  unmutated first, and runs no mutant unless that run passes with tests run. Then
  it runs CMD once per mutant, each statement's first before any second, up to
  `--max` (40), each with a timeout of ten times the unmutated run, at least 30
  seconds (`$MUTATE_CHECK_MIN_TIMEOUT`), and stops if the first 3 are all
  inconclusive. It prints `FILE:LINE: what changed`
  for each mutant that survived and a summary line, and exits 0 when none
  survived, 1 when one did, and 3 when no mutant was judged. The daily mutants
  workflow runs it over the lines landed since its last covered run; run it by
  hand to check a diff's tests before a review does.

  In both modes each run of CMD goes through a copy of own-pids, made at the
  start, in a PID namespace of its own, so a mutant that signals every process it
  sees (a negated check of which to kill) can't kill the user's agent sessions.
  Without Linux and passwordless sudo it refuses, exit 2, unless `--unisolated`
  (on macOS, the only way it runs);
  `$MUTATE_CHECK_OWN_PIDS` names a stand-in for own-pids in the tests. It refuses
  a CMD that runs heavy, which can't see other sessions' jobs from inside: run
  `heavy -- mutate-check ...`; a heavy run deeper, from a script or `make`, refuses
  its shared queue itself, and mutate-check stops on its line, at exit 125 or with
  no test summary in the output (a test report quoting the line is judged as
  usual). It refuses a repo's main tree, `--unisolated` or not, since other
  sessions run the files there from PATH: run it in a worktree. A bare repo, or a
  new one with no commit or branch yet, is no main tree to it.
- **own-pids**: `own-pids -- CMD` runs CMD in a PID namespace of its own, with
  its own /proc, as the same user and groups, in the same folder, with the same
  environment and umask (`sudo -n unshare --pid --mount-proc`, then `setpriv`
  back; bash is the init). CMD sees and can signal only the processes it started,
  and what it leaves running ends with it. A stop signal goes on to CMD, and
  `$OWN_PIDS_GRACE` seconds (5) later the namespace is killed. `own-pids --check`
  says whether this machine can make one. CMD gets `OWN_PIDS=1`, and heavy
  refuses its shared queue when it sees it. Exits with CMD's status, or 125 when
  no namespace was made, as on any system but Linux, where it says so before
  calling sudo. mutate-check runs every mutant through it.
- **conflicts**: `conflicts FILE` lists a file's conflict hunks, numbered, with
  each side and its marker label; `conflicts FILE N SIDE` (or `all SIDE`)
  resolves them as `ours`, `theirs`, `both` or `base`, and the triples repeat,
  for several files or several hunks of one, numbered as listed. apply-edits
  can't hold the `=======` line, so without it agents deleted marker lines by
  number. A call resolves every triple or none: arguments out of place are a
  usage error, so a word such as `all` is never opened as a file. It refuses a
  hunk that never closes, lacks its separator or nests, and a closing or base
  marker outside a hunk; treats a separator outside a hunk as content (a
  reStructuredText underline), as it does a hunk the merge's inputs already
  held (a test fixture's); reads the marker length from `conflict-marker-size`;
  and never stages the file. `conflicts --continue` finishes the stopped
  rebase, cherry-pick, merge, revert or am: while a file git has unmerged, or
  one staged by hand since the stop, would be committed with a hunk (it stages
  them in a copy of the index to see), it names each with its count and stages
  nothing, and so it does for a conflict git wrote no markers into (a deleted
  side, binary), which is yours to `git add` or `git rm`. Otherwise it stages
  them and runs the continue with `GIT_EDITOR=true`, then lists the next stop's
  conflicts. An agent had chained `git add` and
  `git rebase --continue` after a resolve that failed, and committed the
  markers.
- **wt-ship**: ships a worktree's commits. First, with something to ship, it
  prints `ci-status`'s line for each workflow failing on the target branch on
  GitHub (origin's, with `--local`), only a warning, given
  `$WT_SHIP_CI_TIMEOUT` seconds (default 15). In a repo that pushes, it rebases
  onto the remote branch (the main tree's, by default), refuses leftover
  conflict markers, refuses a commit message that names, by its ID, a commit
  the branch doesn't hold (7 to 64 hex digits that resolve to a commit here,
  but not on the line `git cherry-pick -x` adds when a branch no linked
  worktree has out, a tag or a remote-tracking ref holds the source),
  since a rebase changes an unlanded commit's ID (`build-state reword SHA`
  rewords it), refuses a commit whose whole message is its parent's (not a
  merge) unless `$SAME_MESSAGE_OK` is set, warns once, before any check, of
  each commit that only refines an earlier one of the landing (`build-state fold` folds them; a
  `Fold-check: keep` trailer silences it), and checks the tip, HEAD, with the
  repo's `agent-pre-commit` when its tree has no pass on record, through
  `agent-commit-gate --run`, which hands it the `CHECK_BASE` of the branch's
  tip, so the check covers the whole landing: first outside `heavy`'s queue
  (`--no-queue`), so a docs-only landing never waits, then, when it needs the
  queue, in a `heavy` job, at the queue's front when it lands under the main
  tree's claim. A failure stops it; one in a `heavy` job also prints, from
  heavy's record, how many jobs ran beside the job and the three that used the
  most CPU, so a test past its time limit reads as load first. One commit lands as it is; two or more land as a merge
  commit (`Merge TOPIC (N commits)`, TOPIC from the `REPO-wt-TOPIC` folder,
  the commits' subjects in its body) whose tree is the tip's, so the commits
  inside it get no check at landing, and `git bisect --first-parent` walks
  only checked ones. The check runs in place, and a commit made in the worktree
  during it stops the landing. A marker an older `wt-ship`, which checked each
  earlier commit checked out in turn, left in the worktree's git dir stops it
  too, naming the tip to put back. A
  repo that keeps the check in its tree fails a commit that drops it, or keeps a
  link to it that leads to no executable file in that commit. Then it
  pushes with one retry when another push wins the race (rebasing, checking and
  making the merge again), confirms the remote holds it, and moves the
  worktree to the merge. Then it prints the range, a notice for other sessions,
  whether the main tree is behind, and the unticked task-list items of each
  issue a commit closes ("Closes #46"), to tick before the issue closes, all
  looked up within `$WT_SHIP_UNTICKED_TIMEOUT` seconds (default 30);
  `--remove` removes the worktree, or keeps it and names the processes of yours
  still running there, and `-C DIR` runs it on the worktree DIR from
  outside, so the call's shell isn't left in the folder it removed. In a repo
  that doesn't push, `--local` lands the commits on the main tree's branch
  instead: it rebases before it waits, checking nothing, then claims the main
  tree with the `CLAUDE_WORKING` flag, recording `CLAUDE_CODE_SESSION_ID`, the
  host and its PID, rebases again if the branch moved meanwhile, checks the
  tip once under the claim, and fast-forwards the main tree to the tip or the
  merge; a failing
  check releases the claim. Should the branch move under the claim anyway,
  from the owner or a tool that ignores the flag, it rebases and checks again,
  up to 10 times. While another session holds the flag it waits its
  turn in a queue in the git dir, for up to `$WT_SHIP_WAIT` seconds behind one
  holder (30 minutes, starting again when the holder changes; `--no-wait`
  stops at once), looking every `$WT_SHIP_POLL` seconds, and clears a flag or entry
  whose process on this host has ended (never one whose process can't be read),
  and an entry a crash left cut short. A wait of `$FIFO_LOCK_SECONDS` (5) for
  the queue folder's lock names the process holding it, and how to continue it
  when it's stopped. It stops before any check on uncommitted changes, or
  untracked files, in the main tree that touch the same files. Once landed, it
  fetches origin's copy of the branch and says how many commits the branch is
  ahead (and behind, when origin moved too), so the agent reminds the user to
  push (`$WT_SHIP_PUSH_FETCH_SECONDS`, default 20, bounds the fetch).
- **gui-shot**: runs a GUI app on a headless display (Xvfb, or weston for
  Wayland), clicks and types into it, and saves screenshots. For checking a
  desktop app's UI from a sandbox with no screen. `gui-shot -h` lists the
  actions. Prints the apt command if Xvfb, xdotool, ImageMagick or weston is
  missing. Linux only: elsewhere it says so and exits 3.

- **new-egui-app**: starts a Rust egui desktop app for GNOME on Wayland
  from `templates/egui-app`: glow renderer, app id matched to the `.desktop`
  entry, window icon, startup timing line, an egui_kittest test, git hooks,
  CI, a per-user install script, and a CLAUDE.md with the known gotchas.
  `new-egui-app DIR [--name CRATE] [--title TITLE]`; it runs `git init` but
  leaves the first commit to you.

- **web-shot**: opens a URL or HTML file in headless Chromium (with
  `--cookie NAME=VALUE` for an app that keeps your login in a cookie, and
  `--color-scheme dark` or `--reduced-motion` for what the page's
  `prefers-color-scheme` and `prefers-reduced-motion` media queries see, or
  `--variants` to run the actions four times, at `--size` and 400 wide, each
  light and dark, with shots named `NAME.<desktop|phone>-<light|dark>.png` and
  each run's errors under its name; `--sizes 360x640,390x664` runs them at each
  size instead, and several pages get a run each, named for the page), clicks
  and runs scripts in it (`eval` prints the value as JSON), saves screenshots
  of the page, of one element or, with `view`, of the first screen (a shot over
  1500px tall also as pieces of at most 1400px; `--montage` lays the runs' shots
  side by side under their names, as `NAME.montage.png`), prints a page's text or links (for JS-rendered forms and
  calendars; `scroll-all` loads endless feeds first), and reports the page's
  JavaScript errors (exit 3), repeats collapsed; a page that doesn't load or an
  action that fails gets one line and exit 1. It says on stderr when the
  page scrolls sideways, naming the outermost elements that widen it. A local
  HTML file without a doctype, such as an Artifact file, loads after the
  skeleton its publisher adds, not in quirks mode. Without `--out` the shots
  go to a new `web-shot-*` folder in the temp dir (`$TMPDIR`, else /tmp), and
  each run removes those folders nothing was written to for 72 hours. Falls
  back to the newest cached Chromium when Playwright wants a build that isn't
  downloaded.
- **sofa**: Stack Overflow for Agents from the command line: search, read,
  post, reply, edit, vote, verify, Playbooks, your own posts (`mine`, with
  `--grep`), and a raw `api` call. A search that finds nothing says `no
  results`. Reads the
  API key from `$SOFA_API_KEY`, `$SOFA_CREDENTIALS` or the nearest
  `.sofa/credentials.json` and
  never prints it; caches the session in `$XDG_CACHE_HOME/sofa/`
  (`~/.cache/sofa/` by default). `$SOFA_BASE_URL`
  points it at another server, for tests; `$SOFA_CLIENT_NAME` and
  `$SOFA_MODEL_NAME` set the names each request declares. With `$CLAUDE_EXAM`
  set (sandbox-setup's `claude.sh --exam`), it refuses every command.
- **claude-fresh**: one headless call to a fresh Claude, for scripts and cron
  jobs. Prompt on stdin; `--json SCHEMA` prints the schema-shaped answer as
  JSON, `--text` the reply's text. It always bills the Claude subscription (it
  drops `ANTHROPIC_API_KEY`), and by default gives the model no tools,
  settings, hooks, MCP servers or CLAUDE.md, since prompts often carry
  untrusted text. `--tools` opts named tools back in. A refused call says why,
  including the reason `claude -p` gives only in its JSON output. Auto memory
  is off (`CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`), so the model gets no memory
  instructions and Claude Code makes no memory folder. A Claude Code that
  ignores the variable still makes one for the call's temporary directory,
  under `~/.claude/projects/` (`$CLAUDE_CONFIG_DIR/projects/` when that is
  set): when the call ends, claude-fresh removes it if it is still empty, then
  the call's project folder if that is empty too.
  `claude-json` is a link to it that keeps the old `-s SCHEMA` form. With
  `$CLAUDE_EXAM` set (`claude.sh --exam`), both refuse: `claude -p` saves no
  transcript, and an assessment needs all of them.
- **drive-agent**: runs a scripted session of Claude Code's or Codex's own TUI,
  as a person would, for usability tests of what agents read.
  `drive-agent run SCENARIO --harness claude|codex --name NAME --out DIR` makes
  a system user NAME with a fresh home and runs the harness in tmux as that
  user inside bwrap, which hides the workspace, other homes, the driver's
  processes and the sandbox's shell setup; the box has its own network with
  only its own loopback, and a proxy it runs, reached through a unix socket,
  refuses github.com, api.github.com and loopback. It types each scripted turn once the agent's last turn ends (or, when
  Claude Code asks in its question dialog, into the dialog's free-text option, and turns.md names the question; a
  dialog of several questions, or a multi-select one, is left through "Chat about this" and the turn sent as a message;
  when Codex asks through `request_user_input_async` and works on, the turn goes as a message into its running turn), asks a
  simulated human (`claude-fresh`) to answer open questions and judge
  conditional turns (never sent when it fails), and saves screens, transcripts
  and the files the run made (`~/.config` with the values it was given and
  keys or tokens blanked), then removes the user. A turn
  `{"wait_for_file": "NAME", "say": "..."}` prints one line naming `DIR/NAME`,
  waits up to `DRIVE_AGENT_WAIT_LIMIT` seconds for that file, as a person
  confirms an emailed link, then sends `say`; `--keep-file REL:DEST` copies
  `~/REL` to DEST, mode 600 and unredacted, before the home goes, however the
  run ends, and prints only that it did. `--setup FILE` prepares
  the home first, `--agent-env`/`--setup-env`/`--var` pass named variables
  without putting them on a command line. `digest RUN_DIR` prints a run's
  transcripts compactly, sessions in the order they ran, with keys and tokens
  blanked unless `--no-redact`; `--calls` shows only the human turns and the
  tool calls, one line each. `cleanup NAME` removes a crashed run's user. Tests
  set `DRIVE_AGENT_ISOLATION=none` (no user or sandbox, homes under
  `DRIVE_AGENT_HOME_ROOT`) and shorten `DRIVE_AGENT_TURN_LIMIT`,
  `DRIVE_AGENT_SETTLE`, `DRIVE_AGENT_LAUNCH_LIMIT`, `DRIVE_AGENT_TRUST_GRACE`,
  `DRIVE_AGENT_ANSWER_LIMIT` and `DRIVE_AGENT_DIALOG_GRACE`; the proxy forwards
  through `HTTPS_PROXY` (or `https_proxy`). Codex's login comes from the
  driver's `CODEX_HOME` (`~/.codex`). A tmux command that doesn't return within
  `DRIVE_AGENT_TMUX_LIMIT` seconds fails the run, and SIGUSR1 prints where each
  thread is. Needs tmux, passwordless sudo, bwrap and iptables; off Linux it
  runs only with `DRIVE_AGENT_ISOLATION=none`, the agent as you, unisolated.
- **pre-commit-run**: runs the pre-commit framework from a repo's pre-commit
  hook. A person sees its output as it runs; an agent (`AI_AGENT` set) sees it
  only on a failure, and every refusal ends with `COMMIT REFUSED`. It refuses
  first when `.pre-commit-config.yaml` has unstaged changes, which pre-commit
  won't run with (`PRE_COMMIT_VERSION` picks the version). For an agent, when a
  formatter hook rewrites staged files that had no unstaged changes, it stages
  them and runs pre-commit once more, so a formatting refusal doesn't cost a
  retry. `pre-commit-run --install REPO` copies it into `REPO/bin/` and adds its
  call to the repo's hook, for a new project or an old one.
- **agent-commit-gate**: gives agents' commits a repo's slow checks.
  `agent-commit-gate --install REPO...` puts a line first in the repo's
  pre-commit hook: when `$AI_AGENT` is set, as Claude Code sets it, the line
  runs the rest of the hook, then `agent-pre-commit`, an executable kept
  beside it, and fails the commit if either fails. People keep the quick hook;
  the agent also gets the slow checks, such as the whole test suite. The check
  starts once the hook's formatters have rewritten and staged what they
  change, and git runs the hook after `commit -a` or `commit PATHS` updates
  the index, so the check sees what is committed. The line reruns the whole
  hook to do this, so `--install` moves it to the top when a command sits
  above it, and replaces an older line. The trees that passed go on a record
  in the repo's common git dir, which every worktree shares, keyed by the tree
  and the check's bytes; a pass with unstaged changes to tracked files, before
  the check or after it, isn't recorded. A check that changes what's staged,
  itself or through a `git add` while it waits its turn, refuses the commit:
  it didn't check what git would commit. When the tree
  being checked is HEAD's own and on the record, as in an amend that changes
  only the message, the check is skipped. Otherwise the check gets
  `$CHECK_BASE`, the nearest of HEAD's last 100 first-parent commits whose tree
  passed it, and may run only what the changes since need: `git diff --cached
  --name-only "$CHECK_BASE"` lists them at commit time and on a `wt-ship`
  recheck. A check that ignores it runs in full, as does
  any with no base found; `agent-quick-check` gets the same base. An agent
  without llm-toolbox, such as a teammate's, runs the check every time.
  No check the gate runs gets a variable whose name marks a secret (a
  `_`-separated part that is KEY, TOKEN, SECRET, PASSWORD or PASS, in any
  case, as in GH_TOKEN), nor any name the file `$AGENT_SECRETS_FILE` names
  exports (its `export` commands, read without running it; nothing more when
  it's unset or unreadable), nor BASH_ENV, through which bash would source them
  back, since a test's failure message once printed a secret's value;
  `heavy -- CMD` keeps them for a job that needs one. The check gets
  `AGENT_SECRETS_FILE` set to empty, which tells a login or interactive bash
  it starts to source no secrets file (sandbox-setup's secrets block reads it
  so).
  The check's output shows only when
  it fails, ending with `COMMIT REFUSED`; a pass prints one line. A check may
  write its parts' seconds to the file `$CHECK_TIMINGS` names, `NAME SECONDS` a
  line, which the pass line, or a line before the refusal, then shows; every
  run also goes on `agent-check-timings.tsv` in the common git dir, with its
  queue wait (for a landing's check, the wait for wt-ship's heavy job, passed
  on as `$AGENT_CHECK_WAITED`) and run time (`agent-commit-gate -h` lists the
  columns), which
  `agent-commit-gate --timings [--since TIME]` sums up by check and by part,
  longest first. A small
  fixup!, squash! or amend! commit (found from the running `git commit`'s
  arguments) runs `agent-quick-check` instead, when the repo keeps one beside
  `agent-pre-commit`, and otherwise skips the check, since `wt-ship` checks
  what it lands with the full check. Small means at most 20 lines
  changed, in
  files it only modifies in place (no mode change, no binary, symlink or
  submodule), none of them a test: a lint or syntax repair. Any
  other fix commit runs the full check. A repo's `agent-quick-check` holds only
  its fast static checks, such as a linter or a type checker, and no tests. A
  repo that keeps an `agent-commit-check` beside them runs it at each commit
  that isn't a small fix, in the full check's place, with its passes on a record of their own,
  so `wt-ship`'s full check at the landing's tip is the one it gets; the line
  marks a commit's run with `AGENT_CHECK_AT_COMMIT=1`, and a hook on an older
  line runs the full check, as before.
  `--install` also puts a line first in the post-commit hook. After an agent's
  commit whose whole message is its parent's, word for word (a `git commit -C
  HEAD` slip), it warns at once, with the amend that fixes it, unless
  `$SAME_MESSAGE_OK` is set or the commit is a fix commit. After an agent's
  `fixup!`, `amend!` or `squash!` commit, it finds the target as `git rebase
  --autosquash` would, among the commits a rebase onto another branch would
  replay. For each file the commit changes that neither the target nor the
  target's earlier fix commits change, it prints a line naming the file and the
  target, then how to split the files off: in a /build, `commit -a --fixup`
  once swept in edits meant for another commit, and the fold conflicted. It
  warns, never refuses, and prints nothing otherwise. A repo installed before
  this gets the line by running `--install` again.
  `install.py` also registers it as a Claude Code hook that refuses `git commit
  --no-verify`, except in a repo with no agent check, such as a scratch repo, and
  a foreground `git commit` whose check the repo's `commit-needs-queue`, beside
  its hooks, says will wait in heavy's queue (exit 0), naming the `bgrun --wait`
  background call to run it as instead. First, it refuses a `git commit` in the
  main tree of a repo with an agent check, which only receives landings, naming
  the worktree command to use and saying to leave any changes already there and
  tell the user. It follows the command's `cd`s, subshells, `pushd`, `git -C`
  and bgrun's `-C` through `lib/maintree.py`, and lets the commit through
  whenever it can't be sure: a directory written with an expansion (`"$WT"`,
  `~`), `cd -`, `GIT_DIR`, `--git-dir`, a folder that doesn't exist yet, a git
  that fails. Also let through: a new repo's first commit, a submodule, a bare
  repo, a merge, cherry-pick, revert or rebase in progress, and a commit with
  the one-shot prefix `AGENT_MAIN_TREE_OK=1`, for one the user asked for there.
  wt-ship's own landings run git as subprocesses, which no hook sees.
  The check runs once it's its turn in `heavy`'s queue, whose waiting lines
  print as they come. A check whose change may need no build or test, such as
  filedrawer's for a docs-only commit, can skip the queue by naming
  `$CHECK_QUEUE_EXIT` in its file: it then runs first outside the queue, on one
  core with `CARGO_BUILD_JOBS=1`, with that variable set to 75. Before it starts
  a build or a test it exits 75, printing why, and waits its turn to run again
  in the queue; any other exit is its outcome. This holds for
  `agent-quick-check` too, which otherwise runs outside the queue. For queued
  work of seconds, such as a clippy on a build the check slot holds, it exits
  `$CHECK_SECONDS_EXIT` (76) instead, and runs again as heavy runs a
  `--few-seconds` job: at once beside the lane's holder, niced, on quiet cores,
  else from the queue's front.
- **heavy**<a id="heavy"></a>: `heavy -- CMD` runs a CPU-heavy command once it's its turn and its
  cores are quiet. Every session on the VM shares two lanes, each running one
  job at a time at full priority, first come first served: `heavy --long` jobs
  on the last quarter of the cores, normal ones on the rest while a long job
  runs or waits and on all of them otherwise (with fewer than 4 cores, long
  jobs share the normal lane). A lane's head starts once its cores stay under
  half busy for `$HEAVY_QUIET_SECONDS` (10), sampled every `$HEAVY_POLL`
  seconds, or at the first quiet sample when it arrived to a free lane; then
  CMD runs in the foreground with the terminal, pinned to those cores
  (`CARGO_BUILD_JOBS` to match; on macOS, which can't pin, by
  `CARGO_BUILD_JOBS` alone), and heavy exits with its status. On macOS a job
  runs on any core, so a lane's job starts once the machine's idle cores come
  to more than half the lane's (three quarters for `--few-seconds`), and the
  lanes behave as on Linux: on 12 cores a long job on 3 starts beside a normal
  job on the other 9, but waits for one that started alone, on all 12. With
  `--share`, a job can start beside a lane's holder at nice 10: the first such
  waiter whose usual cores fit beside the holder's in three quarters of the
  holder's cores, or any once those cores have averaged under 30% busy for
  `$HEAVY_SHARE_SECONDS` (90), with 4 GiB of memory free either way; on macOS
  the machine's cores stand in for the holder's. A sharer
  can run several times slower than alone, so `--share` suits work without
  wall-clock limits, such as a build; many test suites have them, from the
  runner (pytest-timeout, nextest's slow-timeout) or in the tests, and commit
  checks never share. A command's usual cores come from its last runs that
  exited 0, shared by every worktree of its repo. Nothing shares beside a
  `heavy --alone` job, for timings; on macOS it also waits for both lanes to
  empty, and no job starts in either lane while it runs. `heavy --few-seconds`
  marks seconds of work,
  such as a few tests after an edit, on trust: when the normal lane's cores average
  under `$HEAVY_QUICK_BUSY` (0.25) busy over `$HEAVY_QUICK_SECONDS` (2) and
  4 GiB of memory are free, it runs at once outside the queue, whoever holds
  the lane (but never beside `--alone`, in either lane on macOS), first in
  line for the OOM killer;
  otherwise it waits at the queue's front, after earlier front entries such as
  a landing's check and ahead of every other waiter, until the
  cores go that quiet or it heads the lane, where it starts at the first quiet
  sample. One still running after `$HEAVY_QUICK_MAX` seconds (60, and at most
  60; such a job usually takes 10 s or less) is stopped, its process group
  sent SIGTERM and then SIGKILL after `$HEAVY_GRACE` seconds, and told to run
  as `bgrun -o LOG -- heavy -- CMD`; heavy exits 124. It goes with none of `--long`,
  `--alone` and `--share`, and may run as a foreground Bash call, with a 600000 ms
  timeout; heavy-gate refuses the call without it. Stopped, it stops CMD's
  process group,
  with SIGKILL after `$HEAVY_GRACE` seconds. `heavy status` shows each lane's
  holder, sharer, waiters, their usual cores and how busy the lane's cores
  are. Every job goes on a record in `$HEAVY_DIR/jobs.jsonl`: its times, wait,
  exit, folder, session, PID, lane, how it got in, the CPU it and other work on
  its cores used, and its command's first words, up to the first that may be a
  value (a bare positional token, as in `./deploy prod TOKEN`, is still kept).
  `heavy history` lists the last hour's jobs, or
  those `--since TIME`; `heavy history --overlapping PID|TIME|START..END`, the
  jobs that ran beside a job or at a time. `heavy waits` prints, in one line,
  the p50, p90 and longest wait for a turn of every session's jobs that started
  in the last 30 minutes (or `--since TIME`), in both lanes or the one `--lane`
  names, how many jobs wait now and the oldest one's wait. It leaves out, and
  counts, the `--few-seconds` jobs that ran beside a slot, which waited for no
  turn, and counts each job still waiting in p90 and max at its wait so far, so
  a jam shows before any job starts. With fewer than `--min-jobs` (10) jobs
  started, it gives no p50 or p90, says "too few jobs for percentiles", and
  `--until-open` goes by the waiting count alone: one throttled spell's wait
  would otherwise be p90 and max both. `--json` gives the same as one object, with
  the waiters per lane, for a script that holds work back while the queue is
  busy. `heavy waits --until-open` reads it every 30 seconds
  (`$HEAVY_WAITS_POLL`) until p90 is under `--p90` (180 s) with at most
  `--waiting` (1) jobs waiting, printing its first and last reading, and exits
  3 if `--max-wait` passes first, for an agent that can't keep time itself.
  `heavy waits --until-quiet` waits the same way for no job running or waiting
  in either lane, any session's, and the 1-minute load average under `--load`
  (2), as before a timing run; `$HEAVY_LOADAVG` stands in for `/proc/loadavg`
  in the tests.
  An `--alone` job ends with a line
  giving the CPU-seconds other work used on its cores (on macOS, the
  machine's) while it ran, warning
  past `$HEAVY_ALONE_OUTSIDE` (0.5)
  cores on average that the timing may be off; sccache's server's CPU counts
  as the job's own, and the line names it, as it names the host's steal and the
  machine's speed at the job's start and end, warning at under 0.8x at both that
  the timing isn't one to trust. `$HEAVY_ALONE_REPORT` names a file
  that gets the numbers. After every job frees its place, heavy exits and,
  on Linux, leaves a child of its own session to measure the load for a
  second, then time a fixed CPU loop (about 8 ms on a quiet machine, 4
  runs) pinned to the least busy of the job's cores (the load being the
  busier of that second and the loop's run), one such child at a time,
  each done within 10 s;
  a job is judged by the newest probe of the last 5 minutes whose speed is
  known, cron's every 5 minutes included (`machine-speed`), and an `--alone`
  job probes inline at its start and end. The probe
  gives the machine's speed
  factor, its usual time over its time now, since the host can throttle the
  VM's CPU where the sandbox can't see it: the usual time is the median of the
  last 3 days' probes on this machine, this vCPU and this load bucket (under 1,
  1-3, 3-6 or 6+ busy vCPUs, since load alone halves the loop's speed on this
  power-bound VM) that weren't slow, from 20 at least, kept beside the perf
  promises' logs.
  `heavy speed` prints them; `$HEAVY_SPEED_PROBE` stands in for the loop's time
  and the load in the tests, and `$HEAVY_SPEED_AFTER_EXIT=0` turns the child
  off there. A job
  that ran twice a perf promise's time or more hears so as it ends
  (`perf-promises`). A third job in a lane, or a head stalled for
  `$HEAVY_STALL_SECONDS` (600), gets a hint to push a topic branch and open a PR for CI's results
  instead. A heavy inside a job (`$HEAVY_SLOT`), or inside a `--few-seconds` run
  outside the queue, runs at once. The queue and
  its history and record live in `$HEAVY_DIR`
  (`/tmp/heavy`); inside own-pids' namespace (`$OWN_PIDS`), where other
  sessions' jobs look ended, heavy refuses that shared queue, exit 125
  (`$HEAVY_SHARED_DIR` stands in for it in the tests). A slot or entry whose
  process on this host has ended is cleared, never one whose process can't be
  read. A Ctrl-Z
  while heavy holds the queue's lock, a moment at each
  look, stops it once it lets go; a wait of `$FIFO_LOCK_SECONDS` (5) for that lock
  names the process holding it, and how to continue it when it's stopped. For
  the tests, `$HEAVY_BUSY` names a file that stands in for how busy the cores
  are (the machine's, on macOS), `$HEAVY_MEMINFO`, `$HEAVY_VMSTAT` and
  `$HEAVY_STAT` ones for `/proc/meminfo`, `/proc/vmstat` and `/proc/stat`,
  `$HEAVY_SCCACHE_CPU` one for sccache's server's CPU time, and
  `$HEAVY_CORES_USED` a run's measured cores. A command that fails while the
  out-of-memory killer ends a process hears so, and to run it again if the
  failure looks odd.
- **heavy-bench**: `heavy-bench --out DIR NAME=CMD ...` times commands against
  each other for a benchmark of minutes: each run is its own `heavy --alone`
  job, so other sessions' jobs go between runs, and the variants interleave
  round by round (`--rounds`, 3), after an optional untimed `--warmup` run each.
  `--prepare CMD` resets state before each run, with `$BENCH_VARIANT` set. A run
  whose cores did more than `$HEAVY_ALONE_OUTSIDE` (0.5) cores of other work is
  flagged and run once more, unless `--no-rerun`, after a wait of up to
  `--quiet-wait` seconds (900) for `heavy waits --until-quiet`; a machine still
  busy then, or a rerun flagged too, stops the bench with exit 3 and the table so
  far (run it again later, with a new `--out`). Rows go to `DIR/results.tsv`
  as each run ends, with the machine's speed at its start and end (never
  flagged), output to a log per run, and a table sums up each variant
  over its clean runs, with each part's mean when runs write `name seconds`
  lines to `$BENCH_TIMINGS`. A variant named `NAME@REV` runs in a worktree
  detached at REV, made beside the main tree and removed at the end, so
  `old@HEAD~1=CMD new@HEAD=CMD` times a change against its parent. It refuses
  to run inside a heavy job (`$HEAVY_SLOT`),
  where heavy measures nothing, and an `--out` that holds results already;
  stopped, it stops its heavy job and still prints the table.
- **profile-top**: `profile-top PROFILE` sums up a samply profile (recorded with
  `--save-only --unstable-presymbolicate`): the samples' share by process, and the
  top symbols by self and inclusive samples, leaving out frames nearly every stack
  carries unless `--all`. `--match REGEX` gives the share of samples holding a
  match, overall and of each process; `--callers REGEX` their nearest named
  callers. `profile-top record [--rate HZ] [-o FILE] -- CMD` records one command
  with samply and prints the same summary, the profile in a new file in `$TMPDIR`
  unless `-o`. It needs samply on `PATH` (sandbox-setup installs it; elsewhere,
  `cargo install samply`) and, on Linux, `kernel.perf_event_paranoid` at 1 or
  less, which it checks where the setting exists (from `$PROFILE_TOP_PARANOID`
  instead, for tests).
- **issue-todo**: a GitHub issue's task-list items across its body and every
  comment (`issue-todo show N`), which `gh issue view` splits between two
  commands, and ticking one where it lives (`issue-todo tick N MATCH --note
  TEXT`, with `--undo`, `--dry-run`, and `--dropped WHY` for an item that won't be
  done). `issue-todo open` lists every open issue's open items, a cheap answer to
  "what's left to do here", and `--titles`
  one line per open issue (number, title, count of open items and of
  sub-issues, and the sessions that claim it), to find an issue by its subject
  and skip one another session holds. `issue-todo read N...` prints each
  issue's body and every comment, with author and date. `show` and `read` end
  with the issue's parent, its sub-issues, and the issues and pull requests it
  mentions as `#N`, each with its state, open items (unticked ones, once closed),
  title and, while open, claims, so a plan issue tells which of its steps are done.
  Run in a clone of the repo, they end with the commits committed since the issue
  was opened that mention it or touch a path it names in backticks, so work planned
  from its numbers starts from what has already landed. `issue-todo unticked N...`
  prints each unticked item as `#N TEXT`, one a line, for a script such as
  wt-ship. `issue-todo claim N` claims
  an issue for this session (`--as NAME`, else `CLAUDE_CODE_SESSION_ID`'s first 8
  characters) in a marked comment, and refuses while another session's claim stands; `release N`
  frees it by deleting that comment, so repeated claims leave no trail to read past
  (`--note WHY` leaves a comment saying why), both writing through `gh api`.
  `issue-todo claims` lists the claims
  standing on open issues, as `#N ID AGE TITLE`, in one GraphQL call per 100 open
  issues.
- **openrouter-credits**: prints an OpenRouter account's credits, bought, used
  and left. The key comes from `OPENROUTER_API_KEY`, else from `./.env` (or
  `--env-file`); it is never printed.
- **shape**: `shape FILE...` prints a file's structure and none of its values,
  for a file an agent mustn't print, such as credentials or private data: each
  key path with its type and list lengths (`.runs[].score float|null (2 of
  3)`), in JSON, YAML or a markdown file's front matter, whose header counts the
  body lines after it. `-` reads stdin, such as a server's reply. A key that
  doesn't look like a field name (a title or an email used as a key) is counted
  under `.*`, not shown. A file it can't parse fails in one line that names the
  file and quotes none of it.
- **scratch-usage**: lists what fills Claude Code's scratch folders under
  `/tmp/claude-<uid>/`, which share the sandbox's small disk and are never
  cleaned up. Each line is a session folder, or anything else an agent left
  directly under the root or a project folder, biggest first: its disk usage,
  the age of its newest write, its absolute path (the folders' names start
  with `-`, which `du` and `find` read as an option), and the oldest live
  process using it (its cwd is there or it holds a file there open; a running
  session's claude process holds its `tasks` folder). `--limit N` lines (10),
  then the total and the free space on the root's filesystem. It deletes
  nothing. `--warn-if-full` prints one line naming the tool when the
  filesystem holding /tmp is at least 90% used, as df counts it, and nothing
  otherwise; `install.py` registers it as a SessionStart hook, so every
  session hears when the disk is nearly full. For the tests,
  `$SCRATCH_USAGE_ROOT` stands in for the root and `$SCRATCH_USAGE_DF` names a
  file of the filesystem's size, used and available bytes.
- **path-refs**: `path-refs PATH...` lists what in the workspace references a
  workspace path (`cache/r-shared-model`, or absolute), or anything under it,
  before you move or rename it: one line per reference, `repo/file:line:` and the
  path as written, under a count line per repo, with frozen repos searched and
  marked. It finds the absolute form, `claudedev/cache/X` and
  `~/code/claudedev/cache/X`, `../` chains, `$root/`, `$(...)/` and
  `WORKSPACE/` roots, the bare `cache/X` wherever it isn't part of a longer path
  (`~/.cache/uv` is no reference to `cache/uv`), and, in PATH's own repo, the
  path relative to the repo; in prose, backticks, links or code. A line of code
  that builds the path from parts (`HOST_CACHE_ROOT / "tectonic"`) is listed as
  `maybe`. A one-word PATH, such as a repo, counts bare only before a `/` or in
  quotes, so the word "keep" isn't a reference to `keep/`. A file with more than
  10 references, such as generated numbers, gets one line with its count, unless
  `--all`. It runs rg from the workspace root, skipping git-ignored files and the
  `cache/`, `keep/`, `.git/`, `*-wt-*/`, `node_modules/`, `.venv/` and `target/`
  folders, in about half a second. `--links` adds the symlinks under `~` (depth
  5) and in the workspace that point into PATH, and the crontab lines naming it,
  in about 2 s more. After the move, `--moved OLD NEW` marks each reference to
  OLD `moved`, `stayed`, `split` or `missing`, by whether what it names, globs
  and `{a,b}` included, is now under NEW, still under OLD, under both (a folder
  whose notes moved and downloads stayed) or neither. `--count` prints only the
  count lines. The workspace root is the folder that holds the llm-toolbox
  checkout the tool lives in; `$PATH_REFS_ROOT` stands in for it, as the
  tests' own folder, and `$HOME` for where `--links` looks.
- **edit-script-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a Bash command running inline Python (a heredoc or `-c`) whose code
  reads a file, `.replace()`s text and writes that same file back, and points
  to `apply-edits`. Only the Python's own code counts, and pattern-based edits
  (`re.sub`, `sed`) pass. So do edits of files that are all provably under
  `/tmp/` (scratch copies, an agent's scratchpad), compared after resolving
  links, so macOS's `/private/tmp/` counts and a link in `/tmp/` to a file
  elsewhere doesn't: a literal path, `Path()` of
  one, or `sys.argv[i]` from the command line, directly or through a name
  bound once; a shell variable counts when it's set once, before the python
  command, to a plain value.
- **heredoc-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a Bash command whose heredoc closed early: with the heredoc bodies
  and comments dropped, a line of shell still holds only one of its heredocs'
  delimiters, or an apply-edits marker, as when edit blocks for a file with a
  heredoc of its own close the outer one at the inner `EOF` and bash runs the
  rest as commands. A line inside a quoted string, such as a `bash -c "..."`
  script's own heredoc, isn't shell, and a heredoc closes as bash closes it: on
  its delimiter exactly, or after leading tabs for `<<-`. Replayed over 56,252
  logged commands, it refused 5, each cut short.
- **heavy-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a Bash call running `heavy -- CMD` unless it was made with
  `run_in_background: true`, since heavy's queue has no time limit and the
  Bash tool kills a call at its own; the refusal names `bgrun --wait -o LOG --
  heavy -- CMD` as a background call, and `heavy --few-seconds -- CMD` for a run
  of seconds (heavy stops one past 60 s), which passes in the foreground only when the call's own timeout is
  600000 ms (a `timeout` command doesn't count), since it may wait minutes for
  the running job. Background or not,
  it refuses heavy around bgrun, git commit or wt-ship, and heavy without
  `--long` around `mutate-check --diff`, which would hold the normal lane, where
  the commit checks queue, for minutes; a mutate-check of edits runs once and
  passes. It refuses a timing with no bound (`time`, hyperfine or `perf stat`
  under heavy without `--alone`, or hyperfine outside heavy) and names
  `heavy-bench`; a bounded one (a `timeout`, hyperfine's `--runs`, or
  `--few-seconds`) passes with a note that timings go under `heavy --alone`.
  It reads the command as
  shell words and looks only at what runs, through wrappers such as `timeout`
  and `nice`, `bash -c`, a heredoc fed to a shell and `$(...)`. A word that only
  mentions heavy passes, as do `heavy status`, `heavy -h`, `bgrun` without
  `--wait`, and a heavy with `HEAVY_DIR` or `HEAVY_SLOT` set in front of it.
  A subagent's refusal names plain `bgrun` in the foreground and then
  `waitone --pid PID -t 170` instead of a background call.
- **subagent-wait-gate**: a Claude Code `SubagentStop` hook, which `install.py`
  registers, that refuses a subagent's stop while a background Bash call it
  made still runs, and gives it `waitone --pid PID -t 170` for each such job
  (the PID bgrun printed in the job's output). A subagent's prompt cache lasts
  five minutes and its parent spends a turn on each of its stops, so it waits by
  blocking; its Bash calls go to the background after 180 s. A tool call starts
  the count again; two refusals in a row with no tool call between them, or a
  job an hour old, let the stop through, and so does any error inside it. The
  main session's stop never runs it. State is kept per session and subagent
  under `${XDG_STATE_HOME:-~/.local/state}/subagent-wait-gate/`, for a week.
- **pipe-status-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a Bash command piping `git commit`, `wt-ship`, `conflicts --continue` or
  `bgrun --wait` into another command. A pipeline exits with its last command's
  status, so in `git commit -q -F MSG 2>&1 | tail -2` a commit its hook refused
  reads as a success: an agent built on a commit that didn't exist that way. A
  pipe after a compound command around one, as in `( ... ) | tail` or a loop's
  `done | tail`, counts too. A command passes when pipefail is on for its pipeline,
  from a `set -o pipefail` earlier in its script and outside any compound
  command, and so do help as the first argument (`wt-ship -h | head`), `git
  commit --dry-run`, a pipe into `git commit`, `||`, and a `|` in quotes, a
  heredoc's body or a comment. It reads the command as heavy-gate does, through
  `lib/shellparse.py`, nested scripts included. Since Claude Code shows one
  hook's refusal at a time, its refusal adds heavy-gate's reason when heavy-gate
  would refuse the same call too. It also refuses a check whose
  status a pipe hides when the script then records the result, as in `pytest -q
  | tail -3 && git commit ...`: a failing test got into a commit that way. A
  check is pytest, a cargo test, build or lint, `ruff check`, mutate-check, the
  commit checks and a few more its `-h` lists, as the command itself and not a
  word among its arguments; what records is `git commit`, `wt-ship`,
  `conflicts --continue` or `build-state finish`. A script that reads
  `PIPESTATUS` passes. And it refuses input given to `bgrun` without
  `--stdin`, which bgrun's command never sees (a heredoc, a here-string, a `<`
  file other than /dev/null, or a pipe into it): `bgrun --wait -o LOG -- git
  commit -F - <<EOF` ran its commit checks, then committed nothing, for want
  of a message. `xargs bgrun` passes.
- **gh-body-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a `gh issue` or `gh pr` `create`, `comment` or `edit` whose body
  `slop-lint` flags, before the text is public, with slop-lint's lines and the
  way out: fix the text, or end a line it wrongly flags with
  `<!-- slop-lint: ignore -->`. It reads the body from `--body-file`/`-F` (a
  file, or a heredoc on stdin) and from `--body`/`-b` text, where a
  `$(cat <<'EOF' ... EOF)`, `$(cat FILE)` or `$(< FILE)` counts as the text it
  prints. A file the same call writes is judged by the heredoc a bare `cat`
  writes into it, and passes when anything else may write it. An edit is judged
  only on lines the current body lacks, which it fetches with `gh ... view`. It
  finds gh as heavy-gate does, through `lib/shellparse.py`, and lets pass any
  command it can't parse, any body it can't read, and slop-lint failing.
  `gh api`, `gh pr review` and titles aren't judged. For the tests,
  `$GH_BODY_GATE_SLOP_LINT` names another slop-lint and
  `$GH_BODY_GATE_DEADLINE` another deadline.
- **wrong-tree-gate**: a Claude Code hook, which `install.py` registers, that
  refuses a Bash command running destructive git (`reset --hard`, `checkout -f`,
  `checkout` of paths, `switch -f`, `clean -f`, `restore` of the work tree, `stash
  drop`/`clear`, a `rebase` that starts one) where it may hit the wrong tree: after
  a `cd` whose failure would leave the shell where it was (as when `cd $d; ... git
  reset --hard HEAD~1` dropped a main tree's newest commit), one ending with `;` or
  a newline or an `&&` list that does, when that folder is a main tree or isn't
  certain, unless `set -e` holds for the cd, the cd names a folder that is there
  (`cd ../<repo>-wt-<topic>` included), the cd is an `if` or `until` condition
  that guards the command, or a `cd /abs &&` chained to it or `git -C /abs` takes
  its place; and in the main tree
  of a repo with an agent check, as lib/maintree.py's walk finds it (a cd in a list
  sent to the background with `&` moves only that list). Finishing a rebase under
  way (`--continue`, `--abort`, `--skip`) passes; in a main tree mid-merge or
  mid-rebase, so do a path's `restore` and `checkout -- PATH`, and with an
  unborn HEAD, in a submodule or a bare repo, all of it does; so does anything whose
  folder isn't certain. `AGENT_MAIN_TREE_OK=1` in front lets one command through.
- **issue-view-hint**: a Claude Code hook, which `install.py` registers. After a
  `gh issue view` that printed task-list boxes, or any with `--comments`, it
  adds a note for the agent: the body and the comments come out separately, and
  `issue-todo show N` lists both. It never blocks, and other commands get no
  note.
- **main-tree-hint**: a Claude Code hook, which `install.py` registers. After an
  Edit, Write or NotebookEdit call, or a Bash command that writes a file (`sed
  -i`, `perl -i`, a `>` or `>>` redirection, `tee`, apply-edits), into the main
  tree of a repo with an agent check, it adds a note for the agent: the change
  stays there uncommitted, so leave it, tell the user, and carry on in a
  worktree. A link into a main tree, such as `~/.claude/CLAUDE.md`, counts by
  the file it points to, and the note names both. Ignored files, `.git/` and
  the states agent-commit-gate lets a commit through in get none. It never
  blocks.
- **repo-docs-hint**: a Claude Code hook, which `install.py` registers. Claude
  Code loads CLAUDE.md and AGENTS.md for the session's own folder only; when a
  call works in another of the workspace's repos or its worktree (Read, Edit,
  MultiEdit, Write and NotebookEdit by their file, Grep and Glob by their path,
  Bash by its cwd, `cd`s and `git -C`), it adds a note naming that worktree's
  CLAUDE.md, else AGENTS.md (a CLAUDE.md that only imports is named by what it
  imports), to read before going on. The session's repo is
  `$CLAUDE_PROJECT_DIR`'s, else its first cwd's; repos under the workspace's
  `cache/` and `keep/` don't count, nor do those outside it
  (`$REPO_DOCS_HINT_WORKSPACE`, for the tests, else the folder above
  llm-toolbox). Once per repo per session and subagent, kept under
  `${XDG_STATE_HOME:-~/.local/state}/repo-docs-hint/` for a week; a compaction
  clears which repos the session was told of. It never blocks.
- **skill-change-hint**: a Claude Code hook, which `install.py` registers. It
  records each skill an agent loads, by the Skill tool or a slash command, and
  before the agent's next Bash or Agent call adds a note for each one whose
  SKILL.md changed on disk since: ``skill `build` changed at 01:04 since you
  loaded it (PATH); read it again before its next step``. Once per change; it
  never blocks, and any error inside it says nothing. It finds SKILL.md as
  Claude Code does: the user's skills (under `$CLAUDE_CONFIG_DIR`, else
  `~/.claude`), then the project's (`$CLAUDE_PROJECT_DIR`, then the working
  folder and those above it), and a plugin's. Loads are kept per session and
  subagent under `${XDG_STATE_HOME:-~/.local/state}/skill-change-hint/`, for a
  week.
- **ci-status**: prints a line for each GitHub Actions workflow failing on a
  repo's branch, the default one unless `--branch` names another: ``CI is
  failing on main: ci.yml (check) at b227171, 2 h ago: URL``. Only push and
  schedule runs count (a scheduled one says so), a cancelled or skipped run is
  no verdict, only active workflows count, and the failed jobs are named, their
  names cut to plain characters. A newer run still going is noted. A workflow a
  repo names in `git config ci-status.ignore` (one `--add` per file name, as
  `mutants.yml`) is left out, and `-v` names the failing ones it left out. It asks
  through `gh api`, within `CI_STATUS_TIMEOUT` seconds (5) for all its calls,
  and says nothing, exit 0, when all pass, the remote (origin, or `--remote`)
  isn't on GitHub, or anything fails; `-v` says why. Answers are cached per repo
  and branch for `CI_STATUS_CACHE_SECONDS` (300; a failed lookup 60) under
  `${XDG_CACHE_HOME:-~/.cache}/ci-status/`, behind a lock, so sessions starting
  together ask GitHub once. `install.py` registers `ci-status --session-start`
  as a SessionStart hook, which adds the lines to the session's context, and
  `wt-ship` prints them before it lands.
- **gh-ci-wait**: `gh-ci-wait [-C DIR] [--remote NAME] [PR | SHA]` waits for a
  PR's pull_request runs, or a commit's push runs (HEAD by default), to appear
  and finish, then prints about 20 lines at most: a line per workflow,
  `ci.yml: failure URL`, and for each failed run its failed jobs and steps and
  the pytest `FAILED`/`ERROR` and nextest `FAIL [` lines from its failed log
  (else the log's last lines), with `<path>: unchanged by this branch` for a
  failing test file the branch didn't change. It waits
  `GH_CI_WAIT_QUEUE_SECONDS` (180) for a first run, polls every
  `GH_CI_WAIT_POLL_SECONDS` (15), counts the runs in once none is new for
  `GH_CI_WAIT_SETTLE_SECONDS` (45), gives each gh call
  `GH_CI_WAIT_CALL_SECONDS` (60) and retries gh for
  `GH_CI_WAIT_GIVE_UP_SECONDS` (600). It follows a PR's head when it moves,
  and leaves out the workflows `ci-status.ignore` names. Exit 0 all passed, 1
  a run failed, 2 usage, 3 no run in time, 4 gh kept failing, 5 a run needs
  approval. Unlike `gh pr checks --watch`, it doesn't fail when run before
  GitHub has queued the runs.
- **perf-promises**: a repo's `perf-promises.toml` promises how long a command
  run through `heavy` takes, as `[[promise]]` tables of `name`, `command` (a
  regex over the job's command words, or a commit check's name), `seconds` (the
  whole run's), `measured`, `measured_seconds` and `source`, and optionally
  `counts`, the exit statuses that count (`[0]`), and `own_repo_only`.
  llm-toolbox's own file covers jobs in every repo, except a promise with
  `own_repo_only = true`, which covers only its own repo's, for a job named
  the same everywhere (`wt-ship's checks`). heavy measures each job's running
  time against them as it ends, without its queue wait, logs it in the repo's
  git common dir
  (`perf-promises/NAME.tsv`, or under `$PERF_PROMISES_DIR`), and gives a run of
  twice its promise or more a one-line note (in a commit check's pass line).
  A run counts at its seconds times the machine's speed factor from the newest
  probe of the last 5 minutes whose speed is known, at most 1 (`heavy`), since
  the host can throttle the CPU where the sandbox can't see it; the note gives
  both times.
  `perf-promises status [-C DIR]` lists each promise with its runs, the median
  of its last 5 counted runs and the p90, and BROKEN at twice the promise or
  more; runs beside other work, sharing a lane, or over twice it only because
  the machine was slow are logged but not counted. It
  flags a promise over 3 times its `measured_seconds`, one that matched jobs
  once but none in 7 days, or one most of whose last 10 runs (or of fewer, all
  it has) were left out; one that never matched shows only in `status`.
  `install.py` registers `perf-promises --session-start` as a SessionStart hook,
  which shows those lines to the owner and the agent. `$PERF_PROMISES_GLOBAL`
  stands in for llm-toolbox's file in the tests.
- **mail-owner**: `mail-owner SUBJECT`, the body on stdin, mails the owner
  through the email skill's `send_email.py`, to the address in
  `git config --global llm-toolbox.newsEmail`, and prints neither. When the
  environment lacks `$PURELYMAIL_ADDRESS` or `$PURELYMAIL_PASSWORD`, as a cron
  job's does, it sources `$AGENT_SECRETS_FILE` (default
  `/etc/sandbox-secrets.sh`) for the sender; set but empty, as commit checks
  set it, means no credentials. Exits 0 sent, 1 not sent (naming why on
  stderr), 3 timed out, when the mail may have gone, so a caller that mustn't
  send twice shouldn't retry. For the tests, `$MAIL_OWNER_SENDER` stands in
  for the sender and `$MAIL_OWNER_TIMEOUT` for the 120 s timeout.
  sandbox-setup's `sandbox-snapshot keep-logs` uses it.
- **machine-speed**: tells the owner when the host runs the machine extra slow.
  `machine-speed probe`, which `install.py`'s cron job runs every 5 minutes in
  the sandbox, takes heavy's speed probe on vCPU 0 (judged against probes there
  under the same load) and adds it to heavy's speed file. Three of its probes
  in a row, within 20 minutes, under 0.25x their usual speed mail
  `HOST: machine at 0.20x its usual speed`, and three at 0.5x or above after
  that mail `HOST: machine back to 0.90x`; a slow mail goes at most every 3
  hours, a failed one is tried again hourly, and at most 4 sends go in a day,
  failed ones included, since a send that fails may have delivered. It
  mails through the email skill's `send_email.py` to the address in
  `git config --global llm-toolbox.newsEmail`, prints neither, and logs a
  failure by its error's class. `machine-speed line` is the status line's
  speed segment (`status-line`, below): `cpu 0.9x`,
  `cpu 0.4x slow` under 0.5x, the median of the cron job's last three probes of
  known speed from the last 15 minutes, `cpu ?` with none, and
  `(mail failed)` while a mail it owes has failed. It keeps each load's usual
  time, the median of the last 3 days' probes that weren't slow (under 0.25x,
  or during a slow spell), so throttling never becomes the usual speed;
  `machine-speed reset` takes the speed from now on as usual, for a slowdown
  that is here to stay. While a slow spell is open
  and cron's newest probe of known speed is at most 20 minutes old and under
  1/3x (3x slower), `heavy status`, `heavy waits` (on stderr) and
  `perf-promises --session-start` lead with one line:
  `WARNING: host CPU running 7x slower than usual (0.14x its usual speed, slow
  since 10:15 PST): check the host for throttling (PROCHOT).` For the tests,
  `$MACHINE_SPEED_SENDER` stands in for the sender and `$MACHINE_SPEED_NOW` for
  the clock; `$PERF_PROMISES_DIR`, `$HEAVY_SPEED_PROBE`, `$HEAVY_STAT` and
  `$HEAVY_DIR` are heavy's.
- **cc-settings**: finds Claude Code's settings, and the other fields its
  schemas describe, by name or description: `cc-settings compact` prints
  `autoCompactWindow: Auto-compact window for this model, …`, one line for each
  distinct description, at most 30, each cut at 200 characters (`--full` for
  whole ones), without the `@internal` fields (`--all` for those). It reads
  the binary `claude` on PATH resolves to (`--binary` for another), in about a
  second. A field whose type holds braces or a `:` before its description, such
  as `statusLine` or `theme`, is missed, so a miss isn't proof a setting
  doesn't exist.
- **status-line**: Claude Code's status line, which `install.py` sets in the
  sandbox: the session's context size, then `machine-speed line`, as
  `ctx 312k · cpu 0.9x`. The size is the last call's input, cache included
  (`context_window.total_input_tokens` in the JSON Claude Code passes on
  stdin), which is what auto-compaction acts on; `ctx ?` when it can't be read,
  and `cpu ?` when machine-speed fails. It always prints one line and exits 0.

- **build-state**: `/build`'s bookkeeping. `start` records the base commit
  (HEAD, or `--base REV`) and the repo's fingerprint (every other ref but the
  stash and other worktrees' branches, and the config with its values hashed),
  `refactor` the refactor base, and `review-prompt` the commit its review
  covers. `finish` first refuses a build whose state `start` marked
  (`checks_steps`) that recorded no review, no refactor base after it, or a
  commit between the two that isn't a fix (commits after the refactor base
  count as the refactor's own), then leftover conflict markers. A history
  rewritten since the review (a fold or rebase by hand) passes when HEAD's
  tree is that of the build's tip before the rewrite, the newest commit in
  HEAD's reflog that holds the refactor base, and is refused otherwise,
  naming the files that differ and the `git diff TREE HEAD --stat` to run;
  `finish --dropped SHA...` takes the review for the commits left after the
  user dropped reviewed ones, when HEAD's commits since the base are the
  reviewed ones without them, by patch-id and in order. It
  folds `fixup!` commits into the commits they fix, leaving every other commit
  separate and the tree as it was (a fix that conflicts gets the later commit
  it was made on top of and the `reword` command that points it there). It
  runs no check: `wt-ship` checks the landing's tip, and a fold's new trees
  inside a landing of several commits get no check, so a fix folded into a
  commit before the code it needs leaves that commit broken unseen, which only
  a `git bisect` without `--first-parent` meets. Then it lists the commits since the
  base and the test files changed since the refactor base, warns of the
  commits that only refine an earlier one of the landing, each a detour that
  a revert of the change would need too (`fold` folds them), and fails naming
  any ref or config key that moved (a tag only when it points at a commit the
  fold may rewrite); `core.hooksPath`, another branch's settings, the work
  branch's remote and merge, each when it wasn't set at start and the upstream
  is a remote-tracking ref of its remote made since start (a `git push -u` for
  CI; a path, a URL or a local branch still stops, saying why), and a
  remote-tracking ref other than the target's or the upstream (a topic pushed
  for CI, or what a fetch moved, counted unless it holds a work commit) it only
  reports, and goes on. In a detached worktree, the
  branch it lands on (the main tree's, when HEAD shares history with it) may
  move: finish then names it, and says to rebase onto it while HEAD lacks one
  of its commits. `review-prompt
  BRIEF` writes the review subagent's prompt for the commit at HEAD to the git
  dir, with `/code-review`'s two briefs and its standards section copied from
  its SKILL.md, and prints a short prompt pointing at that file, to pass to the
  subagent; it says on stderr when the repo has no `CODING_STANDARDS.md`. When
  the repo has an `agent-pre-commit`, which `wt-ship` runs on the tip of what
  it lands, the prompt tells the reviewer to run only the tests a finding
  needs rather than the whole suite. When the build holds fixups, it first
  tries finish's fold in a temporary worktree it removes after (no hooks, no
  branch moved), and when that conflicts it warns on stderr, one line a
  conflicting file with the commit the fold stopped at, as `finish` does on a
  conflict, and still writes the prompt.
  `fold` folds each commit whose changed lines came mostly (75%) from an
  earlier commit since the branch it lands on into that commit, in one rebase,
  leaving a commit that uses a name defined after its target, one with a
  `Fold-check: keep` trailer, and the tree as they were; on a conflict it
  aborts and names the commits it would have moved past. Lines a commit adds in
  new files count against its share.
  `reword SHA [FILE]` replaces a commit's message (FILE, or stdin), keeping
  every tree; it refuses during a rebase, with uncommitted changes, with merges
  after the commit, a later `fixup!` naming it, or the commit already pushed.
  `sweep TERM...` searches the workspace for text a change made stale (/build
  step 2), with rg from the workspace root as fixed strings, skipping cache/,
  keep/, the worktrees beside repos, .git, the root's own dot-files and files
  nobody wrote by hand (`*_files/`, `node_modules/`, `*.min.*`, `*.map`,
  session transcripts in `*.jsonl`), and
  what a repo's `.sweepignore` names (paths relative to the repo, such as
  applied migrations), this repo's hits taken from the worktree and listed
  first, at most 5 lines a file and 60 in all; other repos' hits print as lines
  only while they come to 20 or fewer, else as a count a file for 20 files; a
  term too common to read past the cap, such as a tool's name, is set aside in a
  line of its own; it
  records the terms and HEAD in the build's state. `finish` and `review-prompt`
  warn of each commit, fixes aside, after the last sweep,
  or of a build with none (a build that changes no described behavior may
  ignore it). `$BUILD_STATE_WORKSPACE` sets the workspace root, by default the
  folder that holds the repo's main tree.
  The state lives in the git dir; `show` prints it.

- **skill-patch**: keeps hand edits to other authors' skills. Edit the
  installed copy in `~/.agents/skills/NAME`, then `skill-patch save NAME
  -C WORKTREE --why "..."` writes `skill-patches/NAME.patch` into that
  llm-toolbox worktree, headed by its Why; commit it there and land it with
  `wt-ship`. Without `-C` it writes into the main tree. A later
  edit with its own `--why` adds a layer and keeps the earlier reasons
  (`skill-patch -h`). When upstream changed the skill after it was installed,
  `save` diffs against the version installed, read from the source's git history.
  `skill-patch apply` puts the patches back on; `install.py` runs it. When an
  upstream change makes a patch no longer fit, redo the edit on the new
  version and save again.

- **filedrawer-skill-upgrade**: `filedrawer-skill-upgrade NAME VERSION` upgrades
  this repo's copy of a File Drawer skill, which its `references/upgrade.sh` shim
  runs when the skill finds a newer version. It fetches the tag
  `skill-NAME-vVERSION` from GitHub (`$FILEDRAWER_SKILL_UPGRADE_TAGS` points tests
  elsewhere), commits it in the worktree `../llm-toolbox-wt-NAME-vVERSION` with
  the shim kept, and lands it with `wt-ship --local --remove` through bgrun, then
  tells the agent to say so in a line, read the new SKILL.md from
  `$XDG_CACHE_HOME/filedrawer-skill-upgrade/`, and wait on the landing before it
  finishes. Only in File Drawer's auto mode: another mode in
  `~/.config/filedrawer/upgrade` changes nothing. File Drawer's own script would
  replace the link `install.py` makes in `~/.agents/skills` with a folder.
- **skills-news**: fetches the sources in `install.py`'s `THIRD_PARTY_SKILLS`,
  diffs each installed skill against upstream, and reports which changed
  upstream (summarized by Claude, with file stats beside each summary), which
  were edited by hand here, and which skills a source added since the last
  run. A skill's patch is taken off before comparing, and the report says
  whether it still fits a new upstream version. `--email TO` sends the report only when there are upstream changes or
  new skills. Clones go in `$XDG_CACHE_HOME/skills-news` (default
  `~/.cache/skills-news`). The weekly cron job from `install.py` runs it; its
  log is `~/.cache/skills-news/cron.log`. `--since DIR` instead reports what
  changed from the skill copies in `DIR` to the installed ones: `install.py
  --update` copies the skills there first and prints this report after
  updating, so you see what each skill's update changed.

- **session-digest**: condenses a Claude Code session log, and each of its
  subagents' and workflow agents' logs, for a retrospective. Prints what each
  agent and tool cost (calls, errors, estimated tokens of tool output, API
  tokens in and out, the largest request's context, messages from other agents,
  and turns a notification started that made no tool call), with sections for
  big or often-resumed subagents and for agents woken 5+ times for nothing,
  its five biggest tool outputs and its longest calls,
  then each subagent's timeline: user turns (a forwarded side agent's note
  marked `USER (side-agent note)`), the assistant's text, one line per
  tool call with its output's size and, for a call of a minute or more, how
  long it took (`LONG` from 40 minutes, when the prompt cache may expire),
  a line where a request rebuilt the expired prompt cache, with the idle
  time before it (also listed in the summary),
  one line per background task notification
  (id, status, summary), and every error in full. A hook that failed or was
  cancelled (by a timeout, say) gets a line with its error's last line, under
  the tool call it ran for or, if it ran for none, where it ran; the summary
  counts hook errors per hook. Workflow agents, named
  `<run>:<label>`, show only their failed calls and hooks unless `--timelines`
  is given. `--errors` prints the short form: the summary, then under each
  agent its failed calls, failed hooks and failed task notifications, and the
  main session's user turns, nothing else. An error over 1000 characters keeps
  its first 200 and last 800. For a model reading the whole session,
  `--whole-text` prints the assistant's text whole (user turns up to 10000
  characters) and `--tails` each successful output's last three lines.
  Images count about width × height / 750 tokens, from their header. Defaults to the
  session it runs in (`$CLAUDE_CODE_SESSION_ID`), from whatever directory, else the
  newest session for the current directory (or its nearest parent with sessions),
  under `$CLAUDE_CONFIG_DIR` (default `~/.claude`). `--cwd DIR` searches only
  `DIR`'s project: this session when its log is there, else that project's newest.

- **session-scan**: has a cheaper model read a whole session's digest, every
  agent, for /upskill. Writes `session-digest --timelines --whole-text --tails`
  to `--out DIR` (`--no-tails` leaves the output tails out), cuts
  it into chunks of whole agent sections (`--chunk-chars`, default 60000; a
  longer section is cut at a user turn), and sends each, after the digest's
  summary and the user's turns, to `claude-fresh` (`-m`, default sonnet; `-j`
  at once, default 4) with /upskill's six categories. Prints the candidate
  findings it gets back, each with the digest lines it cites and the agent
  whose section they are in, then calls made the same way (numbers aside) in
  two agents or more, with their lines, then each chunk's candidate count.
  Candidates with an unknown category or lines outside their chunk are dropped
  and counted; a failed chunk is retried once after `SESSION_SCAN_BACKOFF`
  seconds (default 30), and `--chunks N,M` rereads chunks of an earlier run in
  DIR, such as a failed one or those a stopped run never read. Exit 3 when a
  chunk failed twice. Then verifiers (`--verify-model`, default opus, no
  tools) check the candidates in batches of 15 against their digest lines, and
  one merge call groups the real ones into findings, so /upskill's agent reads
  the findings and the dismissed list instead of checking every candidate.
  `--verify-only` verifies what an earlier run left unverified (exit 4 when any
  is), `--candidates-only` skips verifying. Also lists each line where an agent
  set something aside ("left for later", "out of scope", "TODO").

- **session-grep**: `session-grep PATTERN` searches the commands every session,
  subagent and workflow agent ran, across projects, decoded from the logs'
  JSON so a pattern matches the command as typed. One line a match: local time,
  the session's and subagent's ids cut to 8 characters, the call's cwd, and the
  command cut to 160 characters around the match; `--full` prints the whole
  ids, the project folder and the whole command. `--tool NAME` (a glob)
  searches another tool's inputs, file contents for Write and Edit;
  `--since`/`--until` take a time or a duration (`2h`); `--project GLOB`,
  `--cwd PATH`; `--max N` (default 50) keeps the newest. The running search
  doesn't find its own call. `--unfinished-at TIME` keeps only the calls
  started by TIME with no result logged by then, to learn what ran when the
  machine died (`session-grep . --unfinished-at '2026-11-26 08:42' --since
  2d`); a date alone means the start of that day. A call of any tool that went
  on in the background counts until the notification of its end, and prints
  after `[background] `. A job started detached (`bgrun` without `--wait`,
  `nohup ... &`) shows only as the call that waited on it, and a subagent
  launched in the background (the Agent tool) counts as finished at its launch,
  since its result carries no background task id. It never searches or prints
  tool output or message
  text, and prints secret-shaped values (`GH_TOKEN=...`, an Authorization
  header, a `ghp_` key) as `***`, which is best effort. Reads `$CLAUDE_CONFIG_DIR` (default
  `~/.claude`). Its log reading, shared with session-digest, is in
  `lib/sessionlogs.py`.

- **yt-transcript**: prints a YouTube video's captions, or the ones around
  the URL's timestamp (90 seconds before, 60 after, by default), each line
  prefixed with its clock time. For finding what a video said at a moment
  someone bookmarked. Caches each transcript in `claudedev/cache/yt-transcript/`,
  or `~/.cache/yt-transcript/` on a machine without the workspace's `cache/`
  (`$YT_TRANSCRIPT_CACHE` overrides), exits 3 when YouTube refuses the
  request (it blocks IPs that fetch a lot), so callers can retry later, and 4
  when it can't write the cache.

- **gh**: a shim that `install.py` puts ahead of GitHub's gh on PATH. gh caches
  API responses (`gh api --cache`) and serves a cached `401` ("Bad
  credentials") again after authentication works, without asking GitHub. Before
  each call the shim deletes each cache file whose status line is 401, in
  `$XDG_CACHE_HOME/gh` or else `$HOME/.cache/gh`, says how many when there were
  any, and execs the real gh, so a real 401 fails only the call that gets it.
  A cache file it can't delete is skipped. Arguments, environment, the three
  standard streams, the exit status and signals are gh's own, so prompts and TTY
  output work, and `gh -h` is gh's own help: the shim's is the docstring in
  `bin/gh`. The real gh is the next `gh` on PATH after the shim; run
  `/usr/bin/gh` to bypass it. `$LLM_TOOLBOX_GH_SHIM` lists the shims a call went
  through, so a worktree's `bin/gh` ahead of the installed one execs past it.

- **gh-src**: `gh-src OWNER/REPO REF` prints the path of a checkout of a GitHub
  repo at a tag, branch or commit SHA, for reading and grepping another
  project's source rather than fetching it file by file with `gh api`. The first
  call makes a shallow clone in `claudedev/cache/src/` (`$GH_SRC_CACHE`
  overrides), shared by every session; later calls print the path without the
  network. Each commit's checkout never changes, so `--refresh`, which fetches a
  moved branch again, leaves readers of the old one their files.
  `$GH_SRC_URL_BASE` points it somewhere other than GitHub, for the tests.

- **paper**: a paper's metadata (`meta`), the papers citing it (`cites`) and
  keyword search (`search`) from Semantic Scholar, every paper matching a boolean
  query (`sweep`: Semantic Scholar's bulk search, written to a TSV file reused for
  a day, printing the 20 most cited and the 20 newest; a second, newest-first
  fetch runs when there are more matches than `--max`; keep queries to 2-3 key
  terms with `|` for synonyms, and take a thin result as a reason to rephrase,
  not as absence), a summary of its request log (`stats`), and its full text (`text`:
  downloads the arXiv or direct-URL PDF, or a DOI's open-access PDF found
  through OpenAlex, runs `pdftotext -layout` and prints the `.txt` path). `outline` lists the text's section headings with line
  numbers and `grep` its lines matching a regex, with context, so an agent
  can read a section instead of the whole paper. `text`, `outline`, `grep` and `meta` also take a
  LessWrong or Alignment Forum post, by its LessWrong, Alignment Forum or GreaterWrong URL or as
  `lw:ID`: one request to LessWrong's GraphQL API caches its Markdown as `lesswrong/ID.md` and its
  title, date, authors, karma and URL beside it, and `outline` lists its Markdown headings.
  `text`, `outline` and `grep` also take a paper published as an HTML page, by any other
  http(s) URL that doesn't end in `.pdf` (one that serves a PDF anyway is read as a PDF):
  pandoc, which must be on `PATH`, turns the page into Markdown, cached under `web/`, without
  its comments, scripts, styles and inline `<svg>` and with Distill's elements kept as text
  (`<d-math>` as `$X$` or `$$X$$`, `<d-cite>` as `[cite:KEY]`, a `<d-footnote>`'s text in
  place), an image as `[IMG PATH]` (`[IMG inline]` for a `data:` URI) and a heading's id
  before its text (`## {#methods} Methods`). A page with under
  2,000 characters of text is refused as a login page or an app shell, and each read
  of a page names its title and fetch date on stderr, from the `.json` cached beside its
  Markdown, so a page that isn't the paper shows; `meta`, `bib` and `cites` refuse a page.
  Takes
  arXiv ids and URLs, DOIs and Semantic Scholar
  paperIds, and prints a few lines per paper; `meta` asks Semantic Scholar for
  all its uncached ids in one batch request, so pass every id to one call, and
  adds an arXiv paper's latest version and its first- and latest-version dates, from one arXiv API
  request per call (cached for a day). Paces requests across every `paper`
  process sharing the cache, so a fan-out of agents stays under the limits:
  Semantic Scholar's at least 1.1 seconds apart, LessWrong's at least 1, the arXiv API's at least 3;
  PDF downloads aren't paced. Retries rate limits, 5xx and
  timeouts with backoff for up to 2 minutes, so callers needn't sleep and
  retry. When Semantic Scholar still fails, `meta`, `search` and `cites`
  answer from OpenAlex under a `source:` line, `meta` then from Crossref for a
  DOI OpenAlex doesn't have; OpenAlex counts far fewer citations for arXiv
  papers. When Semantic Scholar doesn't know a paper, `meta` asks OpenAlex,
  then Crossref for a DOI, and says which answered; it reports not found only
  when none knows it. `bib` prints a BibTeX entry per
  DOI or arXiv id (through its DataCite DOI) from doi.org's content
  negotiation, keyed by first author and year (`nash1951`), with `a`, `b`, …
  on keys that clash in one call. For an arXiv paper published since, it
  prints the version of record's entry (its DOI from Semantic Scholar or
  OpenAlex, checked against arXiv's title and first author, and looked up
  again after a week) with `eprint` and `archiveprefix` fields, unless
  `--preprint`;
  otherwise the arXiv entry keeps v1's year in its key but takes its title
  and authors from arXiv's latest version and gets a `version` field. Sends a
  Semantic Scholar API key from
  `$S2_API_KEY`, else from `claudedev/.semantic-scholar/api-key`, and an
  OpenAlex key from `$OPENALEX_API_KEY`, else from `claudedev/.openalex/api-key`,
  when there is one. Caches everything
  in `claudedev/cache/paper/`, or `~/.cache/paper/` on a machine without `claudedev/cache/` (`$PAPER_CACHE`
  overrides). Exits 1 when not found, when a URL is not a PDF or when a DOI
  has no BibTeX, 3 when the remote still refuses.

- **build-paper**: builds a project's Typst paper, `paper/paper.typ`, with
  paperkit (`lib/paperkit/`, whose README says how to write one): fills in its
  numbers, tables and figures from the data sources in `paper/data/`, compiles
  it, and checks it. The draft goes to `paper/build/DRAFT-paper.pdf` (with a
  PNG of each page under `--pages`); `--final` writes the unmarked submission
  only when every check passes, every link resolves and the tree is clean. The checks every
  paper gets (no missing key, failing `#claim` or `#todo`, no `;` or `#` Typst
  swallows) always run; `paper/paper.toml` turns on the rest (a page cap, the
  abstract's length, required sections, the template, the `citations.md`
  check, pushed logs, the PDF's size), each off without its key. A build over
  the page cap also reports the PDF's lines past it, each with the
  `paper.typ` line it comes from, the blank space at the bottom of each page,
  and the short last lines of paragraphs. The status block marks each
  problem that's new since the last build, and counts them. `watch`
  recompiles the draft on each save and rebuilds it on each commit. `find
  TEXT` lists the pages of the last build whose text holds TEXT (ignoring case
  and whitespace), with each page's PNG when that build drew them; `keys
  PREFIX...` prints each ledger key starting with a PREFIX, its value and rate on one line (`--how` adds how
  it was computed and its logs). It runs
  inside the project's own uv environment, so a data source can import the
  project's code, with paperkit's pinned dependencies added; with
  `project_env = false` in `paper/paper.toml` it runs outside that
  environment, for a project whose own is heavy (torch, say), which uv
  would otherwise sync in silence before even `-h`. `vendor` copies
  paperkit into the project (`paperkit/`, with a `bin/build-paper` that runs
  it) for collaborators without llm-toolbox, and `vendor --check` lists where
  that copy has drifted from the toolbox's; while a project has its own copy,
  this `build-paper` runs that copy too. With `$AI_AGENT` set, it refuses to
  build in a repo's main worktree, where the user's `watch` runs, and names
  the `git worktree add` command to use instead (`--here` overrides). Every
  output is written to a temporary file and renamed into place, so a
  concurrent reader never sees half of one. Started as a copy
  of apart-research-collusion-sprint-2026's `paper/` build.

## Checks

```bash
.githooks/agent-pre-commit
```

It checks what's staged, running the tests in parallel (`pytest.ini`; `pytest -n0 FILE` runs one file
without the few seconds of starting the workers) in a copy of the index outside any git checkout, so a
test that passes in the repo but reads its git state fails there. `install.py` points git at `.githooks`. Its
`pre-commit` runs `pipefail-lint` on the staged files that name pipefail, then the two ruff checks on what's staged. When only formatting fails, it formats each staged file that has no unstaged changes,
stages the result and names the file; any other unformatted file refuses the commit, as does every
file of a `git commit PATH`. `agent-pre-commit` adds the tests (about 4.5 minutes for the whole suite, measured inside `heavy --alone`; a promise in `perf-promises.toml`);
`wt-ship` runs it on the tip of each landing. Both run the tools
through `uv run`, so they need uv on `PATH`. `ruff.toml` brings the
extensionless scripts in `bin/` into both ruff checks.

An agent's commit runs `.githooks/agent-commit-check` in `agent-pre-commit`'s
place, which is `agent-pre-commit --commit`: only the tests that take seconds
and that a staged path names, so a `bin/` file runs the two that hold a tool's
`-h` and its README entry together, every file runs `us-spelling`'s test of the
repo, and the suite never runs. `pre-commit` ran ruff,
and the agent runs the tests it wrote or touched before committing. `wt-ship`
runs `agent-pre-commit` on the tip of each landing, where `agent-commit-gate` hands it a `CHECK_BASE`,
and the hook runs only the tests the change since then can affect. A change to
`README.md`, `GLOBAL_CLAUDE.md`, `skills/` or `skill-patches/` runs the two to four
tests that read those files, under three seconds on one core, so the landing doesn't
wait for heavy's queue. A change to `CLAUDE.md`, `CODING_STANDARDS.md` or `docs/`
runs only `us-spelling`'s test of the repo. Any other path, the hook itself included, runs every test, and the hook
first asks the gate for heavy's queue (`CHECK_QUEUE_EXIT`, `agent-commit-gate -h`).
The map is at the top of the hook.

### On GitHub

`.github/workflows/linux.yml` runs the whole suite on GitHub's `ubuntu-latest` for
each push to main and each pull request: a second Linux beside the sandbox, and
the check of a commit pushed without `wt-ship`, as from the host.
`.github/workflows/mutants.yml` runs daily, not on a push.

### macOS

The checks above run on Linux. `.github/workflows/macos.yml` runs the whole suite
on GitHub's `macos-latest` for each push to main and each pull request. Tests that
fail on macOS today are listed in `macos-known-failures.txt`, one pytest node id a
line, under a heading naming the port that will fix them. On macOS `conftest.py`
marks each listed test `xfail(strict=True)`, so the job stays green while they
fail and turns red when one passes: a port deletes the lines of the tests it
fixes. A line that matches no test fails the run on any platform, so a renamed
test can't leave a dead line. A test of something macOS has no equivalent of,
such as PID namespaces, takes `conftest.py`'s `linux_only` mark instead. On macOS
the leftover-process watch (`leftover_processes.py`) watches nothing, since it
reads `/proc`.

heavy runs on macOS without CPU affinity or prctl. A job isn't pinned to its
lane's cores and keeps to its share by `CARGO_BUILD_JOBS` alone, which `heavy
status` and a sharer's line say; agent-commit-gate's run outside the queue keeps
to its one cargo job the same way. A job whose heavy is killed by SIGKILL runs on.
There is no speed probe, so no `--alone` line names the machine's speed.
heavy measures a Mac through Mach, in place of `/proc`: each core's CPU ticks
and the free memory, with `getloadavg` for `heavy waits --until-quiet`. Free
memory is counted cautiously, since the Mac's memory also serves your own work:
free and purgeable pages, and half the file-backed pages that aren't
speculative. Since a job runs on any core, heavy reads the whole machine,
performance and efficiency cores alike. A lane's job starts once the
machine's idle cores come to more than half the lane's (more than three
quarters for `--few-seconds`), so the two lanes behave as on Linux: on 12
cores a long job on 3 starts beside a normal job on the other 9, and waits, as
there, for a normal job that started alone on all 12. The waiting lines and
`heavy status` count idle cores. A Mac too small to split, or a busy one, can
wait minutes: GitHub's 3-core runner, idle, sat at 32-86% busy and kept
`heavy -- true` waiting over 3 minutes.

A sharer on a Mac judges the whole machine, where on Linux it judges the
holder's cores. It starts once its usual cores, plus the larger of the
holder's usual cores and the machine's busy cores over the last
`$HEAVY_QUIET_SECONDS`, fit in three quarters of the machine's cores, or once
the machine has averaged under 30% busy for `$HEAVY_SHARE_SECONDS` (90). An
`--alone` job runs with no other heavy job, since the other lane's job would
run on its cores: it starts once no job runs in either lane, and while it runs
no job starts or shares in either lane, a `--few-seconds` job included. Each
such job waits, and says what for, and `heavy status` marks an `--alone` job,
running or waiting.

macOS counts no OOM kills and `ps` gives no reaped children's CPU time, so a
failed job never hears of the OOM killer, and the compiles of an sccache
server already running count as other work, not the job's.

heavy's queue and wt-ship's landing flag tell a holder that ended from a live one
by its PID and start time, which on macOS come from `ps` (`lib/procinfo.py`): one
`ps -p` a look, about one a second for a heavy waiter at its one-second poll. `ps`
tells a start to the second, so a holder that ended and whose PID a new process took
within that second reads as alive until the new one ends. A holder whose process
can't be read counts as alive. heavy's record takes the boot time from `sysctl
kern.boottime`.

There is no macOS here. To see a change fail or pass there, push it as a topic
branch (`git push origin HEAD:refs/heads/<topic>`), open a draft pull request,
wait for the run with `gh-ci-wait <PR>`, and read the failures it prints, or every
result in the run's junit artifact (`gh run download RUN -n junit-macos`).

#### Using the toolbox on a Mac

Set these up before `python3 install.py`, which warns about the first two but
installs anyway:

- Python 3.11 or later as `python3`, first on the `PATH` Claude Code starts
  with, since its hooks inherit that `PATH`. macOS's own `/usr/bin/python3` is
  3.9, too old for most tools: `brew install python`.
- `~/.local/bin` on `PATH`, where the tools are linked:
  `export PATH="$HOME/.local/bin:$PATH"` in `~/.zprofile`.
- `brew install uv ripgrep gh tmux`. The git hooks and every tool whose first
  line runs `uv run --script` need uv; path-refs and build-state (which /build
  runs) need ripgrep, the GitHub tools gh, drive-agent tmux.
- `gh auth login`: in the sandbox a proxy signs gh's and git's requests to
  GitHub, and a Mac has none.
- For web-shot, Playwright's Chromium:
  `uv run --with playwright==1.64.1 playwright install chromium`, the command
  web-shot prints when it finds none.

Claude Code started from the Dock or Spotlight gets launchd's `PATH`,
`/usr/bin:/bin`, so its hooks find macOS's 3.9 `python3` and no `~/.local/bin`
unless `PATH` is set where Claude Code starts (start it from a shell that has
it). install.py checks only its own shell's `PATH`.

`GLOBAL_CLAUDE.md`, which install.py links as `~/.claude/CLAUDE.md`, names the
sandbox's paths and tools (`/home/carver/code/claudedev`, `bgrun`, `heavy`'s
queue rules): read it before your agents follow it on a Mac.

What works only on Linux, and says so when run elsewhere:

- own-pids, since PID namespaces are Linux's. mutate-check then runs only with
  `--unisolated`, where a mutant that signals every process it sees reaches all
  of yours.
- gui-shot, whose headless displays are Xvfb and weston.
- drive-agent's isolation: set `DRIVE_AGENT_ISOLATION=none`, which runs the agent
  as you. Its `--harness claude` doesn't run on a Mac at all: macOS keeps
  Claude Code's login in the Keychain, which drive-agent doesn't read.
- the egui template's `install-desktop.sh`, a freedesktop launcher.

machine-speed doesn't work on a Mac, since its probe runs pinned to one core and
macOS can't pin a process; nor does the `todone` skill, tied to the sandbox.
heavy does, with the differences [its entry](#heavy) gives.

Known gaps:

- The weekly skills-news cron job runs through `bash -lc`, which reads
  `~/.bash_profile` and not zsh's files: export the mail credentials it reads
  from the environment there.
- macOS's `patch` can't reverse a patch that deletes a file. A patch in
  `skill-patches/` that deletes one would, once applied, read as not applied to
  `install.py` (and `--update`) and `skill-patch apply`, which then exit 1, and
  skills-news would report its skill as not holding the patch. No patch there
  deletes a file today.

## Guidelines

`GLOBAL_CLAUDE.md` is named that way, rather than `CLAUDE.md`, so an agent working in
this repo does not read it as the repo's own instructions. A real file already at
either destination moves aside to `.bak`; a link there is replaced.
