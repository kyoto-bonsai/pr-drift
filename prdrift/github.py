"""A small reader for GitHub's REST API, standard library only.

Set GITHUB_TOKEN for a higher rate limit (5,000 requests an hour instead of 60).
The token is sent only to api.github.com, never on a redirect to another host,
and never printed.
"""
import json, os, urllib.parse, urllib.request

API = "https://api.github.com"
API_HOST = "api.github.com"


class KeepTokenOnGitHub(urllib.request.HTTPRedirectHandler):
    """Follow a redirect, and carry the token only when it leads back to https://api.github.com.

    The token is an unredirected header, so urllib's own handler never copies it
    to a redirect; this puts it back only for GitHub's API host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        auth = req.unredirected_hdrs.get("Authorization")
        to = urllib.parse.urlsplit(newurl)
        if new is not None and auth and to.scheme == "https" and to.hostname == API_HOST:
            new.add_unredirected_header("Authorization", auth)
        return new


class GitHub:
    def __init__(self, token=None, opener=None):
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        self.opener = opener or urllib.request.build_opener(KeepTokenOnGitHub).open
        self.calls = 0
        self.incomplete = []  # lists that may hold more than was read

    def get(self, path, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "X-GitHub-Api-Version": "2022-11-28",
                                                   "User-Agent": "pr-drift"})
        if self.token:
            req.add_unredirected_header("Authorization", "Bearer " + self.token)
        self.calls += 1
        with self.opener(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    def pages(self, path, params=None, key=None, limit=1000, cap=None):
        """Every item of a paged list (or of response[key], for search results and wrapped lists),
        up to `limit`. `cap` is the most the endpoint itself will ever return. A list that may
        hold more than was read is noted in self.incomplete, so the caller can say so."""
        out, page, more = [], 1, False
        while True:
            p = dict(params or {}, per_page=100, page=page)
            data = self.get(path, p)
            items = data.get(key, []) if key else data
            out += items
            if key and data.get("incomplete_results"):
                more = True
            if len(items) < 100:
                break
            if len(out) >= limit:
                more = True
                break
            page += 1
        if cap and len(out) >= cap:
            more = True
        if more:
            self.incomplete.append("%s (read %d)" % (path, min(len(out), limit)))
        return out[:limit]


def is_bot(user):
    user = user or {}
    return user.get("type") == "Bot" or str(user.get("login", "")).endswith("[bot]")
