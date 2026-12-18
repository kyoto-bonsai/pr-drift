"""Required checks: which checks the base branch requires, and where your pull request stands on each.

The required checks come from the two places GitHub keeps them: classic branch
protection (the branch endpoint) and rulesets (the branch rules endpoint).
Each name is matched to the check runs and commit statuses of that name on the
pull request's head commit. A name reported both ways must pass both ways, as
GitHub requires.

green means every required check this reader can see has passed. A project can
also stop a merge in ways these two endpoints do not show, so green is not a
promise that the pull request can merge.
"""
import urllib.error

PASS = {"success", "neutral", "skipped"}


def required(gh, repo, branch):
    """(sorted required names, protected?) from branch protection and rulesets together."""
    b = gh.get("/repos/%s/branches/%s" % (repo, branch))
    rsc = (b.get("protection") or {}).get("required_status_checks") or {}
    names = [c["context"] for c in rsc.get("checks", [])] + list(rsc.get("contexts", []))
    try:
        rules = gh.pages("/repos/%s/rules/branches/%s" % (repo, branch))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        rules = []
    for rule in rules:
        if rule.get("type") == "required_status_checks":
            names += [c["context"] for c in (rule.get("parameters") or {}).get("required_status_checks", [])]
    return sorted(set(names)), bool(b.get("protected")) or bool(rules)


def worst(states):
    """One state for a name reported more than once: a failure beats pending, pending beats a pass."""
    bad = [s for s in states if s not in PASS and s != "pending"]
    if bad:
        return bad[0]
    if "pending" in states:
        return "pending"
    return states[0]


def head_results(gh, repo, sha):
    """name -> (state, url) on one commit: the newest check run of each name and the
    commit status of each name, combined so that both must pass."""
    newest = {}
    runs = gh.pages("/repos/%s/commits/%s/check-runs" % (repo, sha), key="check_runs")
    for r in sorted(runs, key=lambda r: r.get("started_at") or ""):
        state = r["conclusion"] if r["status"] == "completed" else "pending"
        newest[r["name"]] = (state or "pending", r.get("html_url", ""))
    found = {name: [v] for name, v in newest.items()}
    # The combined status holds the latest status of each name; it is paged like any list.
    for s in gh.pages("/repos/%s/commits/%s/status" % (repo, sha), key="statuses"):
        state = {"success": "success", "pending": "pending"}.get(s["state"], "failure")
        found.setdefault(s["context"], []).append((state, s.get("target_url") or ""))
    out = {}
    for name, vs in found.items():
        state = worst([st for st, _ in vs])
        out[name] = (state, next(u for st, u in vs if st == state))
    return out


def scan(gh, repo, number):
    pr = gh.get("/repos/%s/pulls/%d" % (repo, number))
    sha, base = pr["head"]["sha"], pr["base"]["ref"]
    names, protected = required(gh, repo, base)
    res = head_results(gh, repo, sha)
    req = []
    for n in names:
        state = res.get(n, ("missing", ""))[0]
        req.append({"name": n, "state": state, "passes": state in PASS})
    other_failing = sorted(n for n, (s, _) in res.items() if n not in names and s not in PASS and s != "pending")
    return {"pr": number, "head": sha[:10], "base": base, "base_protected": protected,
            "required": req, "required_known": bool(names),
            "failing_not_required": other_failing,
            "pending": sorted(n for n, (s, _) in res.items() if s == "pending")}


def verdict(r):
    """green: every required check this reader can see passed. red: one failed.
    waiting: one has not finished or not reported. unknown: the branch lists no
    required checks that this reader can see."""
    if not r["required_known"]:
        return "unknown"
    states = [x["state"] for x in r["required"]]
    if any(s not in PASS and s not in ("pending", "missing") for s in states):
        return "red"
    if any(s in ("pending", "missing") for s in states):
        return "waiting"
    return "green"
