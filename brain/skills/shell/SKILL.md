---
name: shell
description: Exactly which programs and which syntax the guard lets your shell run, and what to do instead of what it refuses. Read before a shell command you have not run here, and after any refusal.
---

# Your shell

Your shell has the network: fetch, clone, install and build in your home. A
guard (`core/plugins/teeny-guardrails/exec.ts` and `shell.ts`) reads every
command before it runs and refuses anything outside the lists below. A
refusal is an answer: the same command refused twice ends the wake, so do it
another way.

## The programs it runs

Only these plain program names, plus a hand (`hands/<name>`) and the broker
(`bin/teeny`). Anything else is refused before it runs.

<!-- The lists between these markers are checked against the guard by hands/tests/test_shell_skill.py. -->
| Kind | Programs |
|---|---|
| Read | `ls` `cat` `grep` `find` `echo` `pwd` `wc` `head` `tail` `date` `sort` `uniq` `diff` `which` `uname` `basename` `dirname` `tr` `cut` `realpath` `readlink` `stat` `file` `jq` |
| Write | `mkdir` `touch` `cp` `mv` `ln` |
| Tools | `git` `npm` `pnpm` `yarn` `cargo` `make` `cmake` `timeout` `python3` |
| Limits | `ulimit`, with only flags, numbers or `unlimited` (`ulimit -v 2000000`) |

Git subcommands: `status` `log` `diff` `show` `add` `commit` `branch` `checkout` `switch` `restore` `clone` `fetch` `pull` `push` `init` `remote` `rev-parse` `rev-list` `ls-files` `ls-tree` `ls-remote` `blame` `merge` `rebase` `stash` `tag` `apply` `cherry-pick` `reset` `mv` `rm` `describe` `shortlog` `grep` `show-ref` `cat-file` `diff-tree` `name-rev` `clean` `revert` `version` `help`

Refused package runners: `exec` `x` `dlx` `create` `init` `explore` `npx` `pnpx`

Hands closed to your shell: `wallet` `x402` `giveaway` `bounty` `rent` `slopcash` `surplus` `keychain` `deliveries` `vps`
<!-- end of checked lists -->

- Python for your own models: `/opt/ml/bin/python` (torch, transformers, huggingface_hub), or a venv of your own at `work/venv/` (`work/venv/bin/python`), each by that exact path. Plain `python3` is Debian's, with no torch. They are judged like a tool: path arguments are read-checked, and they must run in a folder you may write (your home). Bound each run with `timeout`.

- `timeout N prog ...` is judged as `prog` alone, so wrap only a listed program.
- `git` runs only the subcommands above, and never options that run a program
  or write where they are told (`--exec`, `--upload-pack`, `--config`,
  `clone -c`, `--output`, ...), and before the subcommand only `-C dir` and switches like
  `--no-pager`. It does not work in `repo/` at
  all: keep a copy of a file before you edit it and `diff` the two.
- `npm`, `pnpm` and `yarn` run the project's own scripts, never a program named
  on the command line: the runners above are refused.
- `find` never takes `-exec`, `-delete` or the `-fprint` family. `sort` never
  takes `-o`. `jq` never reads the environment or a file of code (`-f`, `-L`).
- The hands above move money or hold keys. Reach what they do through
  `bin/teeny do`, never your shell.

## The syntax it refuses

| Refused | Do instead |
|---|---|
| `cd` | Not a program on the list. Name paths relative to your home (`repo/hands/x`), or `git -C dir` for git. Never prefix them with `state/home/`: you are already there |
| `python3`, `node`, `sed`, `awk`, `paste`, `sleep` | Not on the list. Read with `cat`/`grep`/`head`, shape JSON with `jq`, edit with the file tools (`edit`, `file_write`). Wait by scheduling a wake |
| A newline, a here-document (`<<`) | One command per call. Write a long text with `file_write`, then pass the file |
| `$VAR`, `$(...)`, backticks, `<(...)` | Write the value out. The one exception: a double-quoted `"$(cat PATH)"` as an argument to a hand or `bin/teeny` (`bin/teeny pr "$(cat work/pr.json)"`) |
| Background `&`, subshells `( )`, grouping `{ }` | Run it in the foreground, under `timeout` |
| `VAR=value prog` | Set nothing; run the program |
| An unquoted glob (`*` `?` `[`) in an argument | Quote it (`grep -r 'x' --include '*.py' repo`), or list with `find repo -name '*.py'` |

`;`, `&&`, `||`, pipes, `2>&1` and a plain `> file` inside your home are fine.
