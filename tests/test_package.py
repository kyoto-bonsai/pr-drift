"""The install file and the version. No network."""
import io, os, sys, unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import prdrift  # noqa: E402
from prdrift import cli  # noqa: E402


class Package(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            self.pyproject = f.read()

    def test_the_command_an_install_adds_is_the_one_these_tests_run(self):
        self.assertIn('\n[project.scripts]\npr-drift = "prdrift.cli:main"\n', self.pyproject)
        self.assertTrue(callable(cli.main))

    def test_the_version_has_one_home_and_the_command_prints_it(self):
        self.assertRegex(prdrift.__version__, r"\A[0-9]+\.[0-9]+\.[0-9]+\Z")
        self.assertIn('\nversion = { attr = "prdrift.__version__" }\n', self.pyproject)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as c:
            cli.main(["--version"])
        self.assertEqual((c.exception.code, out.getvalue(), err.getvalue()),
                         (0, "pr-drift %s\n" % prdrift.__version__, ""))

    def test_an_install_brings_nothing_else(self):
        self.assertNotRegex(self.pyproject, r"(?m)^\s*(dependencies|optional-dependencies)\b")
        self.assertIn('\nrequires-python = ">=3.9"\n', self.pyproject)

    def test_the_readme_installs_this_repository(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        self.assertIn('\nSource = "https://github.com/kyoto-bonsai/pr-drift"\n', self.pyproject)
        for line in ("uv tool install git+https://github.com/kyoto-bonsai/pr-drift",
                     "pipx install git+https://github.com/kyoto-bonsai/pr-drift"):
            self.assertIn(line, readme)


if __name__ == "__main__":
    unittest.main()
