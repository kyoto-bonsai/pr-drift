"""Find pull requests that still merge cleanly but may have changed in meaning.

Git reports a conflict only when it cannot combine the two sides' changes. It
says nothing when the base branch has added a new caller of a function your
pull request rewrites, in a file the pull request does not touch: there is
nothing for it to combine. This module looks for that, with git alone and no model.

Go source only, for now. The functions are the ones a file declares with `func`
at its top level. Code is compared as Go's tokens (gosrc.py), so comments and
spacing never make a change or a reference.
A pull request in which no function can be searched is flagged "unread", never
"quiet". A flag is a place to read, not a verdict.
"""
import collections, os, re, subprocess

from . import gosrc

# Names too common to search for: every hit would be noise.
STOP = {
    "String", "Error", "Run", "New", "Close", "Name", "init", "main", "Get", "Set", "Len", "Less", "Swap",
    "Open", "Read", "Write", "Start", "Stop", "Type", "Validate", "Reset", "Add", "Load", "Save", "List",
    "Init", "Status", "Update", "Create", "Delete", "Find", "Parse", "Format", "Check", "Apply", "Execute",
    "Unwrap", "Commit",
}
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.M)
def sh(args, cwd=None, check=True, timeout=3600):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")  # never wait on a password prompt
    r = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise RuntimeError("%s -> rc %d: %s" % (" ".join(args)[:160], r.returncode, r.stderr[-300:]))
    return r.stdout


def raw(args, cwd):
    """A git command's output as text, whatever bytes a file holds."""
    r = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else ""


def is_code(path):
    return path.endswith(".go") and not path.endswith("_test.go")


def changed_files(repo, a, b):
    """The Go files that differ between two commits, as (path at a or None, path at b or None).
    A file git sees as renamed is one pair, so its unchanged lines are not taken for new ones."""
    tok = raw(["git", "diff", "--name-status", "-M", "-z", "--no-ext-diff", a, b, "--", "*.go"], repo).split("\0")
    pairs, i = [], 0
    while i + 1 < len(tok) and tok[i]:
        kind = tok[i][0]
        if kind in "RC" and i + 2 < len(tok):
            pairs.append((tok[i + 1], tok[i + 2]))
            i += 3
        else:
            pairs.append((None, tok[i + 1]) if kind == "A" else (tok[i + 1], None) if kind == "D" else (tok[i + 1], tok[i + 1]))
            i += 2
    return pairs


def blob(repo, rev, path):
    return raw(["git", "cat-file", "blob", "%s:%s" % (rev, path)], repo)


def changed_blocks(repo, a, old, b, new):
    """The blocks of lines git's diff of one file replaces: [((first, last) in a's copy, (first,
    last) in b's copy)]. A side with no lines in a block has last below first."""
    if old is None:
        return [((1, 0), (1, 10 ** 9))]
    out = raw(["git", "diff", "-U0", "--no-color", "--no-ext-diff", "%s:%s" % (a, old), "%s:%s" % (b, new)], repo)
    blocks = []
    for m in HUNK.finditer(out):
        first, count, first2, count2 = (1 if g is None else int(g) for g in m.groups())
        blocks.append(((first, first + count - 1), (first2, first2 + count2 - 1)))
    return blocks


def bodies(text):
    """(receiver type, name) -> the code of each function a Go file declares under that name, as
    tokens. Comments and spacing are not in it, so two versions of a function are the same code
    exactly when these are equal. A list, because a file may declare `init` more than once."""
    toks = gosrc.tokens(text)
    out, k = collections.defaultdict(list), 0
    for name, receiver, first, last in gosrc.functions(text):
        while k < len(toks) and toks[k][0] < first:
            k += 1
        start = k
        while k < len(toks) and toks[k][0] <= last:
            k += 1
        out[(receiver, name)].append(tuple(t for _, t in toks[start:k]))
    return out


def funcs_changed(repo, a, b, pairs):
    """path -> {(receiver type, name)} for each function whose code differs between a and b: its
    body or signature edited, or the function added, removed or renamed. A change to comments
    or spacing alone is no change, and neither is moving a function within its file. The path
    is the file's path at a, or at b for a file that a does not have."""
    res = {}
    for old, new in pairs:
        before = bodies(blob(repo, a, old)) if old else {}
        after = bodies(blob(repo, b, new)) if new else {}
        found = {f for f in set(before) | set(after) if sorted(before.get(f, [])) != sorted(after.get(f, []))}
        if found:
            res[old or new] = found
    return res


def files_naming(repo, rev, symbols):
    """The Go files at rev that hold any of the names as a whole word."""
    args = ["git", "grep", "-l", "-z", "-w", "-F"]
    for s in symbols:
        args += ["-e", s]
    out = raw(args + [rev, "--", "*.go"], repo)      # git grep exits 1 when nothing matches
    return {x[len(rev) + 1:] for x in out.split("\0") if x.startswith(rev + ":")}


def uses(text, words):
    """(rows, named) for one Go file. rows[line] is the code on that line as a tuple of tokens;
    named[symbol] is the lines that name that symbol in code or inside a string. A function
    declaration's signature is not a use of anything: its own name, and a result type that
    happens to share the name, are not calls. Its body counts, on the same line or not."""
    toks = gosrc.tokens(text)
    declared = {i for first, _, stop, _ in gosrc.signatures(toks) for i in range(first, stop)}
    rows, named = collections.defaultdict(list), collections.defaultdict(set)
    for i, (line, t) in enumerate(toks):
        if t[0] in "\"'`":
            for k, piece in enumerate(t.split("\n")):
                rows[line + k].append(piece.rstrip("\r"))
                for s, word in words.items():
                    if i not in declared and s in piece and word.search(piece):
                        named[s].add(line + k)
        else:
            rows[line].append(t)
            if t in words and i not in declared:
                named[t].add(line)
    return rows, named


def owner(text):
    """A function from a line number to the (receiver type, name) of the function that line of a
    Go file is in, or None for a line outside every function."""
    spans = gosrc.functions(text)
    return lambda n: next(((receiver, name) for name, receiver, first, last in spans if first <= n <= last), None)


def newest(after, before, in_after, in_before, blocks, extra):
    """Which of several copies of one line of code are the new ones, given the lines that hold it
    after and before. First by function: a function that holds more copies than it did holds the
    new ones. Then, inside one function, by the blocks of lines git's diff replaces: as many
    copies as a block held before are taken for the old ones, in order, and the rest are new.
    Two copies inside one replaced block cannot be told apart any better than that."""
    here, there = collections.defaultdict(list), collections.defaultdict(list)
    for n in after:
        here[in_after(n)].append(n)
    for n in before:
        there[in_before(n)].append(n)
    found = []
    for f, lines in here.items():
        more = len(lines) - len(there.get(f, ()))
        if more > 0:
            picked = []
            for (o1, o2), (n1, n2) in blocks:
                had = sum(1 for n in there.get(f, ()) if o1 <= n <= o2)
                picked += [n for n in lines if n1 <= n <= n2][had:]
            found += ([n for n in lines if n not in picked] + picked)[-more:]
    return sorted(found)[-extra:]


def new_references(repo, base, tip, symbols):
    """The lines of code at tip that name one of the symbols and were not there at base.

    Only files that differ between the two can hold one. A line is compared as its tokens, so
    comments and spacing play no part: a reference is new when tip has more copies of that line
    of code, in that file, than base had. A second caller written exactly like the first is one
    more copy. A line only moved within its file is as many copies as before. The name in a
    function's own declaration is not a reference to it. A name inside a string still counts."""
    if not symbols:
        return []
    words = {s: re.compile(r"(?<!\w)%s(?!\w)" % re.escape(s)) for s in symbols}
    holding = files_naming(repo, tip, symbols)
    refs = []
    for old, new in changed_files(repo, base, tip):
        if new is None or new not in holding:
            continue
        after_text = blob(repo, tip, new)
        shown = after_text.split("\n")
        rows, named = uses(after_text, words)
        before_text = blob(repo, base, old) if old else ""
        rows0, named0 = uses(before_text, words)
        blocks = None
        for s in sorted(named):
            before, after = collections.defaultdict(list), collections.defaultdict(list)
            for n in sorted(named0.get(s, ())):
                before[tuple(rows0[n])].append(n)
            for n in sorted(named[s]):
                after[tuple(rows[n])].append(n)
            for code, lines in after.items():
                extra = len(lines) - len(before.get(code, ()))
                if extra <= 0:
                    continue
                if code in before:
                    if blocks is None:
                        blocks = changed_blocks(repo, base, old, tip, new)
                        in_after, in_before = owner(after_text), owner(before_text)
                    lines = newest(lines, before[code], in_after, in_before, blocks, extra)
                refs += [{"symbol": s, "file": new, "line": n, "text": shown[n - 1].strip()[:150]} for n in lines]
    return sorted(refs, key=lambda r: (r["symbol"], r["file"], r["line"]))


def searchable(names):
    return sorted(n for n in names if n not in STOP and len(n) >= 4
                  and not re.match(r"(Test|Benchmark|Example|Fuzz)", n))


def scan(repo, head, base_branch, max_symbols=30):
    """Compare one pull request head with the base branch. Returns a dict; see flag()."""
    for ref in (head, base_branch):
        if sh(["git", "rev-parse", "--verify", "--quiet", ref + "^{commit}"], cwd=repo, check=False).strip() == "":
            return {"error": "no branch or commit named %s in %s" % (ref, repo)}
    try:
        base = sh(["git", "merge-base", head, base_branch], cwd=repo).strip()
    except RuntimeError:
        return {"error": "no merge-base found (history may be too shallow)"}
    files = [f for f in sh(["git", "diff", "--name-only", base, head], cwd=repo).split("\n") if f]
    pairs = [(o, n) for o, n in changed_files(repo, base, head) if any(p and is_code(p) for p in (o, n))]
    code = sorted({n or o for o, n in pairs})
    paths = sorted({p for pair in pairs for p in pair if p})        # where the base may have touched them
    behind = int(sh(["git", "rev-list", "--count", "%s..%s" % (base, base_branch)], cwd=repo).strip() or 0)
    commits = []
    if paths:
        commits = [x for x in sh(["git", "log", "--format=%h|%cs|%s", "%s..%s" % (base, base_branch), "--"] + paths, cwd=repo).split("\n") if x]
    pr_funcs = funcs_changed(repo, base, head, pairs)
    base_funcs = funcs_changed(repo, base, base_branch, [(o, n) for o, n in changed_files(repo, base, base_branch) if (o or n) in pr_funcs])
    same = sorted("%s:%s" % (f, ".".join(x for x in fn if x)) for f, fns in pr_funcs.items() for fn in fns if fn in base_funcs.get(f, set()))
    names = {name for fns in pr_funcs.values() for _, name in fns}
    symbols = searchable(names)
    refs = new_references(repo, base, base_branch, symbols[:max_symbols])
    return {
        "merge_base": base[:10], "base_ahead": behind, "files": files, "code_files": code,
        "base_commits_same_files": commits, "same_function_edits": same, "symbols": symbols,
        "symbols_skipped": sorted(names - set(symbols)),
        "symbols_not_searched": max(0, len(symbols) - max_symbols),
        "new_refs_code": [r for r in refs if not r["file"].endswith("_test.go")],
        "new_refs_tests": [r for r in refs if r["file"].endswith("_test.go")],
    }


def flag(result):
    """READ: the base changed a function this pull request changes, or added a reference to one.
    unread: drift had nothing it could search, because the pull request changes files but no
    Go source outside tests, or no function in it, or only functions whose names it does not
    search. look: the base touched the same files, or added a reference in a test. quiet: none
    of these."""
    if "error" in result:
        return "error"
    if result["same_function_edits"] or result["new_refs_code"]:
        return "READ"
    if result["files"] and not result["symbols"]:
        return "unread"
    if result["base_commits_same_files"] or result["new_refs_tests"]:
        return "look"
    return "quiet"


def why_unread(result):
    """One clause for an unread pull request: what it changes that drift could not search."""
    count = "%d file%s changed" % (len(result["files"]), "" if len(result["files"]) == 1 else "s")
    if not result["code_files"]:
        return "changes no Go file outside tests (%s); drift reads Go only, so it cannot tell" % count
    if not result["symbols_skipped"]:
        return "changes no function in its Go files (%s); drift searches for functions, so it cannot tell" % count
    return "changes only functions whose names drift does not search (%s); it cannot tell" % ", ".join(result["symbols_skipped"])


def parse_symref(ls_remote_output):
    """The branch named by `git ls-remote --symref URL HEAD`, or None."""
    m = re.search(r"^ref: refs/heads/(\S+)\s+HEAD$", ls_remote_output, re.M)
    return m.group(1) if m else None


NO_REPO = re.compile(r"(?i)repository '[^']*' not found|could not read Username|terminal prompts disabled|Authentication failed")


def not_public(repo_slug, err):
    """One sentence for a repository GitHub will not show without a sign-in, or None."""
    if NO_REPO.search(str(err)):
        return RuntimeError("%s is not a public repository on GitHub; for a private one, clone it and use --local" % repo_slug)
    return None


def default_branch(repo_slug):
    """A public GitHub repository's default branch, read with git (no API, no token)."""
    try:
        out = sh(["git", "ls-remote", "--symref", "https://github.com/%s.git" % repo_slug, "HEAD"], timeout=120)
    except RuntimeError as e:
        raise not_public(repo_slug, e) or e
    b = parse_symref(out)
    if not b:
        raise RuntimeError("could not read the default branch of %s; pass --base" % repo_slug)
    return b


def fetch_pull_requests(cache_dir, repo_slug, numbers, base_branch="main", since=None):
    """Fetch the base branch and pull request heads of a public GitHub repository into a bare copy."""
    d = os.path.join(cache_dir, repo_slug.replace("/", "__") + ".git")
    if not os.path.isdir(d):
        os.makedirs(cache_dir, exist_ok=True)
        sh(["git", "init", "--bare", "-q", d])
        sh(["git", "remote", "add", "origin", "https://github.com/%s.git" % repo_slug], cwd=d)
    specs = ["+refs/heads/%s:refs/remotes/origin/%s" % (base_branch, base_branch)]
    specs += ["+refs/pull/%d/head:refs/pr/%d" % (n, n) for n in numbers]
    depth = ["--shallow-since=%s" % since] if since else []
    try:
        sh(["git", "fetch", "-q", "--no-tags"] + depth + ["origin"] + specs, cwd=d)
    except RuntimeError as e:
        m = re.search(r"couldn't find remote ref refs/(heads|pull)/(\S+)", str(e))
        if m and m.group(1) == "heads":
            raise RuntimeError("%s has no branch %s; pass --base with the branch your pull requests target" % (repo_slug, m.group(2)))
        if m:
            raise RuntimeError("%s has no pull request %s" % (repo_slug, m.group(2).split("/")[0]))
        raise not_public(repo_slug, e) or e
    return d
