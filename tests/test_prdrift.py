"""Run with: python3 -m unittest discover -s tests

The drift tests build a small git repository in a temporary folder. No network.
"""
import collections, contextlib, io, json, os, re, shutil, stat, subprocess, sys, tempfile, unittest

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


def exact(repo, name, text):
    """Write text with the line ends it has, on any system."""
    with open(os.path.join(repo, name), "w", encoding="utf-8", newline="") as f:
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
        self.commit_on_main("url.go", URL_V1.replace('"file://" + p', '"file://" + p + "/"'), "touch PathToURL")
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

    def test_comments_and_spacing_in_the_same_function_are_not_an_edit(self):
        respaced = URL_V1.replace('\treturn "file://" + p\n', '\t// why this form\n\treturn "file://" +   p /* as is */\n')
        self.commit_on_main("url.go", respaced, "comments and spacing only")
        r = drift.scan(self.repo, "pr", "main")
        self.assertEqual((r["same_function_edits"], r["new_refs_code"]), ([], []))

    def test_a_pull_request_of_comments_and_spacing_alone_changes_no_function(self):
        git(self.repo, "checkout", "-q", "-b", "words", "main")
        write(self.repo, "url.go", URL_V1.replace("func PathToURL", "// PathToURL makes a URL.\nfunc PathToURL").replace("+ p", "+  p // joined"))
        git(self.repo, "commit", "-q", "-am", "comments"); git(self.repo, "checkout", "-q", "main")
        r = drift.scan(self.repo, "words", "main")
        self.assertEqual((r["symbols"], drift.flag(r)), ([], "unread"))

    def test_a_function_moved_within_its_file_is_not_changed(self):
        git(self.repo, "checkout", "-q", "-b", "moved", "main")
        write(self.repo, "url.go", "package store\n\nfunc first() int {\n\treturn 1\n}\n" + URL_V1.split("\n", 2)[2])
        git(self.repo, "commit", "-q", "-am", "a function above"); git(self.repo, "checkout", "-q", "main")
        self.assertEqual(drift.scan(self.repo, "moved", "main")["symbols"], ["first"])

    def test_a_one_line_method_that_calls_the_function_of_its_own_name(self):
        # The declared name is not a reference; the call after it on the same line is.
        wrapper = "\ntype Store struct{}\n\nfunc (Store) PathToURL(p string) string { return PathToURL(p) }\n"
        r = self.second_caller(RESTORE + wrapper)
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 9)]))

    def relaid(self, old, new, pr=URL_PR, pr_file="url.go"):
        """restore.go is `old` where the pull request branches, and `new` on the base afterwards."""
        git(self.repo, "config", "core.autocrlf", "false")       # the bytes written are the bytes compared
        exact(self.repo, "restore.go", old); git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", "restore.go")
        git(self.repo, "checkout", "-q", "-b", "change")
        exact(self.repo, pr_file, pr); git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", "the pull request")
        git(self.repo, "checkout", "-q", "main")
        exact(self.repo, "restore.go", new); git(self.repo, "add", "."); git(self.repo, "commit", "-q", "-m", "the base moves")
        return drift.scan(self.repo, "change", "main")

    def test_code_laid_out_again_is_not_a_new_reference(self):
        one = "package store\n\nfunc RestoreSource(p string) string { return PathToURL(p) }\n"
        cases = (
            (one, RESTORE.replace("\treturn", "\t// Keep the full path.\n\treturn")),      # a one-line function opened up
            (RESTORE, RESTORE.replace("(p)", "( /* paths are\n\t\tabsolute */p)")),         # a comment over two lines inside the call
            (RESTORE, RESTORE.replace("(p)", "(\n\t\tp,\n\t)")),                            # the argument on a line of its own
            (RESTORE, one),                                                                 # folded onto one line
            (RESTORE, RESTORE.replace("\n", "\r\n")),                                       # CRLF line ends
            (RESTORE + '\nvar (baseURL = PathToURL("docs"))\n',                             # a group opened by gofmt:
             RESTORE + '\nvar (\n\tbaseURL = PathToURL("docs")\n)\n'),                      # its `)` on a line of its own
            (RESTORE + '\nvar (\n\tn       = 1\n\tbaseURL = PathToURL("docs")\n)\n',        # and folded again, the
             RESTORE + '\nvar (n = 1; baseURL = PathToURL("docs"))\n'),                     # last of two in a group
            (RESTORE.replace("\treturn", "\tn := 0XFF; _ = n\n\treturn"),                    # statements gofmt puts on
             RESTORE.replace("\treturn", "\tn := 0xFF\n\t_ = n\n\treturn")),                  # lines of their own
        )
        for n, (old, new) in enumerate(cases):
            if n:
                self.tearDown(); self.setUp()
            r = self.relaid(old, new)
            self.assertEqual((n, drift.flag(r), r["new_refs_code"]), (n, "quiet", []))

    def test_code_changed_while_it_is_laid_out_again_is_a_new_reference(self):
        r = self.relaid(RESTORE, RESTORE.replace("(p)", "(\n\t\tp + \"/\",\n\t)"))
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 4)]))

    def test_a_call_changed_after_a_brace_inside_it_is_a_new_reference(self):
        # The call is handed a function and a list; what changes comes after their closing braces.
        old = ("package store\n\nfunc RestoreSource(p string) string {\n"
               "\treturn PathToURL(pick(func() string { return p }, []string{p}))\n}\n")
        r = self.relaid(old, old.replace("[]string{p}))", "[]string{p}, 1))"))
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 4)]))

    def test_a_second_caller_is_new_however_the_first_is_laid_out(self):
        preview = "\nfunc PreviewSource(p string) string { return PathToURL(p) }\n"
        r = self.relaid(RESTORE, RESTORE.replace("(p)", "(\n\t\tp,\n\t)") + preview)       # the first re-laid, a second added
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 9)]))

    def test_a_statement_that_grows_elsewhere_keeps_its_old_call(self):
        # The line that holds the name is unchanged, so the call on it is the old one.
        table = RESTORE + "\nvar table = map[string]string{\n\t\"a\": PathToURL(\"a\"),\n}\n"
        r = self.relaid(table, table.replace("\n}\n", "\n\t\"b\": \"plain\",\n}\n"))
        self.assertEqual((drift.flag(r), r["new_refs_code"]), ("quiet", []))
        self.tearDown(); self.setUp()
        switch = "package store\n\nfunc Pick(p string) string {\n\tswitch p {\n\tcase \"a\":\n\t\treturn PathToURL(p)\n\t}\n\treturn p\n}\n"
        r = self.relaid(switch, switch.replace("\t\treturn PathToURL", "\t\tp += \"/\"\n\t\treturn PathToURL"))
        self.assertEqual((drift.flag(r), r["new_refs_code"]), ("quiet", []))

    def test_a_number_respelled_beside_an_edit_elsewhere_is_not_a_new_reference(self):
        # gofmt writes 002i as 2i and 0X1 as 0x1. The call's line is the same code, and the edit is on another line.
        for written, by_gofmt in (("002i", "2i"), ("0X1", "0x1")):
            routes = "package store\n\nvar routes = []any{\n\tPathToURL(\"docs\"), %s,\n\t\"old\",\n}\n"
            r = self.relaid(routes % written, (routes % by_gofmt).replace('"old"', '"new"'))
            self.assertEqual((drift.flag(r), r["new_refs_code"]), ("quiet", []), written)
            self.tearDown(); self.setUp()

    def test_a_use_is_new_when_its_own_statement_is_edited_on_its_line(self):
        # One line can hold two statements. The call is new when its own statement changed, not the other one.
        both = "package store\n\nfunc Check(p string) bool {\n\tif u := PathToURL(p); u != \"\" {\n\t\treturn true\n\t}\n\treturn false\n}\n"
        r = self.relaid(both, both.replace('u != "" {', 'len(u) > 1 {'))                  # the other statement on the line
        self.assertEqual((drift.flag(r), r["new_refs_code"]), ("quiet", []))
        self.tearDown(); self.setUp()
        r = self.relaid(both, both.replace("PathToURL(p);", "PathToURL(p + \"/\");"))      # the call's own statement
        self.assertEqual((drift.flag(r), self.refs(r)), ("READ", [("PathToURL", "restore.go", 4)]))

    def test_line_ends_changed_inside_a_raw_string_are_not_an_edit(self):
        # Go drops a carriage return inside a raw string, so the function is the same code.
        raw = "package store\n\nfunc Template() string {\n\treturn `first\nsecond`\n}\n"
        r = self.relaid(raw, raw.replace("\n", "\r\n"), pr=raw.replace("first", "changed"), pr_file="restore.go")
        self.assertEqual((r["symbols"], r["same_function_edits"], r["new_refs_code"]), (["Template"], [], []))
        self.assertNotEqual(drift.flag(r), "READ")

    def test_a_method_named_like_its_result_type_is_not_a_reference(self):
        # `Addr() net.Addr` and `Client() *http.Client` are everyday Go; a signature holds no call.
        lib = "package store\n\ntype Addr struct{}\n\ntype Conn struct{}\n\nfunc (c *Conn) Addr() Addr {\n\treturn Addr{}\n}\n"
        mock = "package store\n\ntype Mock struct{}\n\nfunc (Mock) Addr() Addr { return other() }\n\nfunc other() (a Addr) {\n\treturn\n}\n"
        r = self.lib_case(lib, lib.replace("return Addr{}", "var a Addr\n\treturn a"), "mock.go", mock)
        self.assertEqual((r["symbols"], self.refs(r)), (["Addr"], []))
        words = {"Addr": re.compile(r"(?<!\w)Addr(?!\w)")}
        found = drift.uses(mock + "\nfunc (Mock) Peer() Addr { return Addr{} }\n", words)
        self.assertEqual([(u.line, u.row, u.owner) for u in found],     # only the use in a body, on the last line
                         [(11, ("func", "(", "Mock", ")", "Peer", "(", ")", "Addr", "{", "return", "Addr", "{", "}", "}"), ("Mock", "Peer"))])

    def test_the_name_is_matched_wherever_code_uses_it(self):
        # A stated limit: by name. An interface that asks for the method, a value, a function kept in a variable.
        text = (RESTORE + "\ntype URLer interface {\n\tPathToURL(p string) string\n}\n\nvar pick = PathToURL\n\n"
                "var wrap = func(p string) string { return PathToURL(p) }\n")
        self.assertEqual([n for _, _, n in self.refs(self.second_caller(text))], [8, 11, 13])

    def test_a_call_moved_to_another_file_is_new_there(self):
        self.commit_on_main("restore.go", RESTORE, "restore reads PathToURL")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        write(self.repo, "moved.go", "package store\n\nfunc moved(p string) string {\n\treturn PathToURL(p)\n}\n")
        self.commit_on_main("restore.go", RESTORE.replace("PathToURL(p)", "moved(p)"), "move the call")
        self.assertEqual(self.refs(drift.scan(self.repo, "change", "main")), [("PathToURL", "moved.go", 4)])

    def test_a_declaration_alone_is_not_a_reference(self):
        method = "\ntype Store struct{}\n\nfunc (Store) PathToURL(p string) string {\n\treturn p\n}\n"
        self.assertEqual(self.refs(self.second_caller(RESTORE + method)), [])

    def test_a_comment_inside_an_existing_call_is_not_a_new_reference(self):
        for text in (RESTORE.replace("PathToURL(p)", "PathToURL( /* path */ p)"),
                     RESTORE.replace("return PathToURL(p)", "return PathToURL(p) /* a much longer note than before */"),
                     RESTORE.replace("\treturn PathToURL(p)", "\treturn    PathToURL(  p  )\r")):
            self.setUp()
            r = self.second_caller(text)
            self.assertEqual((drift.flag(r), self.refs(r)), ("quiet", []), text)
            self.tearDown()
        self.setUp()

    def test_realigned_lines_are_not_new_references(self):
        # gofmt moves the `=` of every line in a block when a longer name joins it.
        v1 = "package store\n\nvar (\n\ta = PathToURL(\"a\")\n\tb = PathToURL(\"b\")\n)\n"
        v2 = "package store\n\nvar (\n\ta         = PathToURL(\"a\")\n\tb         = PathToURL(\"b\")\n\tlongerOne = 3\n)\n"
        self.commit_on_main("vars.go", v1, "two callers")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main("vars.go", v2, "a longer name")
        r = drift.scan(self.repo, "change", "main")
        self.assertEqual((drift.flag(r), self.refs(r)), ("quiet", []))

    def test_the_new_copy_is_the_one_reported_when_the_old_copy_gains_a_comment(self):
        text = RESTORE.replace("return PathToURL(p)", "return PathToURL(p) // the first caller")
        r = self.second_caller(text + "\nfunc PreviewSource(p string) string {\n\treturn PathToURL(p)\n}\n")
        self.assertEqual(self.refs(r), [("PathToURL", "restore.go", 8)])

    def test_a_call_over_several_lines_is_known_by_the_line_with_the_name(self):
        # A stated limit: a change on the call's other lines is not seen.
        split = RESTORE.replace("return PathToURL(p)", "return PathToURL(\n\t\tp,\n\t)")
        self.commit_on_main("restore.go", split, "a call over three lines")
        git(self.repo, "checkout", "-q", "-b", "change")
        write(self.repo, "url.go", URL_PR); git(self.repo, "commit", "-q", "-am", "re-spell PathToURL")
        git(self.repo, "checkout", "-q", "main")
        self.commit_on_main("restore.go", split.replace("\t\tp,\n", "\t\tp + \"/\",\n"), "change the argument")
        self.assertEqual(self.refs(drift.scan(self.repo, "change", "main")), [])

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

    def test_comments_are_left_out_and_code_is_kept(self):
        lines = collections.defaultdict(list)
        for n, t in gosrc.tokens(GO_FILE):
            lines[n].append(t)
        self.assertEqual((lines[6], lines[7]), ([], []))                         # prose and a func line inside /* */
        self.assertEqual(lines[12], ["*", "dst", "=", "PathToURL", "(", "p", ")", "\n"])   # a pointer assigned, its comment gone
        self.assertTrue(any("/*not a comment*/" in t for t in lines[13]))        # inside a string
        self.assertTrue(any("// still raw" in t for t in lines[13]))             # inside a raw string
        self.assertEqual([t for _, t in gosrc.tokens('x := \'"\' // q "\n')], ["x", ":=", "\'\"\'", "\n"])
        self.assertEqual([t for _, t in gosrc.tokens("a /* open\nto the end")], ["a", "\n"])

    def test_tokens_are_go_s_tokens(self):
        def texts(src):
            return [t for _, t in gosrc.tokens(src)]
        self.assertEqual(texts("x &^= 1<<3 // c\nch <- .5e-3i"), ["x", "&^=", "1", "<<", "3", "\n", "ch", "<-", ".5e-3i", "\n"])
        self.assertEqual(texts("0xe+1 0x1p-2 1e+5 a...b"), ["0xe", "+", "1", "0x1p-2", "1e+5", "a", "...", "b", "\n"])   # e is a digit in 0xe
        self.assertEqual(texts('f( /* in */ "a // b", \'"\', `c\nd` )'), ["f", "(", '"a // b"', ",", "'\"'", ",", "`c\nd`", ")", "\n"])
        self.assertEqual(gosrc.tokens("\ufeffpackage p\n\n/* two\nlines */ var x = 1\n"),
                         [(1, "package"), (1, "p"), (1, "\n"), (4, "var"), (4, "x"), (4, "="), (4, "1"), (4, "\n")])
        # The same code, however it is spaced and commented, is the same tokens.
        self.assertEqual(texts("return PathToURL( /* path */ p)  // note"), texts("return PathToURL(p)"))

    def test_go_s_own_semicolons_and_line_ends(self):
        def texts(src):
            return [t for _, t in gosrc.tokens(src)]
        # Go ends a statement at a line's end after a name, a literal, a closing bracket and a few words.
        self.assertEqual(texts("x := f(\n\ta,\n)\nreturn\nif x {\n}\ni++\n"),
                         ["x", ":=", "f", "(", "a", ",", ")", "\n", "return", "\n", "if", "x", "{", "}", "\n", "i", "++", "\n"])
        self.assertEqual(gosrc.tokens("x /* one\ntwo */ = 1"), [(1, "x"), (1, "\n"), (2, "="), (2, "1"), (2, "\n")])   # a comment over a line end is one
        self.assertEqual(texts("a := `one\r\ntwo`\r\n"), ["a", ":=", "`one\ntwo`", "\n"])          # Go drops the carriage return
        one = "func a() string { return PathToURL(p) }\n"
        opened = "func a() string {\n\t// why\n\treturn PathToURL( /* the\n\t\tpath */ p,\n\t)\n}\n"
        self.assertNotEqual(texts(one), texts(opened))
        self.assertEqual(gosrc.code(gosrc.tokens(one)), gosrc.code(gosrc.tokens(opened)))       # the same code, laid out again
        self.assertEqual(gosrc.code(gosrc.tokens("var (\n\ta = 1\n)\n")), gosrc.code(gosrc.tokens("var (a = 1)")))
        self.assertNotEqual(gosrc.code(gosrc.tokens("a\nb")), gosrc.code(gosrc.tokens("a b")))  # a line end that ends a statement is code
        self.assertEqual(gosrc.code(gosrc.tokens("x := 0X1P-2 + 1E3 + 0B11 + 0XAbC")), gosrc.code(gosrc.tokens("x := 0x1p-2 + 1e3 + 0b11 + 0xAbC")))
        self.assertNotEqual(gosrc.code(gosrc.tokens("x := 0xABC")), gosrc.code(gosrc.tokens("x := 0xabd")))
        for written, by_gofmt in (("002i", "2i"), ("0_0i", "0i"), ("0i", "0i"), ("0765i", "765i"), ("00.5i", "00.5i"), ("0O17i", "0o17i"), ("007", "007")):
            self.assertEqual(gosrc.code(gosrc.tokens("x := " + written)), gosrc.code(gosrc.tokens("x := " + by_gofmt)), written)
        self.assertNotEqual(gosrc.code(gosrc.tokens("x := 007")), gosrc.code(gosrc.tokens("x := 7")))    # 007 is octal: gofmt keeps it

    def test_a_signature_runs_from_func_to_the_brace_that_opens_the_body(self):
        src = ("package p\n\nfunc (s *Store[K, V]) Get(k K) V { return s.Get(k) }\n\nvar f = func(a int) R[int] { return 0 }\n\n"
               "func Map[T any](x T) (\n\tout T,\n) {\n\treturn x\n}\n\nfunc Wait() <-chan struct{} { return nil }\n\n"
               "func Shape() interface{ Area() float64 } { return nil }\n\nfunc sqrt(x float64) float64\n\nfunc After() {}\n")
        toks = gosrc.tokens(src)
        found = [(toks[name][1], toks[first][0], toks[stop][1] if body else None, [t for _, t in toks[stop:stop + 3]])
                 for first, name, stop, body in gosrc.signatures(toks)]
        self.assertEqual(found, [
            ("Get", 3, "{", ["{", "return", "s"]),
            ("Map", 7, "{", ["{", "return", "x"]),               # results over three lines
            ("Wait", 13, "{", ["{", "return", "nil"]),            # struct{} in the result is not the body
            ("Shape", 15, "{", ["{", "return", "nil"]),           # neither is interface{ ... }
            ("sqrt", 17, None, ["\n", "func", "After"]),          # no body: it ends where its statement ends
            ("After", 19, "{", ["{", "}", "\n"]),
        ])

    def test_a_declaration_is_a_func_that_opens_a_statement(self):
        # Shapes gofmt would join, read as Go reads them.
        src = ("package p\n\nvar makeURL =\nfunc(p string) func() string { return func() string { return PathToURL(p) } }\n\n"
               "func Wrap() *\nStore { return nil }\n\nfunc (s *Store) Close() error {\n\treturn nil\n}\n")
        self.assertEqual(gosrc.functions(src), [("Wrap", "", 6, 7), ("Close", "Store", 9, 11)])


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
