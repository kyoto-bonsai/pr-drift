"""The three GitHub readers, against canned API answers. No network."""
import os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from prdrift import checks, credit, owed  # noqa: E402


class Fake:
    """Answers GitHub API paths from a dict; records each path asked for."""
    def __init__(self, routes):
        self.routes, self.asked = routes, []

    def get(self, path, params=None):
        key = path + ("?" + params["q"] if params and "q" in params else "")
        self.asked.append(key)
        if key not in self.routes:
            raise KeyError(key)
        return self.routes[key]

    def pages(self, path, params=None, key=None, limit=1000):
        data = self.get(path, params)
        return data.get(key, []) if key else data


def user(login, bot=False):
    return {"login": login, "type": "Bot" if bot else "User"}


class Owed(unittest.TestCase):
    def setUp(self):
        q = "/search/issues?is:open author:me repo:o/r"
        self.gh = Fake({
            q: {"items": [
                {"number": 1, "title": "answered", "user": user("me"), "created_at": "2026-01-01T00:00:00Z", "html_url": "u1"},
                {"number": 2, "title": "they asked", "user": user("me"), "created_at": "2026-01-01T00:00:00Z", "html_url": "u2", "pull_request": {}},
                {"number": 3, "title": "only a bot and an approval", "user": user("me"), "created_at": "2026-01-01T00:00:00Z", "html_url": "u3", "pull_request": {}},
            ]},
            "/repos/o/r/issues/1/comments": [{"created_at": "2026-01-02T00:00:00Z", "user": user("ann")},
                                             {"created_at": "2026-01-03T00:00:00Z", "user": user("me")}],
            "/repos/o/r/issues/2/comments": [{"created_at": "2026-01-02T00:00:00Z", "user": user("me")}],
            "/repos/o/r/pulls/2/reviews": [{"submitted_at": "2026-01-04T00:00:00Z", "user": user("bob"), "state": "CHANGES_REQUESTED", "body": ""}],
            "/repos/o/r/pulls/2/comments": [{"created_at": "2026-01-04T00:00:01Z", "user": user("bob")}],
            "/repos/o/r/issues/3/comments": [{"created_at": "2026-01-05T00:00:00Z", "user": user("ci[bot]", bot=True)}],
            "/repos/o/r/pulls/3/reviews": [{"submitted_at": "2026-01-05T00:00:00Z", "user": user("bob"), "state": "APPROVED", "body": ""}],
            "/repos/o/r/pulls/3/comments": [],
        })

    def test_only_items_where_a_person_spoke_after_you(self):
        rows = owed.scan(self.gh, "me", ["o/r"])
        self.assertEqual([r["number"] for r in rows], [2])
        self.assertEqual((rows[0]["last_by"], rows[0]["unanswered"]), ("bob", 2))

    def test_an_item_you_never_spoke_on_counts_from_its_opening(self):
        item = {"number": 9, "title": "t", "user": user("ann"), "created_at": "2026-01-01T00:00:00Z", "html_url": "u"}
        self.assertIsNotNone(owed.owed_on(item, "me", [("2026-01-02T00:00:00Z", "ann", "comment")]))


class Checks(unittest.TestCase):
    def gh(self, runs, statuses=(), required=("build", "lint")):
        return Fake({
            "/repos/o/r/pulls/5": {"head": {"sha": "abc123def456"}, "base": {"ref": "main"}},
            "/repos/o/r/branches/main": {"protected": True, "protection": {"required_status_checks": {
                "checks": [{"context": n} for n in required], "contexts": []}}},
            "/repos/o/r/commits/abc123def456/check-runs": {"check_runs": list(runs)},
            "/repos/o/r/commits/abc123def456/status": {"statuses": list(statuses)},
        })

    def run_(self, name, status="completed", conclusion="success", t="2026-01-01T00:00:00Z"):
        return {"name": name, "status": status, "conclusion": conclusion, "started_at": t}

    def test_green_when_every_required_check_passed(self):
        r = checks.scan(self.gh([self.run_("build"), self.run_("lint", conclusion="skipped"), self.run_("extra", conclusion="failure")]), "o/r", 5)
        self.assertEqual(checks.verdict(r), "green")
        self.assertEqual(r["failing_not_required"], ["extra"])

    def test_the_newest_run_of_a_name_wins(self):
        runs = [self.run_("build", conclusion="failure", t="2026-01-01T00:00:00Z"), self.run_("build", t="2026-01-02T00:00:00Z"), self.run_("lint")]
        self.assertEqual(checks.verdict(checks.scan(self.gh(runs), "o/r", 5)), "green")

    def test_red_waiting_and_missing(self):
        self.assertEqual(checks.verdict(checks.scan(self.gh([self.run_("build", conclusion="failure"), self.run_("lint")]), "o/r", 5)), "red")
        self.assertEqual(checks.verdict(checks.scan(self.gh([self.run_("build", status="in_progress", conclusion=None), self.run_("lint")]), "o/r", 5)), "waiting")
        r = checks.scan(self.gh([self.run_("build")]), "o/r", 5)
        self.assertEqual(([x["state"] for x in r["required"]], checks.verdict(r)), (["success", "missing"], "waiting"))

    def test_a_commit_status_counts_as_a_check(self):
        r = checks.scan(self.gh([self.run_("build")], [{"context": "lint", "state": "error"}]), "o/r", 5)
        self.assertEqual(checks.verdict(r), "red")

    def test_no_visible_requirement_is_unknown_not_green(self):
        self.assertEqual(checks.verdict(checks.scan(self.gh([self.run_("build")], required=()), "o/r", 5)), "unknown")


class Credit(unittest.TestCase):
    def gh(self, commit, parents=1, own=()):
        return Fake({
            "/users/me": {"login": "me", "id": 42, "name": "Pat Example"},
            "/search/issues?is:pr is:merged author:me repo:o/r": {"items": [{"number": 7}]},
            "/repos/o/r/pulls/7": {"title": "t", "merge_commit_sha": "fff000", "base": {"ref": "main"},
                                   "merged_at": "2026-01-01T00:00:00Z", "merged_by": {"login": "maint"}},
            "/repos/o/r/commits/fff000": dict(commit, parents=[{}] * parents),
            "/repos/o/r/pulls/7/commits": list(own),
            "/repos/o/r/compare/main...fff000": {"status": "behind"},
        })

    def commit(self, login, message):
        return {"author": {"login": login} if login else None, "commit": {"message": message, "author": {"name": "x"}}}

    def test_author_of_the_squash_commit(self):
        self.assertEqual(credit.scan(self.gh(self.commit("me", "fix")), "me", "o/r")[0]["credit"], "author")

    def test_co_author_by_noreply_address_or_name(self):
        c = self.commit("maint", "fix\n\nCo-authored-by: someone <42+me@users.noreply.github.com>")
        self.assertEqual(credit.scan(self.gh(c), "me", "o/r")[0]["credit"], "co-author")
        c = self.commit("maint", "fix\n\nCo-authored-by: Pat Example <pat@example.com>")
        self.assertEqual(credit.scan(self.gh(c), "me", "o/r")[0]["credit"], "co-author")

    def test_landed_without_your_name(self):
        rows = credit.scan(self.gh(self.commit("maint", "fix, thanks to a report")), "me", "o/r")
        self.assertEqual((rows[0]["credit"], rows[0]["on_base"]), ("none", True))

    def test_a_merge_commit_reads_your_own_commits(self):
        rows = credit.scan(self.gh(self.commit("maint", "Merge pull request #7"), parents=2, own=[self.commit("me", "fix")]), "me", "o/r")
        self.assertEqual(rows[0]["credit"], "author")


if __name__ == "__main__":
    unittest.main()
