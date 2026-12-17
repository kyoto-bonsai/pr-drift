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

    def test_short_hits_show_one_character(self):
        self.assertEqual(leaks.mask("abcdefgh"), "a*******")
        self.assertEqual(leaks.mask("abcdefghijklmnopqr"), "ab" + "*" * 14 + "qr")


if __name__ == "__main__":
    unittest.main()
