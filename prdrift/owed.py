"""Replies owed: open issues and pull requests where someone else spoke last.

For each open item you opened (and, with --commented, each one you commented on),
it reads the comments, the reviews and the review comments, leaves out bots, and
lists the open items where a person other than you has written since you last did.
"""
from .github import is_bot


def events(gh, repo, number, is_pr):
    """(time, login, kind) for each thing a person wrote, oldest first.

    Comments and inline review comments count one each. A review counts when it
    has words of its own, or when it asks for changes and has no inline comments
    (a bare change request still asks something of you). The empty wrapper of a
    review whose inline comments are counted is not counted again, and a bare
    approval asks nothing, so neither counts."""
    ev = [(c["created_at"], c["user"]["login"], "comment")
          for c in gh.pages("/repos/%s/issues/%d/comments" % (repo, number)) if not is_bot(c.get("user"))]
    if is_pr:
        inline = [c for c in gh.pages("/repos/%s/pulls/%d/comments" % (repo, number)) if not is_bot(c.get("user"))]
        has_inline = {c["pull_request_review_id"] for c in inline if c.get("pull_request_review_id")}
        for r in gh.pages("/repos/%s/pulls/%d/reviews" % (repo, number)):
            if not r.get("submitted_at") or is_bot(r.get("user")):
                continue
            words = (r.get("body") or "").strip()
            bare_change_request = r["state"] == "CHANGES_REQUESTED" and r.get("id") not in has_inline
            if words or bare_change_request:
                ev.append((r["submitted_at"], r["user"]["login"], "review " + r["state"].lower()))
        ev += [(c["created_at"], c["user"]["login"], "review comment") for c in inline]
    return sorted(ev)


def owed_on(item, user, ev):
    """None if nothing is owed, else what is owed: who spoke last and how many have spoken since you."""
    mine = [t for t, who, _ in ev if who.lower() == user.lower()]
    last_mine = max(mine) if mine else (item["created_at"] if item["user"]["login"].lower() == user.lower() else "")
    since = [(t, who, kind) for t, who, kind in ev if who.lower() != user.lower() and t > last_mine]
    if not since:
        return None
    t, who, kind = since[-1]
    return {"number": item["number"], "kind": "pull request" if "pull_request" in item else "issue",
            "title": item["title"], "url": item["html_url"], "your_last": last_mine or None,
            "last_by": who, "last_kind": kind, "last_at": t, "unanswered": len(since)}


def scan(gh, user, repos, commented=False):
    rows = []
    for repo in repos:
        seen = {}
        queries = ["is:open author:%s repo:%s" % (user, repo)]
        if commented:
            queries.append("is:open commenter:%s repo:%s" % (user, repo))
        for q in queries:
            for it in gh.pages("/search/issues", {"q": q}, key="items"):
                seen[it["number"]] = it
        for n in sorted(seen):
            it = seen[n]
            o = owed_on(it, user, events(gh, repo, n, "pull_request" in it))
            if o:
                o["repo"] = repo
                rows.append(o)
    return sorted(rows, key=lambda r: r["last_at"])
