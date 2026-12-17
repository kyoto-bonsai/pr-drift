"""Required checks: which checks the base branch requires, and where your pull request stands on each.

The base branch's required checks come from GitHub's branch endpoint, which
gathers both rulesets and classic branch protection. Each one is matched by
name to the check runs and commit statuses on the pull request's head commit.
"""

PASS = {"success", "neutral", "skipped"}


def required(gh, repo, branch):
    b = gh.get("/repos/%s/branches/%s" % (repo, branch))
    rsc = (b.get("protection") or {}).get("required_status_checks") or {}
    names = [c["context"] for c in rsc.get("checks", [])] + list(rsc.get("contexts", []))
    return sorted(set(names)), bool(b.get("protected"))


def head_results(gh, repo, sha):
    """name -> (state, url) for the newest check run or status of each name on one commit."""
    out = {}
    runs = gh.pages("/repos/%s/commits/%s/check-runs" % (repo, sha), key="check_runs")
    for r in sorted(runs, key=lambda r: r.get("started_at") or ""):
        state = r["conclusion"] if r["status"] == "completed" else "pending"
        out[r["name"]] = (state or "pending", r.get("html_url", ""))
    st = gh.get("/repos/%s/commits/%s/status" % (repo, sha))
    for s in st.get("statuses", []):
        if s["context"] not in out:
            state = {"success": "success", "pending": "pending"}.get(s["state"], "failure")
            out[s["context"]] = (state, s.get("target_url") or "")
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
    """green: every required check passed. red: one failed. waiting: one has not finished or not reported.
    unknown: the branch lists no required checks that this reader can see."""
    if not r["required_known"]:
        return "unknown"
    states = [x["state"] for x in r["required"]]
    if any(s not in PASS and s not in ("pending", "missing") for s in states):
        return "red"
    if any(s in ("pending", "missing") for s in states):
        return "waiting"
    return "green"
