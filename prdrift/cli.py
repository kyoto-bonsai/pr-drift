"""pr-drift: checks to run before you send, or re-send, a pull request, and while it is open.

  pr-drift drift --repo OWNER/NAME --pr 123 [--pr 456] [--base BRANCH] [--since 2026-01-01]
  pr-drift drift --local PATH --head REF [--base main]
  pr-drift leaks [--config my-private-words.json] FILE [FILE ...]   (or - for standard input)
  pr-drift owed --user LOGIN --repo OWNER/NAME [--repo ...] [--commented]
  pr-drift checks --repo OWNER/NAME --pr 123 [--pr 456]
  pr-drift credit --user LOGIN --repo OWNER/NAME [--since 2026-01-01]

owed, checks and credit read GitHub's API; set GITHUB_TOKEN for a higher rate limit.
From a clone, with nothing installed, python3 -m prdrift takes the same arguments.
Exit status: 0 nothing to look at, 1 something to look at (including a list GitHub
cut short), 2 the tool could not run, with one sentence on standard error.
"""
import argparse, json, os, re, subprocess, sys, urllib.error
from . import __version__, checks, credit, drift, leaks, owed
from .github import TOKEN_MIN, GitHub

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pr-drift")


class UsageError(Exception):
    pass


def redact(msg):
    """Take the token out of any message, whatever printed it: the value in GITHUB_TOKEN,
    with and without spaces around it, and the word that follows Bearer. A value
    shorter than GitHub.TOKEN_MIN is refused before use, so it is left in place."""
    raw = os.environ.get("GITHUB_TOKEN", "")
    for v in sorted({raw, raw.strip()}, key=len, reverse=True):
        if len(v.strip()) >= TOKEN_MIN:
            msg = msg.replace(v, "[hidden]")
    return re.sub(r"(?i)\bbearer\s+\S+", "Bearer [hidden]", msg)


def say(msg, limit=None):
    """One line on standard error, with the token taken out first and the line cut after."""
    msg = redact(msg)
    sys.stderr.write("pr-drift: %s\n" % (msg[:limit] if limit else msg))


class Parser(argparse.ArgumentParser):
    """argparse, with the token taken out of everything it prints: usage, help and errors
    (an error repeats the argument it refused, which could be a token typed by mistake)."""

    def _print_message(self, message, file=None):
        if message:
            (file or sys.stderr).write(redact(message))


def plural(n, one, many=None):
    return "%d %s" % (n, one if n == 1 else (many or one + "s"))


def count(text):
    n = int(text)
    if n < 0:
        raise argparse.ArgumentTypeError("must be 0 or more, not %d" % n)
    return n


def cmd_drift(a):
    rows = []
    if a.local:
        if not a.head:
            raise UsageError("drift --local needs --head")
        rows.append((a.head, drift.scan(a.local, a.head, a.base or "main", a.max_symbols)))
    else:
        if not a.repo or not a.pr:
            raise UsageError("drift needs --repo and at least one --pr, or --local and --head")
        a.base = a.base or drift.default_branch(a.repo)
        repo = drift.fetch_pull_requests(a.cache, a.repo, a.pr, a.base, a.since)
        for n in sorted(a.pr):
            rows.append(("#%d" % n, drift.scan(repo, "refs/pr/%d" % n, "refs/remotes/origin/%s" % a.base, a.max_symbols)))
    for k, r in rows:
        if drift.flag(r) == "error":
            say("%s: %s" % (k, r["error"]))
    if a.json:
        json.dump([{"pr": k, "flag": drift.flag(r), **r} for k, r in rows], sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        for k, r in rows:
            if drift.flag(r) == "error":
                continue
            f = drift.flag(r)
            if f == "unread":
                print("%-8s %-5s %s" % (k, f, drift.why_unread(r)))
                continue
            print("%-8s %-5s base is %s ahead; %s; %s in code, %d in tests"
                  % (k, f, plural(r["base_ahead"], "commit"), plural(len(r["same_function_edits"]), "same-function edit"),
                     plural(len(r["new_refs_code"]), "new reference"), len(r["new_refs_tests"])))
            for x in r["same_function_edits"]:
                print("           the base also changed  %s" % x)
            for x in r["new_refs_code"][:25]:
                print("           the base now calls     %s  at %s:%d  | %s" % (x["symbol"], x["file"], x["line"], x["text"]))
            if r["symbols_skipped"]:
                print("           not searched, the name being too common or too short: %s" % ", ".join(r["symbols_skipped"]))
            if r["symbols_not_searched"]:
                print("           %s not searched (raise --max-symbols)" % plural(r["symbols_not_searched"], "changed function was", "changed functions were"))
    flags = [drift.flag(r) for _, r in rows]
    return 2 if "error" in flags else 1 if "READ" in flags or "unread" in flags else 0


def cmd_leaks(a):
    extra = leaks.load_config(a.config) if a.config else []
    hits = []
    for path in a.files:
        if path == "-":
            hits += leaks.scan_text(sys.stdin.read(), extra, "<stdin>")
        else:
            with open(path, encoding="utf-8", errors="replace") as f:
                hits += leaks.scan_text(f.read(), extra, path)
    if a.json:
        json.dump(hits, sys.stdout, indent=2); sys.stdout.write("\n")
    else:
        for h in hits:
            print("%s:%d  %s  %s" % (h["file"], h["line"], h["kind"], h["match"]))
        print("%d hit(s) in %d file(s)%s" % (len(hits), len(a.files), "" if a.config else "; no private word list was given, so only the built-in patterns were tried"))
    return 1 if hits else 0


def cmd_owed(a, gh):
    rows = owed.scan(gh, a.user, a.repo, a.commented)
    if a.json:
        json.dump(rows, sys.stdout, indent=2); sys.stdout.write("\n")
    else:
        for r in rows:
            print("%s#%-6d %-12s %s since you; last: %s (%s) at %s" % (r["repo"], r["number"], r["kind"], r["unanswered"],
                  r["last_by"], r["last_kind"], r["last_at"]))
            print("           %s" % r["title"][:100])
        print("%d item(s) where someone else spoke last" % len(rows))
    return 1 if rows else 0


def cmd_checks(a, gh):
    out, worst = [], 0
    for n in a.pr:
        r = checks.scan(gh, a.repo, n); r["verdict"] = checks.verdict(r); out.append(r)
        worst = max(worst, {"green": 0, "waiting": 0, "unknown": 0, "red": 1}[r["verdict"]])
    if a.json:
        json.dump(out, sys.stdout, indent=2); sys.stdout.write("\n")
    else:
        for r in out:
            print("#%-6d %-7s head %s on %s; %d required" % (r["pr"], r["verdict"], r["head"], r["base"], len(r["required"])))
            for x in r["required"]:
                if "unconfirmed" in x:
                    print("           required  %-9s %s (app %d): %s" % ("unsure", x["name"], x["app"], x["unconfirmed"]))
                elif not x["passes"]:
                    print("           required  %-9s %s" % (x["state"], x["name"]))
            if not r["required_known"]:
                print("           the base branch lists no required checks this reader can see")
            for n in r["failing_not_required"]:
                print("           failing, not required: %s" % n)
    return worst


def cmd_credit(a, gh):
    rows = credit.scan(gh, a.user, a.repo, a.since)
    if a.json:
        json.dump(rows, sys.stdout, indent=2); sys.stdout.write("\n")
    else:
        for r in rows:
            print("#%-6d %-9s %s  merged %s by %s; %s%s" % (r["pr"], r["credit"], r["commit"], (r["merged_at"] or "")[:10], r["merged_by"],
                  r["note"], "" if r.get("on_base", True) else "; NOT in the base branch"))
        print("%d merged; %d without your name" % (len(rows), sum(1 for r in rows if r["credit"] == "none")))
    return 1 if any(r["credit"] == "none" or not r.get("on_base", True) for r in rows) else 0


def main(argv=None):
    ap = Parser(prog="pr-drift", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version="pr-drift %s" % __version__)
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("drift", help="has the base branch changed what this pull request means?")
    d.add_argument("--repo", help="a public GitHub repository, OWNER/NAME")
    d.add_argument("--pr", type=int, action="append", help="a pull request number; repeat for more")
    d.add_argument("--local", help="a clone on disk, in place of --repo")
    d.add_argument("--head", help="with --local: the branch or commit to compare")
    d.add_argument("--base", help="the base branch (default: the repository's default branch; main with --local)")
    d.add_argument("--since", help="with --repo: fetch history from this date on (YYYY-MM-DD), not all of it")
    d.add_argument("--cache", default=CACHE, help="where --repo keeps its copy of the history (default: %(default)s)")
    d.add_argument("--max-symbols", type=count, default=30, help="how many changed functions to search for (default: %(default)s)")
    d.add_argument("--json", action="store_true", help="print the full result as JSON")
    l = sub.add_parser("leaks", help="does this text hold something that should not be sent?")
    l.add_argument("--config"); l.add_argument("--json", action="store_true"); l.add_argument("files", nargs="+")
    o = sub.add_parser("owed", help="open issues and pull requests where someone else spoke last")
    o.add_argument("--user", required=True); o.add_argument("--repo", action="append", required=True)
    o.add_argument("--commented", action="store_true", help="also items you commented on but did not open")
    o.add_argument("--json", action="store_true")
    c = sub.add_parser("checks", help="the base branch's required checks, and where a pull request stands on each")
    c.add_argument("--repo", required=True); c.add_argument("--pr", type=int, action="append", required=True)
    c.add_argument("--json", action="store_true")
    k = sub.add_parser("credit", help="is your name on your merged work in the base branch?")
    k.add_argument("--user", required=True); k.add_argument("--repo", required=True); k.add_argument("--since")
    k.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "drift":
            return cmd_drift(a)
        if a.cmd == "leaks":
            return cmd_leaks(a)
        if a.cmd in ("owed", "checks", "credit"):
            gh = GitHub()
            rc = {"owed": cmd_owed, "checks": cmd_checks, "credit": cmd_credit}[a.cmd](a, gh)
            for what in gh.incomplete:
                say("this may be incomplete: GitHub may hold more than was read of %s" % what)
            return max(rc, 1) if gh.incomplete else rc
    except UsageError as e:
        say(str(e))
        return 2
    except urllib.error.HTTPError as e:
        say("GitHub answered %d for %s%s" % (e.code, e.url.split("?")[0],
            "; set GITHUB_TOKEN or wait for the hourly limit" if e.code in (403, 429) else ""))
        return 2
    except (RuntimeError, OSError, urllib.error.URLError, subprocess.TimeoutExpired, ValueError) as e:
        say((str(e).strip().splitlines() or [type(e).__name__])[-1], limit=300)
        return 2
    except Exception as e:  # anything else is a fault in this tool, still status 2, never 1
        say("unexpected %s; this is a fault in pr-drift, please report it (%s)" % (type(e).__name__, str(e)), limit=300)
        return 2
    ap.print_usage(sys.stderr)
    say("name a command: drift, leaks, owed, checks or credit")
    return 2


if __name__ == "__main__":
    sys.exit(main())
