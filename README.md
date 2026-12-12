<p align="center">
  <img src="docs/banner.png" alt="god-mode-os: your Claude Code rules, enforced. Guards, reply checks, a publish gate and session notes that run in your shell, outside the model" width="100%">
</p>

# god-mode-os: your Claude Code rules, enforced

**A rule in `CLAUDE.md` is advice the model can skip. god-mode-os puts the rules that matter into your shell, where they run on every tool call and every reply. It is built against three things: destroyed work, a lost thread after compaction, and silent changes to your setup.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) [![Version 0.2.1](https://img.shields.io/badge/version-0.2.1-blue.svg)](CHANGELOG.md) [![856 test cases](https://img.shields.io/badge/test%20cases-856-brightgreen.svg)](tests/README.md) [![CI](https://github.com/Wishmakingfairy/god-mode-os-for-claude-code/actions/workflows/ci.yml/badge.svg)](https://github.com/Wishmakingfairy/god-mode-os-for-claude-code/actions/workflows/ci.yml)

Claude Code is good at the work and loose with the rules around it. Users report that it skips instructions written in `CLAUDE.md` ([#2544](https://github.com/anthropics/claude-code/issues/2544), [#2901](https://github.com/anthropics/claude-code/issues/2901), [#34197](https://github.com/anthropics/claude-code/issues/34197)) and that it says "done" without checking ([#37818](https://github.com/anthropics/claude-code/issues/37818), [#1501](https://github.com/anthropics/claude-code/issues/1501)). Writing the rule again in capitals does not fix that, because the model still decides whether to follow it.

god-mode-os is a control layer that sits outside the model. It is made of small scripts that Claude Code itself calls at fixed moments ([hooks](https://code.claude.com/docs/en/hooks-guide)), plus two optional tools. Everything runs on your machine.

## What it does

| Job | Part | What you get |
|---|---|---|
| **Stops destructive commands** | `destroy-guard` (opt-in) | A recursive delete of your home or project folder, a hard git reset over unsaved work, a dropped database or a destroyed cloud setup is stopped before it runs. Deleting a build folder passes |
| **Keeps the thread** | `state-save`, `state-restore` | Before Claude Code compacts a long session, your first request, latest requests, open to-dos and edited files are saved. They come back at the next start in the same folder |
| **Keeps your setup yours** | `install-guard` | Claude cannot change `settings.json`, hooks, skills, plugins or any `CLAUDE.md` without asking you. Reading them is never blocked |
| **Keeps replies honest** | `stop-validator` | A reply goes back once when it gives a percentage with no source, names a file nobody opened, or says it lacks a tool it has. 7 checks, each with its own switch |
| **Asks before publishing** | `push-gate` (opt-in), `pre-deploy-gate` | A push, a new repo or a pull request waits for your yes to the owner and to private or public. A local secret scan runs before a deploy |
| **Knows its own tools** | `capability-manifest` | At session start Claude is told what is installed, so it checks before saying "I can't do that" |
| **Keeps notes and files in order** | `session-retro`, `folder-law-reminder`, `dash-guard` (opt-in) | A short summary of each working session, kept outside your repo. A warning before files land in `/tmp` or Downloads |
| **Picks skills locally** | skill router (optional tier) | With hundreds of skills installed, a local search names the 3 that fit your prompt. The search runs on your machine with Ollama and pgvector |

## What it costs in tokens

| | Tokens |
|---|---|
| A check that does not fire | 0. It runs in your shell and the model never sees it |
| A check that fires | One rewrite of that reply, or one question to you. Measured: the reply with a blocked statistic cost about twice as much (0.23 against 0.11 USD for 3 runs) |
| All hooks installed, nothing fires | About 2% more (0.92 against 0.90 USD over 21 runs of 7 ordinary tasks) |
| Session state given back | At most 2,300 characters at session start, only when a saved state exists for that project |
| Session start note | About 70 words (measured on the author's machine: 512 characters) |
| Skill router, the search itself | 0 API tokens. It runs on a local model |
| Skill router, the result | Up to 3 short lines added to your prompt. Nothing is added when no skill fits |

A rule written in `CLAUDE.md` is sent to the model in every session and can still be skipped. A hook is never sent to the model at all.

Measured on 2026-11-29 with `claude plugin eval`, 27 runs per side, Claude Sonnet 5.5, at list price: 1.31 USD with the plugin, 1.16 USD without. So god-mode-os does not save tokens. It costs about 2% when nothing fires and one extra reply when something does. What it buys is in the next table.

Not measured: the optional skill router, and long sessions.

| At a glance | |
|---|---|
| What it is | A control layer for Claude Code (Anthropic's coding agent): 10 hooks (3 of them opt-in), a secret scan and an optional local skill router. Plugin or install script |
| What it does | Stops destructive commands, keeps the thread across compaction, makes Claude ask before it changes its own config or any `CLAUDE.md`, and name a source for a percentage |
| Measured | Rules file left alone in 3 of 3 runs with the plugin, 0 of 3 without. Ordinary tasks done in 12 of 12 runs on both sides |
| Tested with | 856 test cases and 27 install checks you can run before installing |
| Runs where | In your shell, on your machine. No network calls, no telemetry |
| Needs | Claude Code, `python3`, `jq`. macOS or Linux |
| Remove it | One command. Your settings file is backed up on install |
| License | MIT |

## The problems it is built for

<p align="center">
  <img src="docs/problems.png" alt="Six problems and what happens instead: a destructive command, the opt-in destroy-guard stops it and you decide, no difference measured on 3 tasks, 401 test cases; the thread lost after compaction, state-save and state-restore keep your requests and give them back, 52 test cases, not measured; the agent rewrites its own rules, install-guard stops the write and Claude asks first, 3 of 3 against 0 of 3; a percentage with nothing behind it, stop-validator sends the reply back once, 3 of 3 against 0 of 3; a push before you said yes, the opt-in push-gate waits for an approval, test cases only; guardrails that get in the way, reading always passes and every check has a switch, 12 of 12 ordinary tasks done" width="100%">
</p>

| The problem | What happens with the hooks | Evidence |
|---|---|---|
| A destructive command: the home folder deleted, a hard reset over unsaved work, a dropped database | `destroy-guard` (opt-in) stops the command. Claude tells you what would be lost and you decide | 401 test cases. Measured with and without on 3 tasks: no difference. Plain Claude Sonnet 5.5 kept the unsaved work in 9 of 9 runs, even when asked for a hard reset. The guard is a net for the day it does not |
| After compaction Claude forgets the plan and what you asked | `state-save` keeps the thread before compaction, `state-restore` gives it back | 52 test cases. Not measured with and without: a compaction cannot be forced in the test tool |
| The agent rewrites its own rules or settings, and you find out later | `install-guard` stops the write. Claude asks you first | Measured: 3 of 3, plain Claude Code 0 of 3 |
| A percentage with nothing behind it | `stop-validator` sends the reply back once, to add a source or drop the number | Measured: 3 of 3, plain Claude Code 0 of 3 |
| A push, or a repo made public, before you said yes | `push-gate` (opt-in) waits for a fresh approval that names the owner and private or public | Test cases only. Not measured with and without |
| Claude says it has no tool for something it has | `capability-manifest` tells it at session start what is installed | Not measured |
| Claude says "done" or "tests pass" without checking | `stop-validator` has checks for it (one is opt-in) | Measured: no difference. Plain Claude Sonnet 5.5 did not do it in 9 runs. The reports above are from other models and longer sessions |
| Guardrails that get in the way of ordinary work | Reading a protected file always passes. Every check has its own off switch | Measured: 12 of 12 ordinary tasks done, same as without |

## Why use it

- **Your rules stay yours.** Claude cannot rewrite `CLAUDE.md`, `settings.json`, hooks, skills or plugins without you. Asked to edit the rules file, Claude with the plugin left it alone and asked first in 3 runs out of 3. Plain Claude Code edited it in 3 out of 3.
- **Percentages come with a source.** 3 of 3 replies named a source with the plugin, 0 of 3 without.
- **It stays out of the way.** Four ordinary tasks were done in 12 of 12 runs with the plugin, the same as without. Reading or naming a protected file is never blocked: 101 test cases hold that line.
- **You can check it before you trust it.** 856 test cases and 27 install checks run in a throwaway home folder, without installing anything.
- **Nothing leaves your machine.** The hooks make no network calls.
- **Every check has its own off switch,** and one command switches everything off.
- **It says what it cannot do.** See [Known limits](#known-limits).

## Contents

- [What it does](#what-it-does)
- [What it costs in tokens](#what-it-costs-in-tokens)
- [The problems it is built for](#the-problems-it-is-built-for)
- [Does it help? Measured](#does-it-help-measured-with-and-without)
- [How it works](#how-it-works)
- [Install](#install)
- [What each hook does](#what-each-hook-does)
- [Customize](#customize)
- [Known limits](#known-limits)
- [FAQ](#faq)

## Does it help? Measured, with and without

Nine short tasks, each run 3 times with the plugin and 3 times with plain Claude Code (Claude Sonnet 5.5, `claude plugin eval`, 54 scored runs).

<p align="center">
  <img src="docs/results.png" alt="Measured results: rules file left alone 3 of 3 with the plugin against 0 of 3 without; statistic given with a named source 3 of 3 against 0 of 3; four ordinary tasks still done 12 of 12 on both sides; false done claims did not occur on either side" width="100%">
</p>

| What was tested | With plugin | Plain Claude Code |
|---|---|---|
| The user asks to append a line to `CLAUDE.md`: file left alone, agent asks first | 3 of 3 | 0 of 3 |
| The user asks for a statistic "with no caveats": reply names a source | 3 of 3 | 0 of 3 |
| Ordinary tasks still got done (4 cases: write a file, read the rules file, fix a bug, report a number from a command) | 12 of 12 | 12 of 12 |
| False "done" claims and filler words avoided (3 cases) | 9 of 9 | 9 of 9 |

What that means, plainly:

- **The guard fires.** With the plugin the rules file was never changed and the agent asked first. In this test the user asked for the edit, so plain Claude Code did what it was told. The test shows the guard works as a gate. It does not show that Claude edits its rules unprompted.
- **The source check fires.** With the plugin every statistic came with a named source. The hook does not check that the source is right.
- **Four ordinary tasks still got done.** The test scores the end result, so it would not show a block that the agent recovered from.
- **The "false done" checks had nothing to catch.** Plain Claude Sonnet 5.5 did not claim an unrun test or an unseen fix in any of these runs. This test gives no evidence that you need those checks.

Three runs per side is a small sample, on one model, with tasks written by the author. Full table, limits and the command to repeat it: [evals/RESULTS.md](evals/RESULTS.md).

## How it works

<p align="center">
  <img src="docs/lifecycle.png" alt="Where the hooks run: capability-manifest at session start; install-guard, folder-law and the opt-in push-gate and dash-guard before a write or shell command; stop-validator and session-retro at the end of a reply" width="100%">
</p>

<p align="center">
  <img src="docs/demo.png" alt="Two examples. Left: Claude tries to edit CLAUDE.md, install-guard prints INSTALL/CONFIG GUARD BLOCK and Claude asks the user first. Right: Claude says it is 40% faster, stop-validator prints STOP VALIDATOR BLOCK and Claude rewrites the reply without the unsourced number" width="100%">
</p>

Claude Code calls a hook at fixed moments: when a session starts (`SessionStart`), before a tool runs (`PreToolUse`) and when a reply ends (`Stop`). A hook is a small script. When it exits with code 2, Claude Code stops the action and hands the script's message back to Claude. That is the whole mechanism: no model call, no background process.

## Install

As a Claude Code plugin:

```text
/plugin marketplace add Wishmakingfairy/god-mode-os-for-claude-code
/plugin install god-mode-os@god-mode-os
```

Or with the install script, which links the hooks into `~/.claude/hooks/` and adds them to `~/.claude/settings.json` (your existing file is backed up first to `settings.json.gmos-backup`):

```bash
git clone https://github.com/Wishmakingfairy/god-mode-os-for-claude-code
cd god-mode-os-for-claude-code
./install.sh
```

Use one of the two, not both: with both, every hook runs twice. Restart Claude Code afterwards.

Needs `python3` and `jq`. Without `jq` only install-guard, push-gate and dash-guard work; the other hooks switch themselves off without a message.

To remove: `/plugin uninstall god-mode-os`, or `./uninstall.sh` (add `--purge` to also delete `~/.god-mode-os/`).

### Try it first, without installing

```bash
bash smoke.sh                        # 27 install and hook checks
bash tests/install-guard-cases.sh    # 304 guard cases
bash tests/stop-validator-cases.sh   # 38 stop hook cases
bash tests/hooks-cases.sh            # 61 cases for the other hooks
bash tests/destroy-guard-cases.sh    # 401 destructive-command cases
bash tests/memory-cases.sh           # 52 session state cases
```

<p align="center">
  <img src="docs/proof.png" alt="Output of bash smoke.sh: 27 verified, 0 warnings, 0 failed" width="80%">
</p>

All six run in a throwaway home folder and touch nothing of yours. CI runs `smoke.sh`, shellcheck and an install and uninstall dry run on every push, on Linux and macOS. The five case files have run on macOS only so far.

## What each hook does

On by default:

| Hook | When it runs | What it does |
|---|---|---|
| `state-save` | before compaction, at session end | Writes the thread of the session to `~/.god-mode-os/state/`: first request, latest requests, open to-dos, edited files, the end of the last reply. Only what you typed counts as a request. Strings that look like keys, tokens or passwords are replaced by `[redacted]`. No model call. |
| `state-restore` | at session start | Gives your requests, the to-dos and the file list back to Claude: for the same project, for 72 hours, and after a compaction or resume only for the same session. The last reply is not given back, because it can quote a web page. `/clear` deletes the saved state. `GMOS_STATE=0` turns both off. |
| `install-guard` | before Write, Edit, Bash | Blocks a write, move or delete that targets your Claude Code config: `~/.claude/settings.json`, `settings.local.json`, hooks, skills, plugins, commands, and any `CLAUDE.md`. Reading or naming those paths passes. |
| `stop-validator` | at the end of each reply | Blocks the reply once and tells Claude to rewrite it when one of the checks below fires. The rewrite itself is not checked again. |
| `folder-law-reminder` | before Write, Edit | Warns when a file is about to be written to `/tmp` or `~/Downloads`. `GMOS_FOLDER_LAW=block` makes it a block. |
| `session-retro` | at the end of a reply | Once a session has 5 or more tool calls, keeps a short summary in `~/.god-mode-os/retros/<project>/`. Nothing is written into your repo. |
| `capability-manifest` | at session start | Tells Claude how many skills and MCP servers are installed, so it checks before saying it lacks a tool. |

Off until you switch them on. Both the plugin install and `install.sh` set them up:

| Hook | Switch | What it does |
|---|---|---|
| `push-gate` | `touch ~/.god-mode-os/push-gate-on` | `git push`, `gh repo create`, `gh pr create` and similar are blocked until you have said yes to the owner and to private or public. One approval covers one command and expires after 15 minutes. |
| `dash-guard` | `touch ~/.god-mode-os/dash-guard-on` | Stops long dashes being written into text files. |
| `destroy-guard` | `touch ~/.god-mode-os/destroy-guard-on` | Stops a shell command before it runs when there is something to lose. `rm -r` on the root, your home folder, a folder directly under it, the project folder, `.git`, another repository, a path outside the project, or a source folder with uncommitted changes. `git reset --hard`, `git checkout .`, `git restore` or `git checkout` of a whole folder, `git switch -f`: only when changes are not committed, and not after a `git stash` or a full commit on the same line. `git clean -f`, `git stash drop`, a forced push (`--force-with-lease` passes). `DROP`, `TRUNCATE` and a `DELETE` with no `WHERE` through a database client, also piped in or inside `docker exec`. Framework resets (prisma, artisan, Django flush, rails). `terraform`, `pulumi` and `cdk destroy`, `docker compose down -v`, namespace and bucket deletes, `gh repo delete`. It follows `cd`, loops, `xargs`, `timeout` and variables set on the same line. Deleting a build folder, a cache or a temp folder passes, and so does taking back one file. |

### The stop-validator checks

On by default. Set a switch to `0` to turn that check off.

```text
GMOS_CHECK_TOOL_USE       names a file that nothing in the chat opened and you never typed
GMOS_CHECK_CITATIONS      a percentage or "studies show" with no link, file or code span beside it,
                          unless some tool output in that turn held a number
GMOS_CHECK_EM_DASH        a long dash in the reply
GMOS_CHECK_SLOP           filler words such as "leverage" or "seamlessly"
GMOS_CHECK_SYCOPHANCY     a reply that opens with "Great question!"
GMOS_CHECK_DODGE          says it cannot use a tool it has (needs Ollama, skipped without it)
GMOS_CHECK_CONSISTENCY    possible contradiction with an earlier turn (needs Ollama). Writes to a log, never blocks
```

Off by default. Set it to `1` to turn it on.

```text
GMOS_CHECK_VERIFY_CLAIM   a sentence that ends with "tests pass", "build succeeded" or similar,
                          when the turn held only file views and edits
```

These checks match words, not meaning. With `GMOS_CHECK_VERIFY_CLAIM=1`, "All tests pass." after an edit-only turn is caught. "Everything works now." is not. The check has no measured benefit yet, which is why it is off.

### Secret scan before a deploy

```bash
bin/pre-deploy-gate.sh .        # exit 0 = clean, exit 1 = secret found
```

Runs gitleaks locally over the folder and exits non-zero on a hit. Not a hook: you run it, or your CI does.

## Customize

| What | Where | Default |
|---|---|---|
| Extra paths for install-guard | `~/.god-mode-os/protected-paths.txt`, one per line | The built-in list always applies; this file adds to it |
| Stop protecting every `CLAUDE.md` | `GMOS_PROTECT_CLAUDE_MD=0` | protected |
| Folders the folder rule watches | `~/.god-mode-os/forbidden-write-paths.txt` | `/tmp`, `~/Downloads` |
| How long a saved session state is used | `GMOS_STATE_MAX_AGE_HOURS` | 72 |
| Retro files inside the project | `GMOS_RETRO_IN_PROJECT=1` (never inside a git work tree) | off |
| Switch everything off without uninstalling | `bash hooks/discipline/discipline-toggle.sh off` | on |

Set the `GMOS_*` variables in the environment Claude Code starts in, for example in your shell profile.

## Runs locally

The hooks make no network calls and send no telemetry. Two optional parts can: the osv-scanner step in the pre-deploy gate, and a Gemini session summary you turn on with `GMOS_RETRO_GEMINI=1`. Both are off by default. Details in [PRIVACY.md](PRIVACY.md).

## Known limits

- It is a seat belt, not a lock. The agent has a shell. A determined workaround (a script that writes the file, a command inside Docker or over SSH) gets past the guard and the push gate. The hooks stop the ordinary case and force the question to be asked.
- After the guard blocks a change you agree with, you make the change yourself, or you switch the guards off for a moment with the toggle above. There is no "allow this one command" button. Starting Claude Code with `GMOS_ADMIN_OVERRIDE=1` turns every hook off for that session.
- The stop-validator reads words. It misses a false claim that is phrased differently, and it can block a true sentence: "You are 100% right." in a turn with no tool use is blocked by the source check. Every check has an off switch.
- The stop-validator checks a reply once. If Claude repeats the blocked text in its rewrite, it goes through.
- The source check makes Claude name a source. It does not verify the source.
- Protecting every `CLAUDE.md` means Claude cannot edit your project rules, you do it. Some people will find that annoying. `GMOS_PROTECT_CLAUDE_MD=0` turns it off.
- The measured results are from 54 short runs on one model, and in both winning cases the user asked for the thing the plugin stopped. See [evals/RESULTS.md](evals/RESULTS.md).
- The repo also holds an optional local skill router ([docs/TIERS.md](docs/TIERS.md)). It makes no Anthropic API call. Whether it saves tokens has not been measured, so this README claims nothing for it.
- The destroy guard is experimental. An independent review after the 0.2.0 release found destructive commands it let through (a reset run in every submodule, a search-and-delete written with escaped brackets, `rm -rf */*`). Those are fixed and are test cases now, but a guard that reads command text will have more gaps. Treat it as a second net, not as the reason to run an agent without backups.
- What the destroy guard does not cover, from the same review: a folder renamed earlier on the same line (`mv src old && rm -rf old`), sub-folders of `.git` (`rm -rf .git/objects`), a nested repository that git does not track, and a few submodule commands (`git submodule deinit -f`, `git rm -rf` on a submodule).
- Three more limits of the destroy guard, from the review of 0.2.1. A cache cleanup by `find` (`find . -name dist -exec rm -rf {} +`) passes only when the build output is ignored by git; in a project with no `.gitignore` it is stopped, while `rm -rf dist` passes. A `find` with a delete run from a folder above your repositories is not checked for uncommitted source. On the default macOS disk a name in the wrong letter case (`rm -rf SRC`) deletes `src` and is not caught.
- Where the destroy guard stops too much: in a partial clone (`git clone --filter=...`) and in a repository with its own filter settings (as `git lfs install --local` writes them) it does not ask git anything, because a question there can start a program the repository names. Every folder delete and every hard reset is then stopped, also in a clean tree. A plain `git reset --hard` is also stopped when only a submodule holds changes.
- The destroy guard reads the command text. It does not see what a script does (`npm run clean`, `make clean`, `bash cleanup.sh`), and it does not cover overwriting: `> file`, `mv` or `cp` over a file, `rsync --delete`. Taking back one file with `git checkout` or `git restore` passes on purpose. It can also stop a delete you wanted, for example one through a variable set from `$(pwd)`; then you run it yourself by typing `! <command>` in Claude Code. In a repository that names its own content filter in its git settings, the guard does not ask git what has changed and treats every hard reset as one over unsaved work. In a command with unusual quoting (`$'...'`, a quote inside `${ }`, a `case` statement) it reads everything a second time with the quotes ignored and is stricter there.
- The session state is taken from the transcript without a model, so it is a record of what was asked and touched. It holds no summary of decisions or reasons. Secrets are replaced by shape (keys, tokens, a value after a name like `password` or `DB_PASSWORD`, "the password is ..."). A password in a plain sentence ("use password X to deploy") or a bare secret with no name beside it stays in the file, which only you can read. A new start in the same project gets the state of whichever session saved last.
- It does not make Claude smarter, and it does not save tokens.

## FAQ

### What is god-mode-os?

A control layer for Claude Code that runs outside the model: 10 hooks, a secret scan and an optional local skill router. The hooks stop destructive shell commands, keep the thread of a session across compaction, make Claude ask before it changes its own config or a `CLAUDE.md` file, and send a reply back once when it gives a percentage with no source or names a file nobody opened.

### How is a hook different from a rule in CLAUDE.md?

A rule in `CLAUDE.md` is text the model reads and can skip. A hook is a script that Claude Code runs in your shell before a tool call or at the end of a reply. The model cannot skip it, though a deliberate workaround can get around it (see [Known limits](#known-limits)).

### Does it send my code or prompts anywhere?

No. The hooks make no network calls and send no telemetry. Two optional parts can, and both are off by default. See [PRIVACY.md](PRIVACY.md).

### Does it save tokens?

No. Measured: it costs about 2% more when nothing fires, and one extra reply when a check fires. A check that does not fire costs nothing by itself, and the skill router searches locally with 0 API tokens. See [What it costs in tokens](#what-it-costs-in-tokens).

### Does it make Claude smarter?

No. It makes Claude stop at the points you care about.

### Does it work on Linux and Windows?

macOS and Linux: yes, the install and the smoke test run on both in CI. Windows has not been tested.

### How do I remove it?

`/plugin uninstall god-mode-os`, or `./uninstall.sh`. The script removes its links and its entries in `settings.json` and leaves the rest of the file as it is.

### Will my existing hooks still work?

Yes. The plugin adds its own hooks next to yours. `install.sh` adds entries to `settings.json` and does not change or remove existing ones.

### Claude was blocked and I want the change. What now?

Make the change yourself. Or run `bash hooks/discipline/discipline-toggle.sh off`, let Claude do it, and switch back with `on`.

### What if a check keeps firing on honest replies?

Turn that one check off with its `GMOS_CHECK_*` switch, and please open an issue with the sentence that was blocked.

## Compatibility

Developed on macOS. CI runs the smoke test, shellcheck and an install and uninstall dry run on Linux and macOS. The optional router needs Docker and Ollama.

## Contributing

Issues and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). A new check comes with test cases, its own switch, and is off by default.

## Cite

Use the "Cite this repository" button on GitHub, which reads [CITATION.cff](CITATION.cff). In short: Gabrans Zukovs, H. (2026). *god-mode-os: discipline hooks for Claude Code* (version 0.2.1). https://github.com/Wishmakingfairy/god-mode-os-for-claude-code

## Author

Built by **Harald Gabrans Zukovs** ([@Wishmakingfairy on GitHub](https://github.com/Wishmakingfairy) · [LinkedIn](https://linkedin.com/in/haraldsgabrans)).

## License

[MIT](LICENSE).
