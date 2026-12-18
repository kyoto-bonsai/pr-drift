"""Exit statuses, the default branch, and the secret pattern. No network."""
import io, os, sys, unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from prdrift import cli, drift, leaks  # noqa: E402


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli.main(argv)
    return rc, out.getvalue(), err.getvalue()


class ExitStatus(unittest.TestCase):
    def test_a_usage_mistake_is_one_sentence_and_status_2(self):
        rc, _, err = run(["drift", "--repo", "o/r"])
        self.assertEqual(rc, 2)
        self.assertIn("drift needs --repo and at least one --pr", err)
        self.assertNotIn("Traceback", err)

    def test_a_missing_branch_is_one_sentence_and_status_2(self):
        boom = RuntimeError("o/r has no branch main; pass --base with the branch your pull requests target")
        with mock.patch.object(drift, "fetch_pull_requests", side_effect=boom):
            rc, _, err = run(["drift", "--repo", "o/r", "--pr", "1", "--base", "main"])
        self.assertEqual(rc, 2)
        self.assertEqual(err.strip(), "pr-drift: " + str(boom))

    def test_the_base_defaults_to_the_repositorys_default_branch(self):
        with mock.patch.object(drift, "default_branch", return_value="trunk") as db, \
             mock.patch.object(drift, "fetch_pull_requests", return_value="/nowhere") as fp, \
             mock.patch.object(drift, "scan", return_value={"error": "x"}):
            run(["drift", "--repo", "o/r", "--pr", "7"])
        db.assert_called_once_with("o/r")
        self.assertEqual(fp.call_args[0][3], "trunk")

    def test_parse_symref(self):
        self.assertEqual(drift.parse_symref("ref: refs/heads/trunk\tHEAD\n0123abcd\tHEAD\n"), "trunk")
        self.assertIsNone(drift.parse_symref("0123abcd\tHEAD\n"))


class SecretPattern(unittest.TestCase):
    def kinds(self, text):
        return sorted({h["kind"] for h in leaks.scan_text(text)})

    def test_quoted_values_are_caught(self):
        self.assertEqual(self.kinds('password = "' + "hunter2" * 2 + '"'), ["secret_assignment"])
        self.assertEqual(self.kinds("PASSWORD='" + "Tr0ub4dor&3xyz" + "'"), ["secret_assignment"])

    def test_references_and_short_words_are_not(self):
        self.assertEqual(self.kinds('password = "${PASSWORD}"'), [])
        self.assertEqual(self.kinds('token: "<your token>"'), [])
        self.assertEqual(self.kinds("the password = short"), [])

    def test_names_inside_longer_names_and_json_keys(self):
        v = "Zq8" * 6
        for text in ('client_secret = "%s"' % v, 'GITHUB_TOKEN=%s' % v, '"api_key": "%s"' % v, 'db.password := "%s"' % v):
            self.assertEqual(self.kinds(text), ["secret_assignment"], text)

    def test_what_the_readme_says_is_not_caught(self):
        self.assertEqual(self.kinds('key="abcdefgh"'), [])
        self.assertEqual(self.kinds('password="two words"'), [])
        self.assertEqual(self.kinds("token=abcdefgh.ijklmnop"), [])

    def test_web_tokens_and_more_private_addresses(self):
        jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXZhbHVl"
        self.assertEqual(self.kinds("Authorization: Bearer " + jwt), ["json_web_token"])
        self.assertEqual(self.kinds("the box at 100.101.102.103"), ["private_ipv4"])
        self.assertEqual(self.kinds("a public 100.128.0.1 and 100.63.0.1"), [])
        self.assertEqual(self.kinds("peer fd12:3456:789a::1 is up"), ["private_ipv6"])
        self.assertEqual(self.kinds("public 2001:db8::1 and a word like feed:beef"), [])

    def test_short_hits_show_one_character(self):
        self.assertEqual(leaks.mask("abcdefgh"), "a*******")
        self.assertEqual(leaks.mask("abcdefghijklmnopqr"), "ab" + "*" * 14 + "qr")


if __name__ == "__main__":
    unittest.main()


class WordListAndRepositoryErrors(unittest.TestCase):
    """From the second clean test: an error names the file or the repository."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.target = os.path.join(self.dir.name, "patch.diff")
        with open(self.target, "w", encoding="utf-8") as f:
            f.write("hello\n")

    def config(self, text):
        p = os.path.join(self.dir.name, "words.json")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return p

    def test_a_missing_word_list_names_the_file(self):
        missing = os.path.join(self.dir.name, "nope.json")
        rc, _, err = run(["leaks", "--config", missing, self.target])
        self.assertEqual(rc, 2)
        self.assertIn("--config %s could not be read" % missing, err)

    def test_a_malformed_word_list_names_the_file(self):
        p = self.config("{literals: []}")
        rc, _, err = run(["leaks", "--config", p, self.target])
        self.assertEqual(rc, 2)
        self.assertIn("--config %s is not valid JSON" % p, err)
        self.assertNotIn("Traceback", err)

    def test_a_word_list_of_the_wrong_shape_is_status_2(self):
        p = self.config('{"literals": 5}')
        rc, _, err = run(["leaks", "--config", p, self.target])
        self.assertEqual(rc, 2)
        self.assertIn('"literals" must be a list of strings', err)
        self.assertNotIn("Traceback", err)

    def test_a_fault_in_the_tool_is_status_2_not_1(self):
        with mock.patch.object(leaks, "scan_text", side_effect=TypeError("boom")):
            rc, _, err = run(["leaks", self.target])
        self.assertEqual(rc, 2)
        self.assertIn("unexpected TypeError", err)

    def test_a_pattern_that_does_not_compile_is_named(self):
        p = self.config('{"regexes": ["abc("]}')
        rc, _, err = run(["leaks", "--config", p, self.target])
        self.assertEqual(rc, 2)
        self.assertIn("'abc(' does not compile", err)

    def test_a_repository_that_is_not_public_is_said_plainly(self):
        git_text = RuntimeError("git ls-remote ... -> rc 128: remote: Repository not found.\n"
                               "fatal: repository 'https://github.com/o/r.git/' not found")
        with mock.patch.object(drift, "sh", side_effect=git_text):
            with self.assertRaises(RuntimeError) as c:
                drift.default_branch("o/r")
        self.assertEqual(str(c.exception),
                         "o/r is not a public repository on GitHub; for a private one, clone it and use --local")

    def test_other_git_failures_keep_their_own_words(self):
        other = RuntimeError("git ls-remote ... -> rc 128: fatal: unable to access: Could not resolve host")
        with mock.patch.object(drift, "sh", side_effect=other):
            with self.assertRaises(RuntimeError) as c:
                drift.default_branch("o/r")
        self.assertIs(c.exception, other)
