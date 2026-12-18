"""Run with: python3 -m unittest discover -s tests

The drift tests build a small git repository in a temporary folder. No network.
"""
import contextlib, io, json, os, shutil, stat, subprocess, sys, tempfile, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from prdrift import gosrc, cli, drift, leaks  # noqa: E402

URL_V1 = 'package store\n\nfunc PathToURL(p string) string {\n\treturn "file://" + p\n}\n'
URL_PR = 'package store\n\nfunc PathToURL(p string) string {\n\treturn "file:///" + clean(p)\n}\n\nfunc clean(p string) string {\n\treturn p\n}\n'
OTHER = 'package store\n\nfunc Unrelated() int {\n\treturn 1\n}\n'
LIB = 'package store\n\nfunc Before() int {\n\treturn 0\n}\n\nfunc OldName(p string) string {\n\treturn p\n}\n'
USE = 'package store\n\nfunc Use() string {\n\treturn OldName("x")\n}\n'
LABEL = ('package store\n\nfunc ScanAll(xs []int) int {\n\tn := 0\nouter:\n\tfor _, x := range xs {\n\t\tif x < 0 {\n'
         '\t\t\tcontinue outer\n\t\t}\n\t\tn += x\n\t}\n\treturn n\n}\n')
CLIENT = 'package store\n\ntype Client struct{}\n\nfunc (c *Client) Get(k string) string {\n\treturn k\n}\n'
GO_FILE = '''package store

import "C"

/*
PathToURL returns a URL.
func Fake() {}
*/

// Doc for A.
func A(p string, dst *string) interface{} {
	*dst = PathToURL(p) // trailing
	u := "http://x/*not a comment*/" + `raw // still raw
func NotAFunc() {
` + string('"') + "}" + string('{')
outer:
	for {
		break outer
	}
	return struct{}{}
}

// Doc for Push.
func (s *Stack[T]) Push(
	x T,
) (chan struct{}, error) {
	return nil, nil
}

type T struct {
	F func() error
}

var handlers = map[string]func(){
	"a": func() {},
}

func External(x int) int

func last() {}
'''
RESTORE = 'package store\n\nfunc RestoreSource(p string) string {\n\treturn PathToURL(p)\n}\n'


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(["git"] + list(args), cwd=repo, check=True, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True).stdout


def remove(path):
    """Delete a folder that holds a git repository. Git's object files are read-only, and
    Windows refuses to delete a read-only file, so each is made writable first."""
    for folder, _, names in os.walk(path):
        for n in names:
            os.chmod(os.path.join(folder, n), stat.S_IREAD | stat.S_IWRITE)
    shutil.rmtree(path)


def write(repo, name, text):
    with open(os.path.join(repo, name), "w", encoding="utf-8") as f:
        f.write(text)


class Drift(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp()
        git(self.repo, "init", "-q", "-b", "main")
        write(self.repo, "url.go", URL_V1); write(self.repo, "other.go", OTHER)
        git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", "start")
        git(self.repo, "checkout", "-q", "-b", "pr")
        write(self.repo, "url.go", URL_PR)
        git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")

    def tearDown(self):
        remove(self.repo)

    def commit_on_main(self, name, text, msg):
        write(self.repo, name, text); git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", msg)

    def test_quiet_when_base_has_not_moved(self):
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual(drift.flag(r), "quiet")
        self.assertEqual(r["symbols"], ["PathToURL", "clean"])
        self.assertEqual(r["code_files"], ["url.go"])

    def test_read_when_base_adds_a_caller_and_git_sees_no_conflict(self):
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual(drift.flag(r), "READ")
        self.assertEqual([(x["symbol"], x["file"]) for x in r["new_refs_code"]], [("PathToURL", "restore.go")])
        self.assertEqual(r["same_function_edits"], [])
        git(self.repo, "merge", "-q", "--no-edit", "pr")      # git itself raises nothing

    def second_caller(self, text):
        """The base already calls PathToURL once; the pull request branches there; the base then becomes `text`."""
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main("restore.go", text, "change restore.go")
        return drift.scan(self.repo, "change", "main")

    def test_a_second_caller_written_like_the_first_is_a_new_reference(self):
        preview = "func PreviewSource(p string) string {\n\treturn PathToURL(p)\n}\n"
        r = self.second_caller(RESTORE + "\n" + preview)                       # added below the first caller
        self.assertEqual(drift.flag(r), "READ")
        self.assertEqual([(x["file"], x["line"], x["text"]) for x in r["new_refs_code"]], [("restore.go", 8, "return PathToURL(p)")])

    def test_the_new_copy_is_the_one_reported_wherever_it_was_added(self):
        preview = "func PreviewSource(p string) string {\n\treturn PathToURL(p)\n}\n"
        r = self.second_caller(RESTORE.replace("func RestoreSource", preview + "\nfunc RestoreSource"))   # added above it
        self.assertEqual([(x["file"], x["line"]) for x in r["new_refs_code"]], [("restore.go", 4)])

    def test_a_caller_only_moved_within_its_file_is_not_a_new_reference(self):
        other = "func Other() int {\n\treturn 2\n}\n"
        self.commit_on_main("restore.go", RESTORE + "\n" + other, "two functions")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        head, caller = RESTORE.split("\n\n", 1)
        self.commit_on_main("restore.go", head + "\n\n" + other + "\n" + caller, "swap the two functions")
        r = drift.scan(self.repo, "change", "main")
        self.assertEqual((drift.flag(r), r["new_refs_code"]), ("quiet", []))

    def test_read_when_base_edits_the_same_function(self):
        self.commit_on_main("url.go", URL_V1.replace('"file://" + p', '"file://" + p // note'), "touch PathToURL")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual(r["same_function_edits"], ["url.go:PathToURL"])
        self.assertEqual(drift.flag(r), "READ")

    def lib_case(self, v1, pr, base_file, base_text):
        """lib.go is on the base; a pull request changes it; then the base gains or changes base_file."""
        self.commit_on_main("lib.go", v1, "lib")
        git(self.repo, "checkout", "-q", "-b", "p2")
        write(self.repo, "lib.go", pr); git(self.repo, "commit", "-q", "-am", "the pull request")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main(base_file, base_text, "the base moves")
        return drift.scan(self.repo, "p2", "main")

    def refs(self, r):
        return [(x["symbol"], x["file"], x["line"]) for x in r["new_refs_code"]]

    def test_a_renamed_function_is_searched_under_its_old_name(self):
        r = self.lib_case(LIB, LIB.replace("func OldName", "func NewName"), "use.go", USE)
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("OldName", "use.go", 4)]))

    def test_a_removed_function_is_searched(self):
        r = self.lib_case(LIB, LIB.split("func OldName")[0], "use.go", USE)
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("OldName", "use.go", 4)]))

    def test_a_change_below_a_label_belongs_to_its_function(self):
        r = self.lib_case(LABEL, LABEL.replace("n += x", "n += 2 * x"), "use.go",
                          "package store\n\nfunc Use() int {\n\treturn ScanAll(nil)\n}\n")
        self.assertEqual((drift.flag(r), r["symbols"], self.refs(r)), ("READ", ["ScanAll"], [("ScanAll", "use.go", 4)]))

    def test_a_pointer_assignment_is_code(self):
        self.commit_on_main("save.go", "package store\n\nfunc SaveURL(p string, dst *string) {\n\t*dst = PathToURL(p)\n}\n", "save")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "save.go", 4)]))

    def test_words_in_a_comment_are_not_a_reference(self):
        self.commit_on_main("save.go", "package store\n\n/*\nPathToURL returns a URL.\n*/\n\n// PathToURL again.\nvar x = 1 // PathToURL\n", "prose")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("quiet", []))

    def test_a_name_inside_a_string_still_counts(self):
        self.commit_on_main("save.go", 'package store\n\nvar why = "PathToURL failed"\n', "a message")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "save.go", 3)]))

    def test_a_comment_edited_beside_a_call_is_not_a_new_reference(self):
        r = self.second_caller(RESTORE.replace("return PathToURL(p)", "return PathToURL(p) // as before"))
        self.assertEqual((drift.flag(r), self.refs(r)), ("quiet", []))

    def test_a_call_taken_out_of_a_comment_is_a_new_reference(self):
        self.commit_on_main("restore.go", RESTORE.replace("\treturn PathToURL(p)", "\t// return PathToURL(p)\n\treturn p"), "call commented out")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main("restore.go", RESTORE, "call restored")
        r = drift.scan(self.repo, "change", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 4)]))

    def test_a_file_the_base_only_renamed_holds_no_new_reference(self):
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        git(self.repo, "mv", "restore.go", "moved.go"); git(self.repo, "commit", "-q", "-m", "move the file")
        r = drift.scan(self.repo, "change", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("quiet", []))

    def test_only_a_name_too_common_to_search_is_unread(self):
        r = self.lib_case(CLIENT, CLIENT.replace("return k", 'return "v:" + k'), "use.go",
                          'package store\n\nfunc Use(c *Client) string {\n\treturn c.Get("x")\n}\n')
        self.assertEqual((drift.flag(r), r["symbols"], r["symbols_skipped"]), ("unread", [], ["Get"]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["drift", "--local", self.repo, "--head", "p2"])
        self.assertEqual(rc, 1)
        self.assertIn("unread changes only functions whose names drift does not search (Get); it cannot tell", buf.getvalue())

    def test_a_skipped_name_is_named_beside_the_ones_searched(self):
        both = CLIENT + "\nfunc (c *Client) Lookup(k string) string {\n\treturn k\n}\n"
        r = self.lib_case(both, both.replace("return k", 'return "v:" + k'), "other.go", OTHER + "\n// moved on\n")
        self.assertEqual((drift.flag(r), r["symbols"], r["symbols_skipped"]), ("quiet", ["Lookup"], ["Get"]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["drift", "--local", self.repo, "--head", "p2"])
        self.assertIn("not searched, the name being too common or too short: Get", buf.getvalue())

    def test_no_function_changed_is_unread(self):
        limit = "package store\n\ntype Limit struct {\n\tMax int\n}\n"
        r = self.lib_case(limit, limit.replace("Max int", "Max int64"), "use.go", "package store\n\nvar L = Limit{Max: 3}\n")
        self.assertEqual(drift.flag(r), "unread")
        self.assertIn("changes no function in its Go files (1 file changed)", drift.why_unread(r))

    def test_methods_of_two_types_are_two_functions(self):
        two = ("package store\n\ntype A struct{}\n\ntype B struct{}\n\nfunc (a A) Describe() string {\n\treturn \"a\"\n}\n"
               "\nfunc (b *B) Describe() string {\n\treturn \"b\"\n}\n")
        r = self.lib_case(two, two.replace('return "a"', 'return "A"'), "lib.go", two.replace('return "b"', 'return "B"'))
        self.assertEqual((drift.flag(r), r["same_function_edits"]), ("look", []))
        self.commit_on_main("lib.go", two.replace('return "b"', 'return "B"').replace('return "a"', 'return "aa"'), "and the other")
        r = drift.scan(self.repo, "p2", "main")
        self.assertEqual((drift.flag(r), r["same_function_edits"]), ("READ", ["lib.go:A.Describe"]))

    def test_look_when_only_a_test_refers_to_it(self):
        self.commit_on_main("url_test.go", 'package store\n\nfunc TestIt() {\n\t_ = PathToURL("x")\n}\n', "test")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual(drift.flag(r), "look")
        self.assertEqual(len(r["new_refs_tests"]), 1)

    def test_quiet_when_base_changes_something_else(self):
        self.commit_on_main("other.go", OTHER.replace("return 1", "return 2"), "unrelated")
        self.assertEqual(drift.flag(drift.scan(self.repo, "pr", "main")), "quiet")

    def test_a_pull_request_with_no_go_source_is_unread_not_quiet(self):
        git(self.repo, "checkout", "-q", "-b", "docs")
        write(self.repo, "store.py", "def path_to_url(p, absolute=True):\n    return p\n")
        git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", "python only")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main("restore.py", "from store import path_to_url\n", "the base adds a caller")
        r = drift.scan(self.repo, "docs", "main")
        self.assertEqual((drift.flag(r), r["code_files"]), ("unread", []))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["drift", "--local", self.repo, "--head", "docs"])
        self.assertEqual(rc, 1)
        self.assertIn("unread changes no Go file outside tests (1 file changed)", out.getvalue())
        # a branch that changes nothing at all has nothing to read, and is quiet
        self.assertEqual(drift.flag(drift.scan(self.repo, "main", "main")), "quiet")

    def test_one_commit_and_one_reference_are_written_in_the_singular(self):
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["drift", "--local", self.repo, "--head", "pr"])
        self.assertIn("base is 1 commit ahead; 0 same-function edits; 1 new reference in code, 0 in tests", out.getvalue())

    def test_no_common_history_is_an_error_not_a_pass(self):
        git(self.repo, "checkout", "-q", "--orphan", "island"); git(self.repo, "commit", "-q", "-m", "island")
        r = drift.scan(self.repo, "island", "main")
        self.assertEqual(drift.flag(r), "error")

    def test_a_missing_branch_is_said_on_standard_error(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["drift", "--local", self.repo, "--head", "missing"])
        self.assertEqual((rc, out.getvalue()), (2, ""))
        self.assertIn("no branch or commit named missing", err.getvalue())

    def test_command_line_exit_status_and_json(self):
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["drift", "--local", self.repo, "--head", "pr", "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(json.loads(buf.getvalue())[0]["flag"], "READ")


class Parsing(unittest.TestCase):
    def test_common_names_are_not_searched(self):
        self.assertEqual(drift.searchable({"Get", "abc", "TestThing", "LoadRows"}), ["LoadRows"])

    def test_functions_are_found_by_go_rules_not_by_how_a_line_begins(self):
        self.assertEqual(gosrc.functions(GO_FILE), [
            ("A", "", 11, 21),             # a label, a raw string holding a func line, and braces in strings and runes
            ("Push", "Stack", 24, 28),     # a method of a generic type, its signature over several lines
            ("External", "", 38, 38),      # declared without a body
            ("last", "", 40, 40),
        ])

    def test_comments_are_taken_out_and_code_is_kept(self):
        lines = gosrc.strip(GO_FILE).split("\n")
        self.assertEqual(lines[5].strip(), "")                                   # prose inside /* */
        self.assertEqual(lines[6].strip(), "")                                   # a func line inside /* */
        self.assertEqual(lines[11].rstrip(), "\t*dst = PathToURL(p)")            # a pointer assigned, its comment gone
        self.assertIn("/*not a comment*/", lines[12])                            # inside a string
        self.assertIn("// still raw", lines[12])                                 # inside a raw string
        self.assertEqual(len(gosrc.strip(GO_FILE)), len(GO_FILE))                # nothing moves
        self.assertEqual(gosrc.strip('x := \'"\' // q "\n'), 'x := \'"\'       \n')
        self.assertEqual(gosrc.strip("a /* open\nto the end"), "a        \n          ")


class Leaks(unittest.TestCase):
    def kinds(self, text, extra=()):
        return sorted({h["kind"] for h in leaks.scan_text(text, extra)})

    def test_generic_patterns(self):
        token = "ghp_" + "a" * 36
        self.assertEqual(self.kinds("see /Users/someone/work/x and 192.168.1.20"), ["home_path", "private_ipv4"])
        self.assertEqual(self.kinds("token " + token), ["github_token"])
        self.assertEqual(self.kinds("mail me at person@corp.example.io"), ["email_address"])
        self.assertEqual(self.kinds("Co-Authored-By: X <noreply@anthropic.com>, a@users.noreply.github.com, b@example.com"), [])
        self.assertEqual(self.kinds("a public address 8.8.8.8 and a plain sentence"), [])

    def test_hits_are_masked(self):
        token = "ghp_" + "b" * 36
        h = leaks.scan_text("x " + token)[0]
        self.assertNotIn(token, json.dumps(h)); self.assertEqual(h["line"], 1)

    def test_private_words_come_from_the_callers_file(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "words.json")
            with open(p, "w") as f:
                json.dump({"literals": ["Quiet Ledger"], "regexes": ["TICKET-[0-9]+"]}, f)
            extra = leaks.load_config(p)
            self.assertEqual(self.kinds("for quiet ledger, see TICKET-42", extra), ["private_pattern", "private_word"])
            self.assertEqual(self.kinds("for quiet ledger, see TICKET-42"), [])
        finally:
            remove(d)


if __name__ == "__main__":
    unittest.main()
