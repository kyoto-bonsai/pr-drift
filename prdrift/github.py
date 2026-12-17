"""A small reader for GitHub's REST API, standard library only.

Set GITHUB_TOKEN for a higher rate limit (5,000 requests an hour instead of 60).
The token is sent only to api.github.com and never printed.
"""
import json, os, urllib.parse, urllib.request

API = "https://api.github.com"


class GitHub:
    def __init__(self, token=None, opener=None):
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        self.opener = opener or urllib.request.urlopen
        self.calls = 0

    def get(self, path, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                   "X-GitHub-Api-Version": "2022-11-28",
                                                   "User-Agent": "pr-drift"})
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        self.calls += 1
        with self.opener(req, timeout=60) as r:
            return json.loads(r.read().decode("utf-8"))

    def pages(self, path, params=None, key=None, limit=1000):
        """Every item of a paged list (or of response[key] for search results)."""
        out, page = [], 1
        while len(out) < limit:
            p = dict(params or {}, per_page=100, page=page)
            data = self.get(path, p)
            items = data.get(key, []) if key else data
            out += items
            if len(items) < 100:
                break
            page += 1
        return out[:limit]


def is_bot(user):
    user = user or {}
    return user.get("type") == "Bot" or str(user.get("login", "")).endswith("[bot]")
