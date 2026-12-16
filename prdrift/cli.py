"""pr-drift: two checks to run before you send, or re-send, a pull request.

  python3 -m prdrift drift --repo OWNER/NAME --pr 123 [--pr 456] [--base main] [--since 2026-01-01]
  python3 -m prdrift drift --local PATH --head REF [--base main]
  python3 -m prdrift leaks [--config my-private-words.json] FILE [FILE ...]   (or - for standard input)
"""
import argparse, json, os, sys
from . import drift, leaks

CACHE = os.path.join(os.path.expanduser("~"), ".cache", "pr-drift")


def cmd_drift(a):
    rows = []
    if a.local:
        rows.append((a.head, drift.scan(a.local, a.head, a.base, a.max_symbols)))
    else:
        if not a.repo or not a.pr:
            raise SystemExit("drift needs --repo and at least one --pr, or --local and --head")
        repo = drift.fetch_pull_requests(a.cache, a.repo, a.pr, a.base, a.since)
        for n in sorted(a.pr):
            rows.append(("#%d" % n, drift.scan(repo, "refs/pr/%d" % n, "refs/remotes/origin/%s" % a.base, a.max_symbols)))
    if a.json:
        json.dump([{"pr": k, "flag": drift.flag(r), **r} for k, r in rows], sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        for k, r in rows:
            f = drift.flag(r)
            if f == "error":
                print("%-8s error  %s" % (k, r["error"])); continue
            print("%-8s %-5s base is %d commits ahead; %d same-function edits; %d new references in code, %d in tests"
                  % (k, f, r["base_ahead"], len(r["same_function_edits"]), len(r["new_refs_code"]), len(r["new_refs_tests"])))
            for x in r["same_function_edits"]:
                print("           the base also changed  %s" % x)
            for x in r["new_refs_code"][:25]:
                print("           the base now calls     %s  at %s:%d  | %s" % (x["symbol"], x["file"], x["line"], x["text"]))
            if r["symbols_not_searched"]:
                print("           %d changed functions were not searched (raise --max-symbols)" % r["symbols_not_searched"])
    return 1 if any(drift.flag(r) in ("READ", "error") for _, r in rows) else 0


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
        print("%d hit(s) in %d file(s)%s" % (len(hits), len(a.files), "" if a.config else "; no private word list was given, so only generic patterns were tried"))
    return 1 if hits else 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="pr-drift", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("drift", help="has the base branch changed what this pull request means?")
    d.add_argument("--repo"); d.add_argument("--pr", type=int, action="append")
    d.add_argument("--local"); d.add_argument("--head")
    d.add_argument("--base", default="main"); d.add_argument("--since")
    d.add_argument("--cache", default=CACHE); d.add_argument("--max-symbols", type=int, default=30)
    d.add_argument("--json", action="store_true")
    l = sub.add_parser("leaks", help="does this text hold something that should not be sent?")
    l.add_argument("--config"); l.add_argument("--json", action="store_true"); l.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    if a.cmd == "drift":
        return cmd_drift(a)
    if a.cmd == "leaks":
        return cmd_leaks(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
