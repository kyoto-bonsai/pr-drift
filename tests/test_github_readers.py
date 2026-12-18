"""The three GitHub readers, against canned API answers. No network."""
import os, sys, unittest, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from prdrift import checks, credit, owed  # noqa: E402
from prdrift.github import GitHub  # noqa: E402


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

    def pages(self, path, params=None, key=None, limit=1000, cap=None):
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
            "/repos/o/r/pulls/2/reviews": [{"id": 77, "submitted_at": "2026-01-04T00:00:00Z", "user": user("bob"), "state": "CHANGES_REQUESTED", "body": ""}],
            "/repos/o/r/pulls/2/comments": [{"created_at": "2026-01-04T00:00:01Z", "user": user("bob"), "pull_request_review_id": 77}],
            "/repos/o/r/issues/3/comments": [{"created_at": "2026-01-05T00:00:00Z", "user": user("ci[bot]", bot=True)}],
            "/repos/o/r/pulls/3/reviews": [{"submitted_at": "2026-01-05T00:00:00Z", "user": user("bob"), "state": "APPROVED", "body": ""}],
            "/repos/o/r/pulls/3/comments": [],
        })

    def test_only_items_where_a_person_spoke_after_you(self):
        rows = owed.scan(self.gh, "me", ["o/r"])
        self.assertEqual([r["number"] for r in rows], [2])
        # One review with one inline comment and no words of its own: one thing written, not two.
        self.assertEqual((rows[0]["last_by"], rows[0]["unanswered"], rows[0]["last_kind"]), ("bob", 1, "review comment"))

    def test_a_bare_change_request_still_counts(self):
        gh = Fake({"/repos/o/r/issues/4/comments": [],
                   "/repos/o/r/pulls/4/reviews": [{"id": 78, "submitted_at": "2026-01-04T00:00:00Z", "user": user("bob"),
                                                   "state": "CHANGES_REQUESTED", "body": ""}],
                   "/repos/o/r/pulls/4/comments": []})
        self.assertEqual(owed.events(gh, "o/r", 4, True), [("2026-01-04T00:00:00Z", "bob", "review changes_requested")])

    def test_an_item_you_never_spoke_on_counts_from_its_opening(self):
        item = {"number": 9, "title": "t", "user": user("ann"), "created_at": "2026-01-01T00:00:00Z", "html_url": "u"}
        self.assertIsNotNone(owed.owed_on(item, "me", [("2026-01-02T00:00:00Z", "ann", "comment")]))


class Checks(unittest.TestCase):
    def gh(self, runs, statuses=(), required=("build", "lint"), rules=()):
        return Fake({
            "/repos/o/r/rules/branches/main": list(rules),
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

    def test_a_name_reported_both_ways_must_pass_both_ways(self):
        bad = {"context": "build", "state": "failure"}
        r = checks.scan(self.gh([self.run_("build"), self.run_("lint")], [bad]), "o/r", 5)
        self.assertEqual(([x["state"] for x in r["required"]], checks.verdict(r)), (["failure", "success"], "red"))

    def test_a_requirement_that_names_an_app_reads_only_that_app(self):
        rule = {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": "build", "integration_id": 17}]}}
        runs = [dict(self.run_("build", conclusion="failure"), app={"id": 17}),
                dict(self.run_("build", t="2026-01-02T00:00:00Z"), app={"id": 99})]
        r = checks.scan(self.gh(runs, required=(), rules=[rule]), "o/r", 5)
        self.assertEqual((r["required"], checks.verdict(r)),
                         ([{"name": "build", "state": "failure", "passes": False, "app": 17}], "red"))
        runs[0]["conclusion"] = "success"
        self.assertEqual(checks.verdict(checks.scan(self.gh(runs, required=(), rules=[rule]), "o/r", 5)), "green")

    def test_a_failing_run_from_an_app_the_requirement_does_not_name_is_listed_apart(self):
        rule = {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": "build", "integration_id": 17}]}}
        runs = [dict(self.run_("build"), app={"id": 17}), dict(self.run_("build", conclusion="failure"), app={"id": 99}),
                self.run_("nightly", conclusion="failure")]
        r = checks.scan(self.gh(runs, required=(), rules=[rule]), "o/r", 5)
        self.assertEqual((checks.verdict(r), r["failing_not_required"]), ("green", ["build (app 99)", "nightly"]))

    def test_runs_that_start_at_the_same_second_do_not_depend_on_their_order(self):
        rule = {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": "build", "integration_id": 17}]}}
        ok = dict(self.run_("build"), app={"id": 17}, id=1)
        failed = dict(ok, id=2, conclusion="failure")
        for runs in ([ok, failed], [failed, ok]):
            self.assertEqual(checks.verdict(checks.scan(self.gh(runs, required=(), rules=[rule]), "o/r", 5)), "red")
        later = dict(ok, id=3, started_at="2026-01-02T00:00:00Z")
        for runs in ([ok, failed, later], [later, failed, ok]):
            self.assertEqual(checks.verdict(checks.scan(self.gh(runs, required=(), rules=[rule]), "o/r", 5)), "green")

    def test_a_requirement_with_no_app_reads_every_app(self):
        runs = [dict(self.run_("build", conclusion="failure"), app={"id": 17}),
                dict(self.run_("build", t="2026-01-02T00:00:00Z"), app={"id": 99}), self.run_("lint")]
        self.assertEqual(checks.verdict(checks.scan(self.gh(runs), "o/r", 5)), "red")

    def test_an_app_requirement_met_only_by_a_status_is_unknown(self):
        rule = {"type": "required_status_checks", "parameters": {
            "required_status_checks": [{"context": "build", "integration_id": 17}]}}
        r = checks.scan(self.gh([], [{"context": "build", "state": "success"}], required=(), rules=[rule]), "o/r", 5)
        self.assertEqual(checks.verdict(r), "unknown")
        self.assertIn("unconfirmed", r["required"][0])

    def test_branch_protection_app_ids_and_the_older_contexts_list(self):
        gh = self.gh([])
        gh.routes["/repos/o/r/branches/main"] = {"protected": True, "protection": {"required_status_checks": {
            "checks": [{"context": "build", "app_id": 17}, {"context": "lint", "app_id": None}],
            "contexts": ["build", "lint", "docs"]}}}
        self.assertEqual(checks.required(gh, "o/r", "main"), ([("build", 17), ("docs", None), ("lint", None)], True))

    def test_a_ruleset_requirement_is_read_too(self):
        rule = {"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "docs"}]}}
        r = checks.scan(self.gh([self.run_("build"), self.run_("lint")], rules=[rule]), "o/r", 5)
        self.assertEqual(([x["name"] for x in r["required"]], checks.verdict(r)), (["build", "docs", "lint"], "waiting"))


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

    def test_an_address_at_another_domain_is_not_you(self):
        c = {"commit": {"message": "Co-authored-by: Other <me@example.org>"}}
        self.assertIsNone(credit.credited_in(c, "me", {"me", "pat example"}, 42))
        c = {"commit": {"message": "Co-authored-by: Other <me@users.noreply.github.com>"}}
        self.assertEqual(credit.credited_in(c, "me", {"me", "pat example"}, 42), "co-author")

    def test_a_noreply_address_counts_only_with_your_number_or_your_login(self):
        def who(local):
            c = {"commit": {"message": "Co-authored-by: Other <%s@users.noreply.github.com>" % local}}
            return credit.credited_in(c, "me", {"me"}, 42)
        self.assertEqual([who(x) for x in ("42+me", "42+old-login", "me")], ["co-author"] * 3)
        self.assertEqual([who(x) for x in ("99+me", "other+me", "me+42", "other", "42+", "42+a+b")], [None] * 6)

    def test_landed_without_your_name(self):
        rows = credit.scan(self.gh(self.commit("maint", "fix, thanks to a report")), "me", "o/r")
        self.assertEqual((rows[0]["credit"], rows[0]["on_base"]), ("none", True))

    def test_a_merge_commit_reads_your_own_commits(self):
        rows = credit.scan(self.gh(self.commit("maint", "Merge pull request #7"), parents=2, own=[self.commit("me", "fix")]), "me", "o/r")
        self.assertEqual(rows[0]["credit"], "author")


class Client(unittest.TestCase):
    def request(self, token="t0-dummy"):
        seen = []
        def opener(req, timeout):
            seen.append(req)
            raise RuntimeError("stop")
        gh = GitHub(token, opener)
        with self.assertRaises(RuntimeError):
            gh.get("/x")
        return seen[0]

    def test_the_token_is_never_carried_to_another_host(self):
        req = self.request()
        handler = urllib.request.HTTPRedirectHandler()
        self.assertFalse(handler.redirect_request(req, None, 302, "", {}, "https://example.invalid/").has_header("Authorization"))
        from prdrift.github import KeepTokenOnGitHub
        ours = KeepTokenOnGitHub()
        self.assertFalse(ours.redirect_request(req, None, 302, "", {}, "https://example.invalid/").has_header("Authorization"))
        self.assertTrue(ours.redirect_request(req, None, 301, "", {}, "https://api.github.com/repositories/1").has_header("Authorization"))

    def test_a_token_with_a_character_no_token_has_is_refused_unshown(self):
        from prdrift.github import BadToken
        with self.assertRaises(BadToken) as c:
            GitHub("dummy value-1234")
        self.assertNotIn("dummy", str(c.exception))
        with self.assertRaises(BadToken) as c:
            GitHub("ab12")
        self.assertIn("too short", str(c.exception))
        self.assertEqual(GitHub("  dummy-value\n").token, "dummy-value")

    def test_a_short_page_against_a_larger_total_is_noted(self):
        gh = GitHub("")
        gh.get = lambda path, p: {"total_count": 2, "incomplete_results": False, "items": []}
        self.assertEqual(gh.pages("/search/issues", key="items"), [])
        self.assertEqual(gh.incomplete, ["/search/issues (read 0)"])

    def test_a_list_cut_short_is_noted(self):
        gh = GitHub("")
        gh.get = lambda path, p: [0] * 100
        self.assertEqual(len(gh.pages("/long")), 1000)
        self.assertEqual(gh.incomplete, ["/long (read 1000)"])
        gh.incomplete = []
        gh.get = lambda path, p: [0] * (100 if p["page"] < 3 else 50)
        self.assertEqual(len(gh.pages("/commits", cap=250)), 250)
        self.assertEqual(gh.incomplete, ["/commits (read 250)"])
        gh.incomplete = []
        gh.get = lambda path, p: [0] * 7
        gh.pages("/short")
        self.assertEqual(gh.incomplete, [])


if __name__ == "__main__":
    unittest.main()
