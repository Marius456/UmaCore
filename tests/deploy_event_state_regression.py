import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DeploymentStateTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows PowerShell native pipeline")
    def test_powershell_transfer_preserves_bash_exit_status(self):
        bash = Path("C:/Program Files/Git/bin/bash.exe")
        if not bash.exists():
            self.skipTest("Git Bash is required for deployment checks")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copy("scripts/deploy.ps1", root)
            (root / "key").touch()
            # Git Bash can tolerate a standalone CR that Linux Bash treats as a command.
            (root / "ssh.cmd").write_text(f'@"{sys.executable}" fake_ssh.py %*\n')
            (root / "fake_ssh.py").write_text(
                "import subprocess, sys\n"
                "data = sys.stdin.buffer.read()\n"
                "assert b'\\r' not in data.split(b'\\n'), repr(data)\n"
                f"cmd = ['{bash.as_posix()}', '-c', ' '.join(sys.argv[5:])]\n"
                "sys.exit(subprocess.run(cmd, input=data).returncode)\n"
            )
            env = dict(os.environ, PATH=directory + os.pathsep + os.environ["PATH"])
            for shell in ("powershell", "pwsh"):
                if not shutil.which(shell):
                    continue
                for code in (0, 17):
                    with self.subTest(shell=shell, code=code):
                        script = 'set -e\n[[ "$1" == test ]]\necho transferred\n'
                        if code:
                            script += f"exit {code}\n"
                        (root / "deploy-remote.sh").write_text(script, newline="\r\n")
                        result = subprocess.run(
                            [shell, "-NoProfile", "-File", "./deploy.ps1", "-Host", "localhost",
                             "-Branch", "test", "-IdentityFile", "./key"],
                            cwd=root, env=env, capture_output=True, text=True, timeout=30,
                        )
                        self.assertIn("transferred", result.stdout, result.stderr)
                        if code:
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn("exit code 17", result.stderr)
                        else:
                            self.assertEqual(result.returncode, 0, result.stderr)

    def test_migration_existing_state_and_rollback(self):
        bash = shutil.which("bash") if os.name != "nt" else "C:/Program Files/Git/bin/bash.exe"
        if not bash or not Path(bash).exists():
            self.skipTest("Bash is required for deployment checks")
        source = Path("scripts/deploy-remote.sh").read_text()
        for mode in ("migration", "existing", "rollback", "cleanup_failure"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / "repo/.git").mkdir(parents=True)
                (root / "repo/.env").touch()
                (root / "old.json").write_text('{"events":[],"marker":"old"}')
                if mode == "existing":
                    (root / "state/events").mkdir(parents=True)
                    (root / "state/events/events.json").write_text('{"events":[],"marker":"persistent"}')
                mocks = r'''
function git() {
  case "$1" in
    branch) echo refs/remotes/origin/test ;;
    rev-parse) echo abcdef123456 ;;
  esac
}
function flock() { return 0; }
function docker() {
  echo "$*" >> "$test_root/commands"
  case "$1" in
    image)
      [[ "$test_mode" != cleanup_failure ]] ;;
    container)
      [[ "$3" == para-bot-container ]] ;;
    exec)
      case "$*" in
        *abspath*) echo /app/data/events.json ;;
        *isfile*) echo 1 ;;
      esac ;;
    cp)
      if [[ "$2" == para-bot-*:* ]]; then
        cp "$test_root/old.json" "$3"
      else
        cp "$2" "$test_root/restored.json"
      fi ;;
    run)
      if [[ "$test_mode" == rollback ]]; then
        echo '{"events":[],"marker":"delivered"}' > "$state_dir/events/events.json"
        return 1
      fi ;;
  esac
}
'''
                script = source.replace('repo_dir="${HOME}/UmaCore"',
                                        'repo_dir="' + root.as_posix() + '/repo"')
                script = script.replace('state_dir="${HOME}/umacore-state"',
                                        'state_dir="' + root.as_posix() + '/state"')
                script = script.replace('set -Eeuo pipefail', 'set -Eeuo pipefail\n' +
                    'test_root="' + root.as_posix() + '"\ntest_mode="' + mode + '"\n' + mocks)
                path = root / "deploy.sh"
                path.write_text(script, newline="\n")
                result = subprocess.run([bash, str(path), "test"], capture_output=True, text=True)
                self.assertEqual(result.returncode, 1 if mode == "rollback" else 0, result.stderr)
                expected = {"existing": "persistent", "rollback": "delivered"}.get(mode, "old")
                state_file = "events.rollback.json" if mode == "rollback" else "events.json"
                self.assertIn(expected, (root / "state/events" / state_file).read_text())
                commands = (root / "commands").read_text()
                self.assertIn("dst=/app/event-state", commands)
                self.assertIn("LOG_FILE=/app/logs/bot.log", commands)
                if mode == "rollback":
                    self.assertNotIn("image prune", commands)
                    self.assertIn("delivered", (root / "restored.json").read_text())
                    self.assertLess(commands.rindex("cp "), commands.index("start para-bot-container"))
                else:
                    prune = "image prune --all --force"
                    self.assertEqual(commands.count(prune), 1)
                    self.assertLess(commands.index("/health"), commands.index(prune))
                    self.assertLess(commands.index("rm para-bot-container-rollback"), commands.index(prune))
                    self.assertLess(commands.index(prune), commands.rindex("tag para-bot:abcdef123456 para-bot:latest"))
                    self.assertNotIn("start para-bot-container", commands)
                    if mode == "cleanup_failure":
                        self.assertIn("Docker image cleanup failed", result.stderr)
