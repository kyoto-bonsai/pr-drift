"""Find pull requests that still merge cleanly but may have changed in meaning.

Git reports a conflict only when it cannot combine the two sides' changes. It
says nothing when the base branch has added a new caller of a function your
pull request rewrites, in a file the pull request does not touch: there is
nothing for it to combine. This module looks for that, with git alone and no model.

Go source only, for now. The functions are the ones a file declares with `func`
at its top level. Code is compared as Go's tokens (gosrc.py), so comments,
spacing and line breaks never make a change or a reference.
A pull request in which no function can be searched is flagged "unread", never
"quiet". A flag is a place to read, not a verdict.
"""
import bisect, collections, hashlib, os, re, subprocess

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
    tokens. Comments, spacing and line breaks are not in it, so two versions of a function are
    the same code exactly when these are equal. A list, because a file may declare `init` more
    than once."""
    toks = gosrc.tokens(text)
    out = collections.defaultdict(list)
    for name, receiver, first, last in gosrc.spans(toks):
        out[(receiver, name)].append(gosrc.code(toks[first:last + 1]))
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


Use = collections.namedtuple("Use", "symbol line row statement owner")


def uses(text, words):
    """A Use for each place in one Go file that names one of the symbols, in code or inside a
    string: the symbol, the line, the code on that line (row), a digest of the code of the
    statement it stands in, and the (receiver type, name) of the function it is in, or None.

    Code is tokens, so comments and spacing are not in it. A statement here runs from one `;`
    to the next inside one pair of braces, where `;` is also the semicolon Go adds at the end
    of a line, and it holds whole any `{ }` written inside it: a call that is handed a function
    or a list is one statement with all of that. The semicolon before the `)` that closes a
    group (`var ( ... )`) ends nothing, since it is there only when the `)` has a line of its
    own. So a statement is the same code however it is laid out on lines (gosrc.code). A function declaration's signature is not a use of anything: its own
    name, and a result type that happens to share the name, are not calls. Its body counts, on
    the same line or not."""
    toks = gosrc.tokens(text)
    declared = {i for first, _, stop, _ in gosrc.signatures(toks) for i in range(first, stop)}
    spans = gosrc.spans(toks)
    starts = [first for _, _, first, _ in spans]
    rows, hits = collections.defaultdict(list), []
    level, bounds = [[0, None]], []     # per open brace: where its open statement begins, and that statement's number

    def end(i):
        first, number = level[-1]
        if number is not None:
            bounds[number] = (first, i)
        level[-1] = [i + 1, None]

    def statement():
        if level[-1][1] is None:
            level[-1][1] = len(bounds)
            bounds.append(None)
        return level[-1][1]

    for i, (line, t) in enumerate(toks):
        if t in gosrc.SEMICOLONS:
            if i + 1 == len(toks) or toks[i + 1][1] != ")":     # before `)` Go lets it be left out: it ends nothing
                end(i)
        elif t == "{":
            level.append([i + 1, None])
        elif t == "}":
            end(i)
            if len(level) > 1:
                level.pop()
        if t[0] in "\"'`":
            for k, piece in enumerate(t.split("\n")):
                rows[line + k].append(piece)
                for s, word in words.items():
                    if i not in declared and s in piece and word.search(piece):
                        hits.append((s, line + k, statement(), i))
        elif t != gosrc.AUTO:
            rows[line].append(gosrc.spelled(t))      # a number as gofmt spells it, as in the statement's code
            if t in words and i not in declared:
                hits.append((t, line, statement(), i))
    while level:
        end(len(toks))
        level.pop()
    digests, found = {}, []
    for s, line, number, i in hits:
        if number not in digests:
            first, last = bounds[number]
            code = "\0".join(gosrc.code(toks[first:last]))
            digests[number] = hashlib.sha256(code.encode("utf-8", "backslashreplace")).digest()
        k = bisect.bisect_right(starts, i) - 1
        inside = (spans[k][1], spans[k][0]) if k >= 0 and i <= spans[k][3] else None
        found.append(Use(s, line, tuple(rows[line]), digests[number], inside))
    return found


def unpaired(after, before, changed):
    """The uses in after that have no use of their own in before to pair with: the new ones.

    Two uses pair when they hold the same code on their line, or the same code in their
    statement. The first lets a statement grow elsewhere (a field added to a literal, a
    statement added under a `case`) without its old call looking new; the second lets code be
    laid out again (a one-line function opened up, a comment set inside a call) without that.
    As many pairs are made as can be, so the number left over is exact. Pairs are sought first
    inside one function and then across the file, and uses on lines git's diff leaves alone
    come first: when one of several copies is new, the one named is in the function, and on
    the lines, that gained it."""
    by_row, by_statement = collections.defaultdict(list), collections.defaultdict(list)
    for j, u in enumerate(before):
        by_row[u.row].append(j)
        by_statement[u.statement].append(j)
    taken, placed = {}, set()                       # taken: position in before -> position in after

    def place(i, seen, same):
        u = after[i]
        options = [j for j in dict.fromkeys(by_statement.get(u.statement, []) + by_row.get(u.row, []))
                   if not same or before[j].owner == u.owner]
        for j in options:
            if j not in taken:
                taken[j] = i
                return True
        for j in options:
            if j not in seen:
                seen.add(j)
                if place(taken[j], seen, same):
                    taken[j] = i
                    return True
        return False

    for same in (True, False):
        for i in sorted(range(len(after)), key=lambda i: (changed(after[i].line), i)):
            if i not in placed:
                try:
                    if place(i, set(), same):
                        placed.add(i)
                except RecursionError:              # a chain too long to follow: say it is new
                    pass
    return [u for i, u in enumerate(after) if i not in placed]


def new_references(repo, base, tip, symbols):
    """The lines of code at tip that name one of the symbols and were not there at base.

    Only files that differ between the two can hold one. A reference is new when the file at
    base has no reference of its own to pair it with: one on a line holding the same code, or
    in a statement holding the same code (see unpaired). Code is compared as tokens, so
    comments, spacing and line breaks play no part. A second caller written exactly like the
    first is new; a line only moved within its file is not. The name in a function's own
    declaration is not a reference to it. A name inside a string still counts."""
    if not symbols:
        return []
    words = {s: re.compile(r"(?<!\w)%s(?!\w)" % re.escape(s)) for s in symbols}
    holding = files_naming(repo, tip, symbols)
    refs = []
    for old, new in changed_files(repo, base, tip):
        if new is None or new not in holding:
            continue
        after_text = blob(repo, tip, new)
        after = uses(after_text, words)
        if not after:
            continue
        before = uses(blob(repo, base, old), words) if old else []
        blocks = changed_blocks(repo, base, old, tip, new) if before else []
        shown = after_text.split("\n")
        fresh = set()
        for s in {u.symbol for u in after}:
            left = unpaired([u for u in after if u.symbol == s], [u for u in before if u.symbol == s],
                            lambda n: any(n1 <= n <= n2 for _, (n1, n2) in blocks))
            fresh |= {(s, u.line) for u in left}
        refs += [{"symbol": s, "file": new, "line": n, "text": shown[n - 1].strip()[:150]} for s, n in fresh]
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
