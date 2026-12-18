"""Credit: is your name on the merged work, in the base branch's history?

For each merged pull request you opened, it reads the commit the merge left on
the base branch. A squash or rebase commit credits you if you are its author or
a Co-authored-by line names you. A merge commit keeps your own commits, so it
reads those. It then checks that the commit is in the base branch.

A Co-authored-by line names you if its name is your login or your profile name,
or if its address is your GitHub no-reply address:
- ID+LOGIN@users.noreply.github.com, when ID is your account's number and a
  login follows the + (any login: the number decides, so an address made before
  you renamed your account still counts; nothing, or text with another +, is no login);
- LOGIN@users.noreply.github.com, the older form, when LOGIN is your login.
Any other address never counts: me@example.org is not GitHub's user "me", and
99+me@users.noreply.github.com is not "me" unless 99 is "me"'s number.
"""
import re

TRAILER = re.compile(r"(?im)^co-authored-by:\s*(.+?)\s*<([^>]+)>\s*$")
NOREPLY = "@users.noreply.github.com"
# The pull request commits endpoint returns at most this many commits.
PR_COMMITS_CAP = 250


def names_for(gh, user):
    u = gh.get("/users/%s" % user)
    names = {user.lower()}
    if u.get("name"):
        names.add(u["name"].lower())
    return names, u.get("id")


def credited_in(commit, user, names, uid):
    """'author', 'co-author' or None for one commit object from the REST API."""
    if ((commit.get("author") or {}).get("login") or "").lower() == user.lower():
        return "author"
    for name, email in TRAILER.findall(commit["commit"]["message"]):
        if name.strip().lower() in names:
            return "co-author"
        e = email.strip().lower()
        if e.endswith(NOREPLY):
            number, plus, login = e[:-len(NOREPLY)].partition("+")
            if plus and uid and number == str(uid) and login and "+" not in login:
                return "co-author"
            if not plus and number == user.lower():
                return "co-author"
    return None


def on_base(gh, repo, base, sha):
    c = gh.get("/repos/%s/compare/%s...%s" % (repo, base, sha))
    return c.get("status") in ("identical", "behind")


def scan(gh, user, repo, since=None):
    names, uid = names_for(gh, user)
    q = "is:pr is:merged author:%s repo:%s" % (user, repo) + (" merged:>=%s" % since if since else "")
    rows = []
    for it in gh.pages("/search/issues", {"q": q}, key="items"):
        pr = gh.get("/repos/%s/pulls/%d" % (repo, it["number"]))
        sha, base = pr.get("merge_commit_sha"), pr["base"]["ref"]
        row = {"pr": it["number"], "title": pr["title"], "merged_at": pr["merged_at"],
               "merged_by": (pr.get("merged_by") or {}).get("login"), "commit": (sha or "")[:10]}
        if not sha:
            row.update(credit="unknown", note="GitHub gives no merge commit")
            rows.append(row); continue
        c = gh.get("/repos/%s/commits/%s" % (repo, sha))
        if len(c.get("parents", [])) > 1:
            own = gh.pages("/repos/%s/pulls/%d/commits" % (repo, it["number"]), cap=PR_COMMITS_CAP)
            who = [credited_in(x, user, names, uid) for x in own]
            row["credit"] = "author" if "author" in who else ("co-author" if "co-author" in who else "none")
            row["note"] = "merge commit; read your %d commit%s" % (len(own), "" if len(own) == 1 else "s")
        else:
            row["credit"] = credited_in(c, user, names, uid) or "none"
            row["note"] = "squash or rebase commit by %s" % ((c.get("author") or {}).get("login") or c["commit"]["author"]["name"])
        row["on_base"] = on_base(gh, repo, base, sha)
        rows.append(row)
    return sorted(rows, key=lambda r: r["merged_at"] or "")
