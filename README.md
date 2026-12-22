# pr-drift

Five small readers for someone who keeps pull requests open on other people's projects: two to run before you send or refresh one, three to run while it is open and after it lands.

```
uv tool install git+https://github.com/kyoto-bonsai/pr-drift
```

That adds one command, `pr-drift`. It needs Python 3.9 or later and git, and it installs nothing else. [Install](#install) has the other ways, one of them a clone with nothing installed.

## The case `drift` was written for

In November 2026 we had a pull request open on Beads, [gastownhall/beads#8097](https://github.com/gastownhall/beads/pull/8097). It changed how the function `DirToFileURL` spells a Windows drive path in a URL: `file:///C:/...`, where it had been `file://` followed by the path, `file://c:\...`.

On 11 November the base branch gained a new function, `RestoreSourceURL`. It calls `DirToFileURL` and takes the path back out of the URL by cutting `file://` off the front. With the old spelling that leaves the path. With the new one, for a Windows drive, it leaves `/C:/...`.

Git did stop the merge, in two places: the changelog, and the first line of the comment above `DirToFileURL`, which the pull request had reworded and directly above which the base branch had put its new code. That second stop shows the new code between its markers, `RestoreSourceURL` and its call among 79 lines of it, as the base branch's side. Neither stop says that the new function reads what the pull request changed: the conflict is over a comment line, and settling both stops changes nothing in the function. [Our own note on the pull request](https://github.com/gastownhall/beads/pull/8097#issuecomment-7436912809), five days before the fix, named the two files in conflict and did not mention the new function.

The maintainers found it when they brought the branch up to date on 10 December, and fixed it in [a commit of its own](https://github.com/gastownhall/beads/pull/8097/commits/be445e41761493d49a4aed5db82efbe01227b087). Its message says what the merge would otherwise have done on Windows: "every restore from a drive path would have been refused before Dolt ran".

We wrote the first form of `drift` that day, as a script in our own files. It is not in this repository, whose history starts with the rewrite of 16 December 2026. `drift` uses git alone, and this is what it prints for the pull request as it stood before that fix:

```
$ pr-drift drift --local beads.git --head bdfdb06aa5 --base b9fabb2983
bdfdb06aa5 READ  base is 144 commits ahead; 0 same-function edits; 1 new reference in code, 0 in tests
           the base now calls     DirToFileURL  at internal/storage/versioncontrolops/backup.go:248  | url, err := DirToFileURL(dir)
```

Line 248 is the first statement of `RestoreSourceURL`. To see it yourself:

```
git init --bare beads.git
git -C beads.git fetch --no-tags https://github.com/gastownhall/beads.git bdfdb06aa58ef0ec10f99d3d8f331b61ee961043 b9fabb2983135bf9bb8a5d318ca55f82f84d3cb5
pr-drift drift --local beads.git --head bdfdb06aa5 --base b9fabb2983
```

The fetch brings about 180 MB. The first id is the pull request's head before the fix. It is on no branch now, and GitHub still gave it by its id on 21 December 2026. The second is the base branch the fix was made on.

## The five commands

| Command | Question it answers | Reads |
|---|---|---|
| `drift` | Has the base branch changed what my pull request means? (Go source only, for now) | git |
| `leaks` | Does this text hold something that should not be sent? | the text you give it |
| `owed` | Where did someone else speak last on my open issues and pull requests? | GitHub's API |
| `checks` | Which checks does the base branch require, and where does my pull request stand on each? | GitHub's API |
| `credit` | Is my name on my merged work, in the base branch's history? | GitHub's API |

## 1. Has the base branch changed what your pull request means?

Git warns you only when it cannot combine the changes on the two sides. It stays silent when the base branch has added a new caller of a function your pull request rewrites, in a file your pull request does not touch: there is nothing for it to combine. The pull request still merges, the checks may still pass, and the behaviour is wrong. When the new caller lands beside your change, as in the case above, git stops on the text and still says nothing about the caller.

`drift` looks for exactly that, using git alone. No model is involved. It reads Go source only, and it searches for functions: the ones your pull request edits, adds, removes or renames. A pull request in which it finds nothing it can search is flagged `unread`, never `quiet`.

```
pr-drift drift --repo OWNER/NAME --pr 123 [--pr 456]
pr-drift drift --local path/to/clone --head my-branch
```

`--base` names the branch your pull requests target. With `--repo` it defaults to the repository's default branch, which `drift` reads from GitHub with git; with `--local` it defaults to `main`.

`--repo` fetches the base branch and each pull request's head into a copy of the history kept in `~/.cache/pr-drift/` (`--cache` moves it). The first run on a large repository downloads all the history behind the base branch and those pull requests (no tags and no other branches). `--since 2026-01-01` fetches only the history from that date on.

`--max-symbols` sets how many changed functions are searched (30 by default, 0 or more; see Limits for the names it never searches), and `--json` prints the full result as JSON.

For each pull request it prints one of four flags:

| Flag | Meaning |
|---|---|
| `READ` | The base branch changed a function your pull request changes, in the same file, or added a reference to one outside test files |
| `look` | The base branch changed a Go file your pull request changes (test files aside), or added a reference in a test file |
| `quiet` | Neither |
| `unread` | `drift` had nothing it could search, so it cannot tell: the pull request changes no Go file outside tests, or no function in them, or only functions whose names it does not search (see Limits). The line says which |

The output for a real pull request is [near the top of this page](#the-case-drift-was-written-for).

When some of the changed functions have names it does not search, a line under the flag names them. A flag is a place to read, not a verdict.

## 2. Does this text hold something that should not be sent?

```
pr-drift leaks --config my-private-words.json patch.diff description.md
git diff main | pr-drift leaks -
```

It is a last look at one piece of text before you send it: a patch, a description, a comment. It is not a secret scanner for a repository or its history; for that, use a tool built for it, such as gitleaks or TruffleHog.

What sets it apart is your own list. Your own words, such as host names or client names, go in a file that you keep and this tool never ships:

```
{"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
```

It also tries a few built-in patterns, one line at a time:

| Kind | What it looks for |
|---|---|
| `private_key` | The line that opens a private key block |
| `github_token`, `aws_access_key`, `json_web_token` | The usual shapes of those three |
| `secret_assignment` | A value given to a name that holds `secret`, `password`, `passwd`, `pwd`, `token`, `api_key`, `access_key` or `private_key` |
| `home_path`, `windows_home_path` | A home folder on macOS, Linux or Windows, which gives away a user name |
| `private_ipv4`, `private_ipv6` | An address in the private ranges |
| `email_address` | An email address, apart from no-reply and `example` addresses |

These are patterns, not a parser. Each can miss a secret written another way, and each can flag something harmless. The expressions are in `prdrift/leaks.py`, and the tests show forms each one catches and forms it leaves.

Hits are printed masked: a long hit shows its first and last two characters, a short one only its first. Without `--config`, the summary line says that only the built-in patterns were tried.

## 3. Where do I owe a reply?

```
pr-drift owed --user YOUR-LOGIN --repo OWNER/NAME [--repo OWNER/OTHER] [--commented]
```

For each open issue and pull request you opened (with `--commented`, also those you only commented on), it reads the comments, reviews and inline review comments and lists the open items where a person other than you has written since you last did, oldest first. The number is how many things they wrote since then: each comment and inline comment counts once, and a review counts when it has words of its own or asks for changes with no inline comments. Bots, approvals with no words, and the empty cover of a review whose inline comments are already counted are left out.

```
OWNER/NAME#412    pull request 2 since you; last: a-maintainer (review changes_requested) at 2026-12-04T15:02:07Z
           fix(store): keep the restore path absolute
1 item(s) where someone else spoke last
```

## 4. Which checks are required, and are mine passing?

```
pr-drift checks --repo OWNER/NAME --pr 412 [--pr 415]
```

The required checks come from the two places GitHub keeps them: classic branch protection (the branch endpoint) and rulesets (the branch rules endpoint). A requirement is a name, and sometimes the GitHub App it must come from. Each is matched to the check runs and the commit status of that name on the pull request's head commit, and every result it is matched to must pass. A requirement that names an app reads only that app's newest check run; one that names no app reads the newest check run of each app that sent one, so it may say `red` where GitHub would let the merge through. Newest is by start time; when several runs from one app share it, the worst of them counts. A name reported both as a check run and as a commit status must pass both ways, as GitHub requires. A check that was skipped or neutral counts as passed, as GitHub counts it.

The verdict is `green` (every required check this reader can see has passed), `red`, `waiting` (a required check has not finished, or has not reported) or `unknown` (the branch lists no required checks this reader can see, or a requirement that names an app passed only as a commit status, which does not say which app sent it). Failing results that no requirement reads are listed apart, by name, or as `NAME (app ID)` for a run of a required name from an app its requirement does not name. The required-checks rule does not stop a merge for them, but a reviewer may still ask about them:

```
#412    red     head 9f8e7d6c5b on main; 8 required
           required  failure   unit tests
           failing, not required: nightly fuzz
```

## 5. Is my name on my merged work?

```
pr-drift credit --user YOUR-LOGIN --repo OWNER/NAME [--since 2026-01-01]
```

For each merged pull request you opened, it reads the commit the merge left on the base branch. A squash or rebase commit credits you if you are its author or a `Co-authored-by:` line names you: its name is your login or your profile name, or its address is your GitHub no-reply address. That is `ID+LOGIN@users.noreply.github.com` when ID is your account's number, whatever login follows the `+` (so an address from before you renamed your account still counts), or the older `LOGIN@users.noreply.github.com` when LOGIN is your login. No other address counts, at any domain. Someone else with the same profile name would be credited too. A merge commit keeps your own commits, so it reads those. It then checks that the commit is in the base branch.

```
#398    author    1a2b3c4d5e  merged 2026-11-29 by a-maintainer; squash or rebase commit by YOUR-LOGIN
#405    author    6f7e8d9c0b  merged 2026-12-02 by a-maintainer; merge commit; read your 3 commits
2 merged; 0 without your name
```

## Install

Python 3.9 or later and git. Nothing else is installed with it.

```
uv tool install git+https://github.com/kyoto-bonsai/pr-drift
```

or `pipx install git+https://github.com/kyoto-bonsai/pr-drift`. Either adds the command `pr-drift`. To run it once without adding the command: `uvx --from git+https://github.com/kyoto-bonsai/pr-drift pr-drift --help`. uv keeps a copy in its cache.

It also runs from a clone with nothing installed, as `python3 -m prdrift` with the same arguments:

```
git clone https://github.com/kyoto-bonsai/pr-drift.git
cd pr-drift
python3 -m prdrift --help
python3 -m unittest discover -s tests      # the tests; no network
```

The tests pass on Python 3.9, 3.12, 3.13 and 3.14 on macOS, on Python 3.9, 3.12 and 3.14 on Linux and on Python 3.14 on Windows. GitHub runs them on all three at every push, then installs the package and runs `pr-drift --version` (`.github/workflows/tests.yml`). On Windows nothing beyond that has been tried.

The tool needs no Go. If you have Go, this compares what `drift` reads in a Go project's files (its functions, where each signature ends, and its tokens, with the semicolons Go adds at a line's end) with what Go's own parser and scanner read, and exits 1 on any difference:

```
(cd verify && go run . /path/to/a/go/project) | python3 verify/compare.py
```

`owed`, `checks` and `credit` read GitHub's REST API. Without a token GitHub allows 60 requests an hour, which `owed` can use up on a busy repository. Set `GITHUB_TOKEN` to a token that can read public repositories. It is sent only to `api.github.com`, never on a redirect to another host. Spaces and line breaks around it are removed; a value that cannot be a GitHub token (shorter than 8 characters, or holding anything but letters, digits, `_`, `.` and `-`) is refused before any request is made. Everything this tool writes to standard error, and its usage and help text, has an accepted token's value taken out first.

Every command takes `--json`. Every command exits with one of three statuses, so each can stop a script:

| Status | Meaning |
|---|---|
| 0 | Nothing to look at |
| 1 | Something to look at: a `READ` or `unread` flag, a hit, a reply owed, a red check, a merge without your name, or a list GitHub cut short (see Limits) |
| 2 | The tool could not run; one sentence on standard error says why |

## Limits

- `drift` reads Go source only, and only functions: those a file declares with `func` at its top level, methods included. A function is changed when its code differs, in its signature or its body. Code is compared as Go's tokens, so a change to comments, spacing or line breaks alone is no change: a function folded onto one line or opened over several is the same code, and so is a file given CRLF line ends, inside a raw string too, where Go itself drops the carriage return. Moving a function within its file is no change either. A function the pull request adds, removes or renames is changed too; a removed or renamed one is searched under its old name. A change to a type, a constant, a variable or an import is not read, and a function kept in a variable (`var f = func() {}`) is not found. Test files count only as places where a new reference can appear. On a project in another language every pull request is `unread`.
- Go is read by its own lexical rules, not guessed from how a line begins: comments, strings, tokens, the semicolons Go adds by itself at a line's end, and where each function's signature ends and its body begins. This was compared with Go's own parser and scanner on 18 December 2026, on cli/cli at commit e76c5f02e3 (1,137 files, 7,383 functions, 1,906,180 tokens) and on the Go 1.26.5 standard library (the 7,665 files its parser accepts, 88,299 functions, 16,756,520 tokens): every function with its first and last line, every signature's end and every token with its line was the same, with no difference. Three things are evened out when code is compared, because they are layout and not code: a semicolon before a closing `)` or `}` and the comma after the last item of a list, both of which Go lets a writer leave out, and the spelling of a number, which is taken as `gofmt` writes it: prefix and exponent in lower case (`0X1F` is `0x1F`), and no leading zeros on a whole imaginary number (`002i` is `2i`). `gofmt` run on code that was not formatted can also change the code itself: it drops needless parentheses, as in `if (ok) {`, and an empty statement between two others in a body written over several lines, as in `x++;; y++`. To `drift` that is an edit. `verify/` runs the same check on any Go project (see Install).
- Names shorter than four letters, very common names such as `Get` or `Run`, and names that begin with `Test`, `Benchmark`, `Example` or `Fuzz` are not searched: every hit would be noise. The output names the changed functions it skipped for this reason, and when it could search none the flag is `unread`.
- Of the names left, it searches at most 30 per pull request unless you raise `--max-symbols`, and it says how many it left out.
- A reference is matched by name, as a whole word. Anything else in code with the same name is flagged too (a function in another package, a type, a field), and so is the name inside a string. Words in a comment are not a reference. Neither is the signature of a function declaration (its receiver, name, parameters and result types): a second function declared with the same name is not flagged by its declaration, and nothing else written inside a signature is read. A declaration's body counts, on the same line or not.
- A reference is one use of the name, known by the code around it, compared as tokens, so comments, spacing and line breaks play no part. Each use in a file on the base branch is paired with a use the file had where your branch began: one in a statement of the same code, or on a line that holds the same code. A use left with no pair is new. So a second caller written exactly like the first counts (the file has two where it had one), and so does a use whose statement was edited on its line. A line can hold more than one statement (`if err := f(x); err != nil {` holds two and opens a block): an edit to another statement on that line leaves the use as it was, and so does an edit outside the `{ }` the use is written in. Code only laid out again is not new: a one-line function opened over several lines, a comment set inside a call, a call's arguments put on lines of their own, a `var ( ... )` group folded or opened. A use that is changed and laid out again in one step is new. A use only moved within its file is not new, and a file git sees as renamed is compared with the file it was; a call moved to another file is new there. When a statement runs over several lines and the line that names the function is as it was, a change on its other lines is not seen. A statement here runs from one `;` to the next inside one pair of braces, the semicolons Go adds at a line's end among them, and holds whole any `{ }` written inside it; the semicolon before the `)` that closes a group ends nothing.
- Two functions are the same function when they have the same name and, for methods, the same receiver type, in the same file as it was where your branch began.
- `leaks` finds patterns and the words on your list. It cannot know that a sentence gives away something private, and no hit does not mean no secret.
- `--repo` fetches from GitHub over HTTPS and so works on public repositories. For a private one, use `--local`.
- `owed` lists open items only, and counts what people wrote, not what they asked. A comment that needs no answer is listed too.
- `owed --commented` on a busy account lists every thread you have spoken on, and makes about three API requests per thread. Use a token, and start with one `--repo`.
- `checks` sees only the required checks that branch protection and rulesets list, and cannot see which app sent a commit status. A project can also stop a merge in ways it does not see, such as a merge queue, a required review or a bot, so `green` means every requirement it can see has passed, not that the pull request can merge. If neither lists a required check, the verdict is `unknown`, never `green`.
- GitHub's lists have ends: a search returns at most 1,000 results, a pull request's commit list at most 250, and this tool reads at most 1,000 items of any list. When a list may hold more than was read (GitHub says its results are incomplete, its count is more than came back, or the read stopped at one of those limits), the command says so on standard error and exits 1.
- `credit` cannot see work that a maintainer landed in a commit of their own after closing your pull request unmerged. It reads merged pull requests only.

## Where it came from

These readers come from the practice of keeping a set of open pull requests current on two open-source projects. `drift` came from [the case near the top of this page](#the-case-drift-was-written-for).

## Cite

Andrew Steven Pierce. pr-drift, version 0.1.0. Private Pierce, 22 December 2026. https://github.com/kyoto-bonsai/pr-drift

Created by [Andrew Steven Pierce](https://privatepierce.com/about/andrew-pierce/). Published by Private Pierce.

## Licence

MIT. See `LICENSE`.

Andrew Steven Pierce orchestrates the AI agents that found and drafted this, and is accountable for them.
