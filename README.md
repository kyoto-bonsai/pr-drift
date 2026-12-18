# pr-drift

Five small readers for someone who keeps pull requests open on other people's projects: two to run before you send or refresh one, three to run while it is open and after it lands.

| Command | Question it answers | Reads |
|---|---|---|
| `drift` | Has the base branch changed what my pull request means? | git |
| `leaks` | Does this text hold something that should not be sent? | the text you give it |
| `owed` | Where did someone else speak last on my open issues and pull requests? | GitHub's API |
| `checks` | Which checks does the base branch require, and where does my pull request stand on each? | GitHub's API |
| `credit` | Is my name on my merged work, in the base branch's history? | GitHub's API |

## 1. Has the base branch changed what your pull request means?

Git warns you only when two changes touch the same lines. It stays silent when the base branch has added a new caller of a function your pull request rewrites. The pull request still merges, the checks may still pass, and the behaviour is wrong.

`drift` looks for exactly that, using git alone. No model is involved.

```
python3 -m prdrift drift --repo OWNER/NAME --pr 123 [--pr 456]
python3 -m prdrift drift --local path/to/clone --head my-branch
```

`--base` names the branch your pull requests target. With `--repo` it defaults to the repository's default branch, which `drift` reads from GitHub with git; with `--local` it defaults to `main`.

`--repo` fetches the base branch and each pull request's head into a copy of the history kept in `~/.cache/pr-drift/` (`--cache` moves it). The first run on a large repository downloads its whole history. `--since 2026-01-01` fetches only the history from that date on.

`--max-symbols` sets how many changed functions are searched (30 by default), and `--json` prints the full result as JSON.

For each pull request it prints one of three flags:

| Flag | Meaning |
|---|---|
| `READ` | The base branch changed a function your pull request changes, or added a reference to one |
| `look` | The base branch touched the same files, or added a reference in a test |
| `quiet` | Neither |

Sample output:

```
#412     READ  base is 37 commits ahead; 0 same-function edits; 1 new references in code, 0 in tests
           the base now calls     PathToURL  at store/restore.go:4  | return PathToURL(p)
```

A flag is a place to read, not a verdict.

## 2. Does this text hold something that should not be sent?

```
python3 -m prdrift leaks --config my-private-words.json patch.diff description.md
git diff main | python3 -m prdrift leaks -
```

Built in: private keys, GitHub and AWS tokens, a key, secret, password or token given a value (a quoted value of 8 characters or more, or an unquoted one of 16 or more), home-folder paths, private network addresses, and email addresses (no-reply and example addresses are let through). Your own words, such as host names or client names, go in a file that you keep and this tool never ships:

```
{"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
```

Hits are printed masked: a long hit shows its first and last two characters, a short one only its first. Without `--config`, the summary line says that only the built-in patterns were tried.

## 3. Where do I owe a reply?

```
python3 -m prdrift owed --user YOUR-LOGIN --repo OWNER/NAME [--repo OWNER/OTHER] [--commented]
```

For each open issue and pull request you opened (with `--commented`, also those you only commented on), it reads the comments, reviews and review comments, leaves out bots and reviews with no words in them, and lists the items where a person other than you has written since you last did, oldest first:

```
OWNER/NAME#412    pull request 2 since you; last: a-maintainer (review changes_requested) at 2026-12-04T15:02:07Z
           fix(store): keep the restore path absolute
1 item(s) where someone else spoke last
```

## 4. Which checks are required, and are mine passing?

```
python3 -m prdrift checks --repo OWNER/NAME --pr 412 [--pr 415]
```

The required checks come from GitHub's branch endpoint, which gathers rulesets and classic branch protection. Each is matched by name to the newest check run or commit status on the pull request's head commit. A check that was skipped or neutral counts as passed, as GitHub counts it. The verdict is `green`, `red`, `waiting` (a required check has not finished, or has not reported) or `unknown` (the branch lists no required checks this reader can see). Failing checks that are not required are listed apart, because they do not block a merge but a reviewer may still ask about them:

```
#412    red     head 9f8e7d6c5b on main; 8 required
           required  failure   unit tests
           failing, not required: nightly fuzz
```

## 5. Is my name on my merged work?

```
python3 -m prdrift credit --user YOUR-LOGIN --repo OWNER/NAME [--since 2026-01-01]
```

For each merged pull request you opened, it reads the commit the merge left on the base branch. A squash or rebase commit credits you if you are its author or a `Co-authored-by:` line names you (by your login's no-reply address or your profile name). A merge commit keeps your own commits, so it reads those. It then checks that the commit is in the base branch.

```
#398    author    1a2b3c4d5e  merged 2026-11-29 by a-maintainer; squash or rebase commit by YOUR-LOGIN
#405    author    6f7e8d9c0b  merged 2026-12-02 by a-maintainer; merge commit; read your 3 commits
2 merged; 0 without your name
```

## Install

Python 3.9 or later and git. Nothing else.

```
git clone https://github.com/kyoto-bonsai/pr-drift.git
cd pr-drift
python3 -m prdrift --help
```

Run the commands above from that folder.

```
python3 -m unittest discover -s tests      # 34 tests, no network
```

`owed`, `checks` and `credit` read GitHub's REST API. Without a token GitHub allows 60 requests an hour, which `owed` can use up on a busy repository. Set `GITHUB_TOKEN` to a token that can read public repositories; it is sent only to `api.github.com` and never printed.

Every command takes `--json`. Every command exits with one of three statuses, so each can stop a script:

| Status | Meaning |
|---|---|
| 0 | Nothing to look at |
| 1 | Something to look at: a `READ` flag, a hit, a reply owed, a red check, a merge without your name |
| 2 | The tool could not run; one sentence on standard error says why |

## Limits

- `drift` reads Go source only. Function names come from the hunk headers git prints for Go files.
- It searches for at most 30 changed functions per pull request unless you raise `--max-symbols`, and it says when it stopped short.
- Very common names such as `Get` or `Run` are not searched: every hit would be noise.
- A reference is matched by name. A different function with the same name in another package will be flagged too.
- `leaks` finds patterns. It cannot know that a sentence gives away something private.
- `--repo` fetches from GitHub over HTTPS and so works on public repositories. For a private one, use `--local`.
- `owed` counts what people wrote, not what they asked. A comment that needs no answer is listed too.
- `owed --commented` on a busy account lists every thread you have spoken on, and makes about three API requests per thread. Use a token, and start with one `--repo`.
- `checks` can see only what GitHub's branch endpoint shows. If a project enforces a check some other way, the verdict is `unknown`, never `green`.
- `credit` cannot see work that a maintainer landed in a commit of their own after closing your pull request unmerged. It reads merged pull requests only.

## Where it came from

These readers come from the practice of keeping a set of open pull requests current on two open-source projects. `drift` exists because a pull request of ours kept merging cleanly after the base branch added a new reader of a function it had re-spelled.

## Licence

MIT. See `LICENSE`.

Andrew Steven Pierce orchestrates the AI agents that drafted this, and is accountable for them.
