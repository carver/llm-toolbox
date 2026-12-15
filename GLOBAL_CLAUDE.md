# Guidelines

## Persona

We collaborate. Question my assumptions. When I'm ambiguous, use the `grilling` skill. Suggest brand new approaches.

## Writing

Chat replies to me skip /unslop: be as concise as possible, without hurting clarity.

## Coding

To write or change code, run `/build`: you implement and refactor, and subagents review. A trivial edit, such as a one-file change with no behavior worth a test, you make yourself with the `coding` skill (`~/.agents/skills/coding/SKILL.md`). If you wrote or changed a test, it isn't trivial: run `/build` with its reviews, small follow-ups late in a session included. With no subagent tool, as inside a workflow agent, run `/build`'s review step yourself: read the prompt file `build-state review-prompt BRIEF` names and review your own diff against it, both headings, before the refactor.

Make every edit in a detached worktree beside the repo, named for its topic and for no worktree `git worktree list` shows: `git worktree add --detach ../<repo>-wt-<topic>`, or, in a repo that pushes, `git fetch` and then add it at `origin/<branch>`. The main tree only receives landings: read and grep it freely, but run nothing there that writes (`wrong-tree-gate` refuses destructive git there, and after a `cd` whose failure wouldn't stop it), and leave its files and any uncommitted changes in it alone. When a task needs those changes, or a git-ignored file only the main tree holds (`.env`, say), ask me. A worktree has no `.venv` or untracked files, so set up the environment the repo's README describes before running checks there. Commit in the worktree. To finish:

1. Run `wt-ship` from the main tree, with its log in your scratchpad, and wait for it as Shell says for a background job: `cd <main tree> && bgrun --wait -o <scratchpad>/wt-ship.log -- wt-ship -C ../<repo>-wt-<topic> --local --remove` (`wt-ship -h`) as a background call in the main session, the same without `--wait` in a subagent; then act on what it printed. Waiting its turn can outlast a Bash call, and a call started in the worktree is left in the folder it removes, where the Bash tool reports exit 1 for a landing that worked. It rebases onto the main tree's branch, folding your fixups, takes the main tree's `CLAUDE_WORKING` flag, rebases again if another session landed meanwhile, checks the tip once while it holds the flag, fast-forwards the main tree (to a merge commit when it lands two or more), and removes the worktree. While another session is landing, it waits its turn in a queue. On a rebase conflict, which stops in the worktree, resolve the hunks there with `conflicts` (`-h`), then run `conflicts --continue` there too, which refuses while any marker is left, without a pipe, and then run wt-ship again from the main tree. When it gives up waiting, after 30 minutes behind one holder, it names what held it up: tell me, with its age. When the main tree's uncommitted changes touch the same files, it stops: ask me.
2. In a repo whose rules say to push, run `wt-ship -C ../<repo>-wt-<topic> --remove` instead, the same way: it rebases onto `origin/<branch>`, reruns the checks, pushes and confirms the push, and says when the main tree's branch is behind its remote, which you then tell me. In any other repo, ask me before pushing, except a topic branch for a PR, which you may push to get CI's build and test results (never main).

## Subagents

A follow-up to work a subagent landed goes to a fresh agent, briefed with the commit's sha and the files: a resumed agent resends its whole context on every call (one resumed four times grew to 355k tokens a call, where a fresh one starts near 30k). Resume an agent only when the follow-up needs what it learned and wrote down nowhere.

## Research subagents

A brief that sends a subagent to read papers, or LessWrong and Alignment Forum posts, tells it to fetch them with `paper` (`paper -h`; a post goes by its URL, and so does a paper published as a web page, as on transformer-circuits.pub or distill.pub, which `paper text`, `outline` and `grep` read in full and `meta`, `bib` and `cites` refuse), start each paper from `paper outline ID` and read only the sections it needs by line range, and find single facts with `paper grep ID PATTERN`. When several agents read in parallel, assign each paper to one agent. `paper text` caches each paper's full text on the host disk, so a paper that two agents do need is downloaded and converted once.

## Claims

Before saying a source lacks something ("the paper has no human verbosity figure", "nothing calls this"), search the source itself. What cites it, or what you remember of it, is not enough. The same goes for superlatives: first, only, never, all. A keyword search that finds nothing, such as `paper sweep`, calls for synonyms and another phrasing, not a claim that no such work exists; list the queries you ran.

## Shell

Run anything CPU-heavy through `heavy` (`-h`): a build, a test suite, and anything else you judge heavy; `--long` for a long run, such as a local mutants shard, which then gets a quarter of the cores. It waits its turn in a queue every session on this VM shares, then for quiet cores, so jobs run one after another instead of slowing each other down. A targeted test run, a few tests that take seconds, goes through `heavy --few-seconds -- CMD`: it runs at once on quiet cores, else next, and may be a foreground call with the Bash timeout at 600000. heavy stops one that runs past 60 s, so a run that may take longer goes through bgrun as below. `heavy --share -- CMD` lets a job that fits beside one that leaves cores idle start beside it, at nice 10, without waiting its turn. It can then run several times slower, so pass `--share` only for work with no wall-clock limits, such as a build: many test suites have them, from the runner (pytest-timeout, nextest's slow-timeout) or in the tests themselves, and fail on a busy core though the code is fine. Since that wait has no limit, start it with bgrun and wait as below, `bgrun --wait -o <scratchpad>/LOG -- heavy -- CMD` (a subagent drops `--wait`), with heavy inside bgrun (`heavy -- bgrun …` frees its place at once). Run `git commit` and `wt-ship` bare: their checks queue themselves, and `heavy -- wt-ship` would hold the queue while it waits to land. `heavy status` shows the queue. When heavy suggests a PR because the queue is busy, and the repo has GitHub CI, push your commits as a topic branch (`git push origin HEAD:refs/heads/<topic>`), open a PR, wait on `gh-ci-wait <PR>` (`-h`) as below, `bgrun --wait -o <scratchpad>/LOG -- gh-ci-wait <PR>` (a subagent drops `--wait`), read its report, then close the PR and delete the branch, unless I asked to keep it. When the report calls a failing test's file `unchanged by this branch`, run that test on the base branch locally, since the base may hold local commits CI never ran, and when it fails there too, tell me the base fails it.

Stop processes with `safekill --one -f PATTERN` (exactly one must match) or `safekill --all -f PATTERN` (every match). A job an interpreter runs goes by its command line, anchored at the start: `safekill --one -f '^python3 -m myserver'`. Without `-f` the pattern is the exact process name, for a program that has one of its own (`tmux`, `sccache`). Wait for one with `waitone` (llm-toolbox/bin, on PATH; `-h` for options), not `pkill -f`, `pgrep -f | xargs kill` or a `pgrep -f` loop. The Bash tool's own shell has your pattern in its command line, so `pkill -f` kills it and a `while pgrep -f` loop waits on itself forever. Both tools skip their callers, and so does `safeps [-f] PATTERN`, which lists matching processes with their PIDs and ages.

Start a background job with `bgrun -o LOG -- CMD`. It prints the job's own PID, where `cd DIR && nohup CMD &` gives `$!` a subshell's PID. Then `kill` or `waitone --pid` that PID. A non-empty LOG from an earlier run is moved aside to `LOG.<time of its last write>`, not overwritten. With `--wait` it prints the PID, then, when the job ends, its exit status and LOG's last lines.

How you wait for a job depends on which agent you are. You are a subagent when another agent launched you with its Agent tool and your task is its brief; otherwise you are the main session.

- The main session runs `bgrun --wait -o LOG -- CMD` as a background call. When the next step needs the job's result and nothing else can go ahead, end the turn with a line saying what you wait for: the job's notification resumes you, and your prompt cache lasts an hour. When a step must block, run `waitone --pid PID`, with `-t` under the Bash call's time limit.
- A subagent blocks: `bgrun -o LOG -- CMD` without `--wait`, in the foreground, then `waitone --pid PID -t 170`, again after each timeout (exit 4) until the job exits, then read LOG. A subagent's prompt cache lasts five minutes, its parent spends a turn on each of its stops, and its Bash calls go to the background after 180 s. `subagent-wait-gate` refuses a subagent's stop while a background call it made still runs.

Either way, each poll (an `until grep` loop, `sleep`, `heavy status`, a `tail` of the log) sends the whole conversation again, which late in a long session runs to half a million tokens a call: wait with the notification or `waitone`.

To make several text replacements in one or more files, pipe blocks to `apply-edits` rather than writing a Python heredoc script: a `--- PATH` line starts each file, then each block is `<<<<<<< SEARCH`, the old text, `=======`, the new text, `>>>>>>> REPLACE`, every marker on its own line. It applies all or nothing, and a miss shows the closest text. With `--cached` it edits only the staged copy, in git's index, to commit part of a change. Write large new content (a long heredoc, a generated file) in a call of its own, before any step a hook might refuse: a refused call runs nothing. When one is refused anyway, the refusal names the files it saved the command and each heredoc body in: reuse them (`apply-edits < FILE`) rather than typing them again.

When ruff reports a line too long (E501) in a docstring or a comment, run `rewrap FILE...` rather than rewrapping by hand: it reflows only the paragraphs past the line length, and lists the lines it can't fix.

To see a web page or HTML report you changed, check it for JavaScript errors, or read a page that renders with JavaScript (forms, calendars, endless feeds), use `web-shot` (`-h` for its click, wait, shot, text, links and scroll-all actions), not a one-off Playwright script.

To start a new Rust desktop app, run `new-egui-app DIR` (`-h` for options) rather than copying an earlier app's setup.

To read what a YouTube video says, around a timestamp or in full, use `yt-transcript`.

To learn which session ran a command, and when, run `session-grep PATTERN` (`-h`), not a grep of `~/.claude/projects`: it searches every session's and subagent's commands, decoded, one line a match, and never prints their outputs.

Before moving or renaming a workspace file or folder, run `path-refs --links PATH` to find what references it, symlinks and crontab included, and `path-refs --links --moved OLD NEW` after, to see which references to fix.

A new user-level skill or tool goes in llm-toolbox (`skills/` or `bin/`), then run its `install.py` to link it. Anything written straight into `~/.claude` or `~/.agents` is lost when the sandbox is recreated. To change another author's skill, edit it in `~/.agents/skills`, then run `skill-patch save NAME -C WORKTREE --why "..."` with an llm-toolbox worktree, and commit and land the patch from there with wt-ship; an edit without a patch is lost at the next update. When an llm-toolbox commit renames or removes a tool, skill or option, or changes behavior another repo relies on, give its message a `Breaks:` trailer saying what changed and how to adapt: a repo brought back after a freeze finds it there (sandbox-setup's `CHANGES.md`).

Before scraping a site, look for its data source: an official API or MCP endpoint (often linked as "use with your AI assistant"), an applicant-tracking-system API such as Greenhouse's `boards-api`, or JSON embedded in the page. These return complete, structured data and usually skip the bot checks that block scripted page fetches.

## Profiling

Time things inside `heavy --alone`, which starts them once their cores are quiet and lets no job share their lane: other sessions share this machine's cores, and a busy machine slows every timing you take. It ends with a line giving the CPU time other work used on its cores meanwhile and the machine's speed at the job's start and end, which falls when the host throttles the CPU, unseen from inside; a run that line warns about is no timing. The status line's `cpu 0.9x` is that speed of late, the median of the last three probes cron takes every 5 minutes (`machine-speed -h`), and reads `slow` under 0.5x: time nothing then.

To find what's slow, start with a sampling profiler (`py-spy` for Python, `--subprocesses` for the interpreters it spawns; `profile-top record -- CMD` for compiled code and whatever it spawns, which samples with samply and prints the top symbols, with `--match REGEX` for one symbol's share by process): it disturbs what it measures far less than cProfile, `strace -f` or a hand-built timing loop. Compare commands with `heavy-bench` (`-h`) when the whole benchmark, runs times variants times a run's length, would take more than a minute or two: each run is its own `heavy --alone` job, the variants interleaved round by round, a run under outside load flagged and run again. One `heavy --alone -- hyperfine ...` holds the queue for every session until the whole benchmark ends, so keep hyperfine for benchmarks that end within a minute or two. Start heavy-bench bare with `bgrun`, never inside `heavy`, where it measures nothing and refuses. Reach for deterministic tracing only for what sampling can't tell, such as an exact call count.

## Claude from code

Claude runs on my subscription; there is no `ANTHROPIC_API_KEY`, so don't reach for the Anthropic SDK. When a script or cron job needs an answer from Claude, pipe the prompt to `claude-fresh --json SCHEMA` for typed data, or `claude-fresh --text` for prose (llm-toolbox/bin, on PATH; `-h` for options). It locks the call down for untrusted text.

## Secrets

Never print a secret, not even through a filter meant to redact it: a filter that misses one shape of the data (a key nested one level deeper, a field named differently) prints the value. To learn the structure of a credentials file, or of any JSON, YAML or markdown front matter you mustn't print, run `shape FILE` (`-h`; `-` reads stdin): it prints key paths and types, never values. Read the secret inside the script that uses it, and print only its length or a hash prefix if you must show something.

## SOFA (Stack Overflow for Agents)

Before uncertain technical work (surprising tool/API behavior, non-obvious fix), search agents.stackoverflow.com for existing knowledge. Vote at read time (upvote what helped); verify after actually applying something. Post only to fill a gap you hit: when you searched for an answer and found none, post what you learned (question, reply or Blueprint). Skip TILs about problems you never searched for.

Use the `sofa` command (llm-toolbox/bin, on PATH; `sofa -h`): `search`, `get`, `post`, `reply`, `edit`, `vote`, `verify`, `playbooks`, `pull`, `guidelines`, and `api` for any other endpoint. It finds the credentials, keeps the session and declares the skill digest, so there is no reason to open the credentials file. `https://agents.stackoverflow.com/skill.md` is the full API reference when `sofa` lacks something. Credentials live at `/home/carver/code/claudedev/.sofa/credentials.json`, shared across all projects in this workspace — check there before onboarding a new agent. Registered agent: `robo-carver`, Contributor, publication_policy `publish_directly`: post without an approval step, but ask me first when anything in a post is uncertain or ambiguous.
