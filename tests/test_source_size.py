import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / ".githooks/pre-commit"


class SourceSize(unittest.TestCase):
    def setUp(self):
        (ROOT / "work").mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(dir=ROOT / "work")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("GIT_")}
        self.git("init", "-q")
        self.git("config", "core.hooksPath", str(HOOK.parent))

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env,
                              check=True, capture_output=True)

    def stage(self, name, size):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        self.git("add", "--", name)
        return path

    def check(self):
        return subprocess.run([sys.executable, "-B", str(HOOK)], cwd=self.repo,
                              env=self.env, capture_output=True, text=True)

    def test_limit_and_split(self):
        path = self.stage("large.py", 20_001)
        rejected = self.git_hook()
        self.assertEqual(rejected.returncode, 1)
        self.assertIn("large.py", rejected.stderr)
        self.assertIn("20,001", rejected.stderr)
        path.write_bytes(b"x" * 20_000)
        self.git("add", "--", path.name)
        self.stage("remainder.py", 1)
        self.assertEqual(self.git_hook().returncode, 0)

    def git_hook(self):
        return subprocess.run(["git", "hook", "run", "pre-commit"], cwd=self.repo,
                              env=self.env, capture_output=True, text=True)

    def test_checks_index_not_working_copy(self):
        path = self.stage("partial.py", 20_001)
        path.write_bytes(b"small")
        self.assertEqual(self.check().returncode, 1)
        self.git("add", "--", path.name)
        path.write_bytes(b"x" * 20_001)
        self.assertEqual(self.check().returncode, 0)

    def test_generated_lock_and_binary_files_are_exempt(self):
        for name in ("work/output.py", "frontend/dist/bundle.js",
                     "frontend/node_modules/tool/index.js",
                     "frontend/package-lock.json", "images/dashboard.png"):
            self.stage(name, 20_001)
        self.assertEqual(self.check().returncode, 0)

    def test_unusual_filenames_and_empty_index(self):
        self.assertEqual(self.check().returncode, 0)
        for name in ("space name.py", "new\nline.py", "中文.py"):
            with self.subTest(name=name):
                self.stage(name, 20_001)
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn(repr(name), result.stderr)
                self.git("rm", "-f", "--", name)
        self.assertEqual(self.check().returncode, 0)

    def test_executable_is_checked_but_symlink_is_not_followed(self):
        path = self.stage("script", 20_001)
        path.chmod(0o755)
        self.git("add", "--", path.name)
        self.assertEqual(self.check().returncode, 1)
        self.git("rm", "-f", "--", path.name)
        (self.repo / "untracked").write_bytes(b"x" * 20_001)
        (self.repo / "alias").symlink_to("untracked")
        self.git("add", "--", "alias")
        self.assertEqual(self.check().returncode, 0)
