"""Required checks: which checks the base branch requires, and where your pull request stands on each.

The required checks come from the two places GitHub keeps them: classic branch
protection (the branch endpoint) and rulesets (the branch rules endpoint). A
requirement is a name, and sometimes the GitHub App it must come from.

Each requirement is matched to the check runs and commit statuses of that name
on the pull request's head commit, and every result it is matched to must pass:
- a requirement that names an app reads only that app's newest check run;
- one that names no app reads the newest check run of each app that sent one;
- "newest" is by start time; when several from one app share the newest start
  time, the worst of them counts, so the answer does not depend on their order;
- a commit status of the name is read too, as GitHub requires a name reported
  both ways to pass both ways. A status does not say which app sent it, so when
  a requirement names an app and passes only on a status, it is not confirmed.

green means every required check this reader can see has passed. A project can
also stop a merge in ways these two endpoints do not show, so green is not a
promise that the pull request can merge.
"""
import urllib.error

PASS = {"success", "neutral", "skipped"}


def app_of(value):
    """The app a requirement must come from, or None for any source (GitHub writes null or -1)."""
    return value if isinstance(value, int) and value > 0 else None


def required(gh, repo, branch):
    """(sorted [(name, app id or None)], protected?) from branch protection and rulesets together."""
    b = gh.get("/repos/%s/branches/%s" % (repo, branch))
    rsc = (b.get("protection") or {}).get("required_status_checks") or {}
    reqs = {(c["context"], app_of(c.get("app_id"))) for c in rsc.get("checks", [])}
    # "contexts" is the older list of the same names; it adds a name only when "checks" lacks it.
    reqs |= {(n, None) for n in rsc.get("contexts", []) if n not in {name for name, _ in reqs}}
    try:
        rules = gh.pages("/repos/%s/rules/branches/%s" % (repo, branch))
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        rules = []
    for rule in rules:
        if rule.get("type") == "required_status_checks":
            for c in (rule.get("parameters") or {}).get("required_status_checks", []):
                reqs.add((c["context"], app_of(c.get("integration_id"))))
    return sorted(reqs, key=lambda r: (r[0], r[1] or 0)), bool(b.get("protected")) or bool(rules)


def worst(states):
    """One state for several results: a failure beats pending, pending beats a pass."""
    bad = [s for s in states if s not in PASS and s != "pending"]
    if bad:
        return bad[0]
    if "pending" in states:
        return "pending"
    return states[0]


def head_results(gh, repo, sha):
    """({name: {app id: (state, url)}} for the newest check run of each name from each app,
    {name: (state, url)} for the commit status of each name)."""
    newest = {}  # (name, app id) -> (start time, [(state, url)]) for the runs that share the newest start
    for r in gh.pages("/repos/%s/commits/%s/check-runs" % (repo, sha), key="check_runs"):
        state = (r["conclusion"] if r["status"] == "completed" else "pending") or "pending"
        key, at = (r["name"], (r.get("app") or {}).get("id")), r.get("started_at") or ""
        if key not in newest or at > newest[key][0]:
            newest[key] = (at, [])
        if at == newest[key][0]:
            newest[key][1].append((state, r.get("html_url", "")))
    runs = {}
    for (name, app), (_, tied) in newest.items():
        state = worst([st for st, _ in tied])
        runs.setdefault(name, {})[app] = (state, next(url for st, url in tied if st == state))
    statuses = {}
    # The combined status holds the latest status of each name; it is paged like any list.
    for s in gh.pages("/repos/%s/commits/%s/status" % (repo, sha), key="statuses"):
        state = {"success": "success", "pending": "pending"}.get(s["state"], "failure")
        statuses[s["context"]] = (state, s.get("target_url") or "")
    return runs, statuses


def judge(name, app, runs, statuses):
    """(state, confirmed) for one requirement. state is 'missing' when nothing it reads reported."""
    by_app = runs.get(name, {})
    results = list(by_app.values()) if app is None else ([by_app[app]] if app in by_app else [])
    if name in statuses:
        results.append(statuses[name])
    if not results:
        return "missing", True
    state = worst([st for st, _ in results])
    confirmed = app is None or app in by_app
    return state, confirmed


def scan(gh, repo, number):
    pr = gh.get("/repos/%s/pulls/%d" % (repo, number))
    sha, base = pr["head"]["sha"], pr["base"]["ref"]
    reqs, protected = required(gh, repo, base)
    runs, statuses = head_results(gh, repo, sha)
    req = []
    for name, app in reqs:
        state, confirmed = judge(name, app, runs, statuses)
        row = {"name": name, "state": state, "passes": state in PASS and confirmed}
        if app is not None:
            row["app"] = app
        if state in PASS and not confirmed:
            row["unconfirmed"] = "passed only as a commit status, which does not say which app sent it"
        req.append(row)
    names = {name for name, _ in reqs}
    any_app = {name for name, app in reqs if app is None}
    pinned = set(reqs)
    every = {name: [st for st, _ in by_app.values()] for name, by_app in runs.items()}
    for name, (st, _) in statuses.items():
        every.setdefault(name, []).append(st)
    # A failing result that no requirement reads: a name that is not required, or a run of a
    # required name from an app that requirement does not name.
    loose = {n for n, sts in every.items() if n not in names and worst(sts) not in PASS and worst(sts) != "pending"}
    for name, by_app in runs.items():
        if name in names and name not in any_app:
            loose |= {"%s (app %s)" % (name, app if app is not None else "unknown")
                      for app, (st, _) in by_app.items()
                      if (name, app) not in pinned and st not in PASS and st != "pending"}
    return {"pr": number, "head": sha[:10], "base": base, "base_protected": protected,
            "required": req, "required_known": bool(reqs),
            "failing_not_required": sorted(loose),
            "pending": sorted(n for n, sts in every.items() if "pending" in sts)}


def verdict(r):
    """red: a required check failed. waiting: one has not finished or not reported.
    unknown: the branch lists no required check this reader can see, or one that names
    an app passed only on a commit status. green: every required check it can see passed."""
    if not r["required_known"]:
        return "unknown"
    states = [x["state"] for x in r["required"]]
    if any(s not in PASS and s not in ("pending", "missing") for s in states):
        return "red"
    if any(s in ("pending", "missing") for s in states):
        return "waiting"
    if any("unconfirmed" in x for x in r["required"]):
        return "unknown"
    return "green"
