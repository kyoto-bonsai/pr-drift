# pr-drift

Two checks to run before you send a pull request, or before you refresh one that has been open for a while.

## 1. Has the base branch changed what your pull request means?

Git warns you only when two changes touch the same lines. It stays silent when the base branch has added a new caller of a function your pull request rewrites. The pull request still merges, the checks may still pass, and the behaviour is wrong.

`drift` looks for exactly that, using git alone. No model is involved.

```
python3 -m prdrift drift --repo OWNER/NAME --pr 123
python3 -m prdrift drift --local path/to/clone --head my-branch
```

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

A flag is a place to read, not a verdict. `READ` exits with status 1, so it can stop a script.

## 2. Does this text hold something that should not be sent?

```
python3 -m prdrift leaks --config my-private-words.json patch.diff description.md
git diff main | python3 -m prdrift leaks -
```

Built in: private keys, GitHub and AWS tokens, assignments that look like secrets, home-folder paths, private network addresses, and email addresses (no-reply and example addresses are let through). Your own words, such as host names or client names, go in a file that you keep and this tool never ships:

```
{"literals": ["internal-hostname", "Client Name"], "regexes": ["TICKET-[0-9]+"]}
```

Hits are printed masked, so the scan's own output is safe to paste.

## Install

Python 3.9 or later and git. Nothing else. Clone the repository and run the commands above from its folder.

```
python3 -m unittest discover -s tests      # 11 tests, no network
```

## Limits

- `drift` reads Go source only. Function names come from the hunk headers git prints for Go files.
- It searches for at most 30 changed functions per pull request unless you raise `--max-symbols`, and it says when it stopped short.
- Very common names such as `Get` or `Run` are not searched: every hit would be noise.
- A reference is matched by name. A different function with the same name in another package will be flagged too.
- `leaks` finds patterns. It cannot know that a sentence gives away something private.
- `--repo` fetches from GitHub over HTTPS and so works on public repositories. For a private one, use `--local`.

## Where it came from

These two checks were cut from scripts used to keep a set of open pull requests current on two open-source projects. The first exists because a pull request of ours kept merging cleanly after the base branch added a new reader of a function it had re-spelled.

## Not here yet

From the same scripts, not yet cut: a list of replies owed on your open issues and pull requests, a reader of required checks, and a reader of credit on merged work.

## Licence

MIT. See `LICENSE`.

Andrew Steven Pierce orchestrates the AI agents that drafted this, and is accountable for them.
