import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class VoiceSetupTests(unittest.TestCase):
    def script(self, root):
        scripts = root / "scripts"
        scripts.mkdir()
        path = scripts / "setup-voice.sh"
        shutil.copyfile(Path(__file__).resolve().parents[1] / "scripts" / "setup-voice.sh", path)
        return path

    def test_finds_unlinked_homebrew_python_without_creating_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = self.script(root)
            prefix = root / "homebrew"
            interpreter = prefix / "opt/python@3.11/bin/python3.11"
            interpreter.parent.mkdir(parents=True)
            interpreter.write_text('#!/bin/sh\nif [ "$1" = "--version" ]; then echo "Python 3.11 (fixture)"; fi\nexit 0\n')
            interpreter.chmod(0o755)
            env = dict(os.environ, HOMEBREW_PREFIX=str(prefix))
            env.pop("VOICE_PYTHON", None)
            result = subprocess.run(["bash", str(script), "--check-python"], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(str(interpreter), result.stdout)
            self.assertFalse((root / ".venv-voice").exists())

    def test_invalid_explicit_interpreter_stops_without_running_later_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = self.script(root)
            env = dict(os.environ, VOICE_PYTHON=str(root / "missing-python"))
            marker = root / "should-not-run"
            result = subprocess.run(["bash", "-c", 'bash "$1" --check-python && touch "$2"',
                                     "test", str(script), str(marker)], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2)
            self.assertIn("VOICE_PYTHON", result.stderr)
            self.assertFalse(marker.exists())
            self.assertFalse((root / ".venv-voice").exists())


if __name__ == "__main__":
    unittest.main()
