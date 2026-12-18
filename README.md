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

Git warns you only when it cannot combine the changes on the two sides. It stays silent when the base branch has added a new caller of a function your pull request rewrites, in a file your pull request does not touch: there is nothing for it to combine. The pull request still merges, the checks may still pass, and the behaviour is wrong.

`drift` looks for exactly that, using git alone. No model is involved.

```
python3 -m prdrift drift --repo OWNER/NAME --pr 123 [--pr 456]
python3 -m prdrift drift --local path/to/clone --head my-branch
```

`--base` names the branch your pull requests target. With `--repo` it defaults to the repository's default branch, which `drift` reads from GitHub with git; with `--local` it defaults to `main`.

`--repo` fetches the base branch and each pull request's head into a copy of the history kept in `~/.cache/pr-drift/` (`--cache` moves it). The first run on a large repository downloads all the history behind the base branch and those pull requests (no tags and no other branches). `--since 2026-01-01` fetches only the history from that date on.

`--max-symbols` sets how many changed functions are searched (30 by default, 0 or more; see Limits for the names it never searches), and `--json` prints the full result as JSON.

For each pull request it prints one of three flags:

| Flag | Meaning |
|---|---|
| `READ` | The base branch changed a function your pull request changes, in the same file, or added a reference to one outside test files |
| `look` | The base branch changed a Go file your pull request changes (test files aside), or added a reference in a test file |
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

The built-in patterns are below. Each reads one line at a time, and each can miss a secret written another way; the exact expressions are in `prdrift/leaks.py`.

- The opening line of a private key block, `-----BEGIN ... PRIVATE KEY-----`, in capitals.
- A GitHub token: `ghp_`, `gho_`, `ghu_`, `ghs_` or `ghr_` and 30 or more letters and digits, or `github_pat_` and 40 or more letters, digits and `_`. An AWS access key id: `AKIA` or `ASIA` and 16 capitals and digits. A JSON web token: three parts joined by dots, the first two starting `eyJ` and 11 characters or more, the third 8 or more.
- A value given to a secret's name. The name holds `api_key`, `access_key` or `private_key` (with `_`, `-` or nothing between the two words, never a space), or `secret`, `password`, `passwd`, `pwd` or `token`, alone or inside a longer name such as `client_secret` or `GITHUB_TOKEN`, also as a quoted JSON key. It is followed by `=`, `:`, `:=` or `=>`. A quoted value is caught when it is 8 characters or more with no whitespace in it, unless it starts with `$`, `<`, `{` or `%`, which marks a placeholder such as `${TOKEN}` or `<your key>`. An unquoted value is read up to the first character that is not a letter, a digit or one of `/ + _ - =`, and is caught when that part is 16 characters or more. A bare `key` is never a secret's name.
- A home folder: `/Users/NAME/` or `/home/NAME/`, where NAME is letters, digits, `.`, `_` and `-`; or `C:\Users\NAME\` with any drive letter and in any letter case, where NAME may hold spaces.
- A private network address: an IPv4 address in `10/8`, `172.16/12`, `192.168/16` or `100.64/10` (shared address space, which some private networks use), or an IPv6 address in `fc00::/7` that Python's `ipaddress` module can read.
- An email address, except an address at `users.noreply.github.com`, `example.com`, `example.org`, `example.net` or `example.invalid`, and `noreply@` or `no-reply@` at any domain.

Your own words, such as host names or client names, go in a file that you keep and this tool never ships:

```
{"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
```

Hits are printed masked: a long hit shows its first and last two characters, a short one only its first. Without `--config`, the summary line says that only the built-in patterns were tried.

## 3. Where do I owe a reply?

```
python3 -m prdrift owed --user YOUR-LOGIN --repo OWNER/NAME [--repo OWNER/OTHER] [--commented]
```

For each open issue and pull request you opened (with `--commented`, also those you only commented on), it reads the comments, reviews and inline review comments and lists the open items where a person other than you has written since you last did, oldest first. The number is how many things they wrote since then: each comment and inline comment counts once, and a review counts when it has words of its own or asks for changes with no inline comments. Bots, approvals with no words, and the empty cover of a review whose inline comments are already counted are left out.

```
OWNER/NAME#412    pull request 2 since you; last: a-maintainer (review changes_requested) at 2026-12-04T15:02:07Z
           fix(store): keep the restore path absolute
1 item(s) where someone else spoke last
```

## 4. Which checks are required, and are mine passing?

```
python3 -m prdrift checks --repo OWNER/NAME --pr 412 [--pr 415]
```

The required checks come from the two places GitHub keeps them: classic branch protection (the branch endpoint) and rulesets (the branch rules endpoint). A requirement is a name, and sometimes the GitHub App it must come from. Each is matched to the check runs and the commit status of that name on the pull request's head commit, and every result it is matched to must pass. A requirement that names an app reads only that app's newest check run; one that names no app reads the newest check run of each app that sent one, so it may say `red` where GitHub would let the merge through. A name reported both as a check run and as a commit status must pass both ways, as GitHub requires. A check that was skipped or neutral counts as passed, as GitHub counts it.

The verdict is `green` (every required check this reader can see has passed), `red`, `waiting` (a required check has not finished, or has not reported) or `unknown` (the branch lists no required checks this reader can see, or a requirement that names an app passed only as a commit status, which does not say which app sent it). Failing checks that are not required are listed apart: the required-checks rule does not stop a merge for them, but a reviewer may still ask about them:

```
#412    red     head 9f8e7d6c5b on main; 8 required
           required  failure   unit tests
           failing, not required: nightly fuzz
```

## 5. Is my name on my merged work?

```
python3 -m prdrift credit --user YOUR-LOGIN --repo OWNER/NAME [--since 2026-01-01]
```

For each merged pull request you opened, it reads the commit the merge left on the base branch. A squash or rebase commit credits you if you are its author or a `Co-authored-by:` line names you: its name is your login or your profile name, or its address is your GitHub no-reply address. That is `ID+LOGIN@users.noreply.github.com` when ID is your account's number, whatever the login after the `+` (so an address from before you renamed your account still counts), or the older `LOGIN@users.noreply.github.com` when LOGIN is your login. No other address counts, at any domain. Someone else with the same profile name would be credited too. A merge commit keeps your own commits, so it reads those. It then checks that the commit is in the base branch.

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
python3 -m unittest discover -s tests      # 57 tests, no network
```

`owed`, `checks` and `credit` read GitHub's REST API. Without a token GitHub allows 60 requests an hour, which `owed` can use up on a busy repository. Set `GITHUB_TOKEN` to a token that can read public repositories. It is sent only to `api.github.com`, never on a redirect to another host. Spaces and line breaks around it are removed; a token shorter than 8 characters, or with any character other than letters, digits, `_`, `.` and `-`, is refused before any request is made, and the refusal does not show it. A token that is accepted is taken out of every message on standard error, as is anything after the word `Bearer`.

Every command takes `--json`. Every command exits with one of three statuses, so each can stop a script:

| Status | Meaning |
|---|---|
| 0 | Nothing to look at |
| 1 | Something to look at: a `READ` flag, a hit, a reply owed, a red check, a merge without your name, or a list GitHub cut short (see Limits) |
| 2 | The tool could not run; one sentence on standard error says why |

## Limits

- `drift` reads Go source only. Function names come from the hunk headers git prints for Go files outside test files, and from the functions the pull request adds. Test files count only as places where a new reference can appear.
- Names shorter than four letters, very common names such as `Get` or `Run`, and names that begin with `Test`, `Benchmark`, `Example` or `Fuzz` are not searched: every hit would be noise.
- Of the names left, it searches at most 30 per pull request unless you raise `--max-symbols`, and it says how many it left out.
- A reference is matched by name. A different function with the same name in another package will be flagged too.
- `leaks` finds patterns. It cannot know that a sentence gives away something private.
- `--repo` fetches from GitHub over HTTPS and so works on public repositories. For a private one, use `--local`.
- `owed` lists open items only, and counts what people wrote, not what they asked. A comment that needs no answer is listed too.
- `owed --commented` on a busy account lists every thread you have spoken on, and makes about three API requests per thread. Use a token, and start with one `--repo`.
- `checks` sees only the required checks that branch protection and rulesets list, and cannot see which app sent a commit status. A project can also stop a merge in ways it does not see, such as a merge queue, a required review or a bot, so `green` means every requirement it can see has passed, not that the pull request can merge. If neither lists a required check, the verdict is `unknown`, never `green`.
- GitHub's lists have ends: a search returns at most 1,000 results, a pull request's commit list at most 250, and this tool reads at most 1,000 items of any list. When a list may hold more than was read (GitHub says its results are incomplete, its count is more than came back, or the read stopped at one of those limits), the command says so on standard error and exits 1.
- `credit` cannot see work that a maintainer landed in a commit of their own after closing your pull request unmerged. It reads merged pull requests only.

## Where it came from

These readers come from the practice of keeping a set of open pull requests current on two open-source projects. `drift` exists because a pull request of ours kept merging cleanly after the base branch added a new reader of a function it had re-spelled.

## Licence

MIT. See `LICENSE`.

Andrew Steven Pierce orchestrates the AI agents that drafted this, and is accountable for them.
