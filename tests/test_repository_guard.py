import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class RepositoryGuard(unittest.TestCase):
    def test_scans_index_and_reports_without_echoing_secret(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def git(*args):
                subprocess.run(
                    ["git", "-C", directory, *args], check=True, capture_output=True, timeout=15
                )

            def check():
                return subprocess.run(
                    [sys.executable, str(script)],
                    cwd=directory,
                    env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )

            git("init", "--quiet")
            (root / "tools").mkdir()
            script = root / "tools" / "check_repository.py"
            script.write_bytes((ROOT / "tools" / "check_repository.py").read_bytes())
            project = root / "pyproject.toml"
            project.write_text('[build-system]\nrequires=["setuptools==1"]\n'
                               '[dependency-groups]\ndev=["setuptools==1"]\n')
            sample = root / "sample.txt"
            secret = "gh" + "p_" + "Z" * 36
            sample.write_text(secret)
            git("add", "pyproject.toml", "sample.txt")
            sample.write_text("clean working tree content hides a staged change")
            (root / "weights.safetensors").write_text("ordinary text in a model path")
            (root / "large.txt").write_bytes(b"x" * 1_048_577)
            (root / "binary.dat").write_bytes(b"\0")
            (root / "link").symlink_to("../escape")
            (root / ".env").write_text("synthetic")
            (root / "bad\\name.txt").write_text("synthetic")
            git("add", "weights.safetensors", "large.txt", "binary.dat", "link", ".env",
                "bad\\name.txt")
            result = check()
            self.assertEqual(result.returncode, 1)
            for code in ("possible_credential", "model_or_database_file", "large_file",
                         "binary_file", "unsafe_path", "private_file"):
                self.assertIn(code, result.stderr)
            self.assertNotIn(secret, result.stderr)

            git("rm", "--cached", "-f", ".env", "weights.safetensors", "large.txt", "binary.dat",
                "link", "bad\\name.txt")
            git("add", "sample.txt")
            self.assertEqual(check().returncode, 0)
            project.write_text('[build-system]\nrequires=["setuptools==2"]\n'
                               '[dependency-groups]\ndev=["setuptools==1"]\n')
            git("add", "pyproject.toml")
            self.assertIn("unlocked_build_dependency", check().stderr)
