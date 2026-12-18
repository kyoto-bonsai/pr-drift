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
        self.assertEqual(self.kinds('"api key": "abcdefgh"'), [])
        for placeholder in ('"$1234567"', '"<your key>"', '"{{ token }}"', '"%1234567"'):
            self.assertEqual(self.kinds("password=" + placeholder), [], placeholder)

    def test_an_unquoted_value_is_read_up_to_its_first_other_character(self):
        self.assertEqual(self.kinds("token=abcdefgh.ijklmnop"), [])
        self.assertEqual(self.kinds("token=abcdefghijklmnop.more"), ["secret_assignment"])
        # ":=" is one sign: the "=" is never counted into the value
        self.assertEqual(self.kinds("token:=abcdefghijklmno"), [])
        self.assertEqual(self.kinds("token:=abcdefghijklmnop"), ["secret_assignment"])

    def test_forms_a_review_found_missing(self):
        self.assertEqual(self.kinds('{"client.secret.value":"abcdefgh"}'), ["secret_assignment"])
        self.assertEqual(self.kinds("fd00:1:2:3:4:5:192.0.2.1"), ["private_ipv6"])
        self.assertEqual(self.kinds("the peer is fd12:3456:789a::1."), ["private_ipv6"])
        # known and left: a quoted value ends at the next quote, even one after a backslash
        self.assertEqual(self.kinds('{"password":"abc\\"defgh"}'), [])

    def test_each_built_in_pattern_the_readme_lists(self):
        cases = {
            "-----BEGIN OPENSSH PRIVATE KEY-----": "private_key",
            "ghp_" + "a1" * 15: "github_token",
            "github_pat_" + "a1_" * 14: "github_token",
            "AKIA" + "ABCD1234EFGH5678": "aws_access_key",
            "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl": "json_web_token",
            'api-key => "abcdefgh"': "secret_assignment",
            'accesskey: "abcdefgh"': "secret_assignment",
            "see /Users/ann/notes": "home_path",
            "see /home/ann.b/notes": "home_path",
            "C:\\Users\\First Last\\notes": "windows_home_path",
            "d:\\users\\ann\\notes": "windows_home_path",
            "at 172.20.1.2": "private_ipv4",
            "at 192.168.0.9": "private_ipv4",
            "at fd00:0:1:2:3:4:5::": "private_ipv6",
            "write to ann@corp.invalid": "email_address",
        }
        for text, kind in cases.items():
            self.assertEqual(self.kinds(text), [kind], text)
        for text in ("no-reply@corp.invalid", "noreply@corp.invalid", "42+me@users.noreply.github.com",
                     "ann@example.net", "fe80::1", "at 10:42 fd00:12 later"):
            self.assertEqual(self.kinds(text), [], text)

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

    def test_the_token_never_reaches_standard_error(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy-value\n"}), \
             mock.patch("http.client.HTTPSConnection.connect", side_effect=RuntimeError("offline Bearer dummy-value")):
            rc, _, err = run(["checks", "--repo", "o/r", "--pr", "5"])
        self.assertEqual(rc, 2)
        self.assertNotIn("dummy", err)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy value"}):
            rc, _, err = run(["checks", "--repo", "o/r", "--pr", "5"])
        self.assertEqual(rc, 2)
        self.assertIn("GITHUB_TOKEN holds a character no GitHub token has", err)
        self.assertNotIn("dummy", err)

    def test_the_token_is_taken_out_of_argument_errors_and_before_a_line_is_cut(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy-value"}), \
             redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as c:
            cli.main(["checks", "--repo", "o/r", "--pr", "dummy-value"])
        self.assertEqual(c.exception.code, 2)
        self.assertIn("invalid int value: '[hidden]'", err.getvalue())
        self.assertNotIn("dummy", err.getvalue())
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "dummy-value"}), \
             mock.patch("http.client.HTTPSConnection.connect", side_effect=RuntimeError("x" * 295 + "dummy-value")):
            rc, _, err = run(["checks", "--repo", "o/r", "--pr", "5"])
        self.assertEqual(rc, 2)
        self.assertNotIn("dummy", err)
        self.assertNotIn("dumm", err[-12:])

    def test_a_negative_cap_and_a_missing_command_are_usage_errors(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as c:
            cli.main(["drift", "--local", ".", "--head", "main", "--max-symbols", "-1"])
        self.assertEqual((c.exception.code, out.getvalue()), (2, ""))
        self.assertIn("must be 0 or more", err.getvalue())
        rc, out, err = run([])
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("name a command", err)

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
