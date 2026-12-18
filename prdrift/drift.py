"""Find pull requests that still merge cleanly but may have changed in meaning.

Git reports a conflict only when it cannot combine the two sides' changes. It
says nothing when the base branch has added a new caller of a function your
pull request rewrites, in a file the pull request does not touch: there is
nothing for it to combine. This module looks for that, with git alone and no model.

Go source only, for now: function names are read from diff hunk headers. A pull
request that changes files but no Go file outside tests is flagged "unread",
never "quiet". A flag is a place to read, not a verdict.
"""
import collections, os, re, subprocess

# Names too common to search for: every hit would be noise.
STOP = {
    "String", "Error", "Run", "New", "Close", "Name", "init", "main", "Get", "Set", "Len", "Less", "Swap",
    "Open", "Read", "Write", "Start", "Stop", "Type", "Validate", "Reset", "Add", "Load", "Save", "List",
    "Init", "Status", "Update", "Create", "Delete", "Find", "Parse", "Format", "Check", "Apply", "Execute",
    "Unwrap", "Commit",
}
FUNC_IN_HUNK = re.compile(r"@@.*?@@\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)")
FUNC_ADDED = re.compile(r"\+func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)")


def sh(args, cwd=None, check=True, timeout=3600):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")  # never wait on a password prompt
    r = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True, timeout=timeout, env=env)
    if check and r.returncode != 0:
        raise RuntimeError("%s -> rc %d: %s" % (" ".join(args)[:160], r.returncode, r.stderr[-300:]))
    return r.stdout


def is_code(path):
    return path.endswith(".go") and not path.endswith("_test.go")


def funcs_in_diff(diff_text):
    """file -> names of functions a unified diff (made with -U0) changes or adds."""
    res = collections.defaultdict(set)
    cur = None
    for line in diff_text.split("\n"):
        if line.startswith("+++ "):
            cur = line[6:] if line.startswith("+++ b/") else None
            continue
        if not cur or not is_code(cur):
            continue
        m = FUNC_IN_HUNK.search(line) if line.startswith("@@") else (FUNC_ADDED.match(line) if line.startswith("+func") else None)
        if m:
            res[cur].add(m.group(1))
    return res


def funcs_changed(repo, a, b, files=None):
    out = sh(["git", "diff", "-U0", "--no-color", a, b, "--"] + (files if files else ["*.go"]), cwd=repo, check=False)
    return funcs_in_diff(out)


def grep(repo, rev, symbol):
    r = subprocess.run(["git", "grep", "-n", "-w", "-F", symbol, rev, "--", "*.go"], cwd=repo,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    out = []
    for line in r.stdout.split("\n"):
        parts = line.split(":", 3)
        if len(parts) == 4:
            out.append((parts[1], parts[2], parts[3].strip()))
    return out


ADDED = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.M)


def added_lines(repo, a, b, path):
    """The line numbers, in b's copy of path, that git's diff from a to b marks as added."""
    out = sh(["git", "diff", "-U0", "--no-color", a, b, "--", path], cwd=repo, check=False)
    nums = set()
    for m in ADDED.finditer(out):
        start, count = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
        nums.update(range(start, start + count))
    return nums


def new_references(repo, base, tip, symbol):
    """Lines at tip that name symbol and were not there at base, as (file, line number, text).

    A line counts as new when tip has more copies of it, in that file, than base had: a second
    caller written exactly like the first is one more copy. Which copies are the new ones is
    read from git's diff (the added lines first). A line only moved within its file is as many
    copies as before, and is not new. Comment lines and the function's own definition are left out."""
    before = collections.Counter((p, c) for p, _, c in grep(repo, base, symbol))
    after = collections.defaultdict(list)
    for p, ln, c in grep(repo, tip, symbol):
        after[(p, c)].append(int(ln))
    definition = re.compile(r"func\s+(\([^)]*\)\s*)?" + re.escape(symbol) + r"\b")
    added, out = {}, []
    for (p, c), lines in after.items():
        extra = len(lines) - before[(p, c)]
        if extra <= 0 or c.startswith(("//", "*", "/*")) or definition.match(c):
            continue
        if before[(p, c)]:
            if p not in added:
                added[p] = added_lines(repo, base, tip, p)
            lines = sorted(lines, key=lambda n: (n not in added[p], n))
        out += [(p, n, c) for n in lines[:extra]]
    return sorted(out)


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
    code = [f for f in files if is_code(f)]
    behind = int(sh(["git", "rev-list", "--count", "%s..%s" % (base, base_branch)], cwd=repo).strip() or 0)
    commits = []
    if code:
        commits = [x for x in sh(["git", "log", "--format=%h|%cs|%s", "%s..%s" % (base, base_branch), "--"] + code, cwd=repo).split("\n") if x]
    pr_funcs = funcs_changed(repo, base, head)
    base_funcs = funcs_changed(repo, base, base_branch, code) if code else {}
    same = sorted("%s:%s" % (f, n) for f, names in pr_funcs.items() for n in names if n in base_funcs.get(f, set()))
    symbols = searchable({n for names in pr_funcs.values() for n in names})
    refs = []
    for s in symbols[:max_symbols]:
        refs += [{"symbol": s, "file": p, "line": ln, "text": c[:150]}
                 for p, ln, c in new_references(repo, base, base_branch, s)]
    return {
        "merge_base": base[:10], "base_ahead": behind, "files": files, "code_files": code,
        "base_commits_same_files": commits, "same_function_edits": same, "symbols": symbols,
        "symbols_not_searched": max(0, len(symbols) - max_symbols),
        "new_refs_code": [r for r in refs if not r["file"].endswith("_test.go")],
        "new_refs_tests": [r for r in refs if r["file"].endswith("_test.go")],
    }


def flag(result):
    """READ: the base changed a function this pull request changes, or added a reference to one.
    look: the base touched the same files, or added a reference in a test. quiet: neither.
    unread: the pull request changes files, none of them Go source outside tests."""
    if "error" in result:
        return "error"
    if result["files"] and not result["code_files"]:
        return "unread"
    if result["same_function_edits"] or result["new_refs_code"]:
        return "READ"
    if result["base_commits_same_files"] or result["new_refs_tests"]:
        return "look"
    return "quiet"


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
