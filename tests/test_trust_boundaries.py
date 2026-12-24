"""Regression tests: code and policy the FDA helper trusts never come from the bridge."""

from __future__ import annotations

import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests._helper_loader import REPO_ROOT, SKILL_ROOT, helper

SECRET = "TOP-SECRET-MAIL-CONTENT-4242"


class ReadPolicySymlinkTests(unittest.TestCase):
    def _load(self, bridge: Path, mode: str) -> tuple[object, str]:
        contacts = bridge / "contacts"
        log_path = bridge / "control" / "log.txt"
        env = {k: v for k, v in os.environ.items() if k != "COWORK_IMESSAGE_READ_POLICY"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.multiple(
            helper,
            WRAPPER_MODE=mode,
            BRIDGE_ROOT=bridge,
            LOG_PATH=log_path,
            POLICY_ROOT=contacts,
            READ_POLICY_PATH=contacts / "read_policy.txt",
            BLOCKLIST_PATH=contacts / "blocked_chats.txt",
            ALLOWLIST_PATH=contacts / "allowed_chats.txt",
        ):
            policy = helper.load_privacy_policy()
        return policy, log_path.read_text() if log_path.exists() else ""

    def _bridge(self, td: str) -> Path:
        bridge = Path(os.path.realpath(td)) / "bridge"
        (bridge / "contacts").mkdir(parents=True)
        (bridge / "control").mkdir()
        for path in (bridge, bridge / "contacts", bridge / "control"):
            path.chmod(0o700)
        return bridge

    def test_symlinked_read_policy_fails_closed_without_logging_target(self) -> None:
        for mode in ("baked", "product"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as td:
                bridge = self._bridge(td)
                secret = Path(td) / "secret.eml"
                secret.write_text(f"blocklist {SECRET}\n")
                secret.chmod(0o600)
                (bridge / "contacts" / "read_policy.txt").symlink_to(secret)
                policy, log_text = self._load(bridge, mode)
                self.assertEqual(policy.mode, "allowlist")
                self.assertIn("read_policy.txt rejected", log_text)
                self.assertNotIn(SECRET, log_text)
                self.assertNotIn(SECRET.lower(), log_text)

    def test_symlinked_contacts_directory_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bridge = self._bridge(td)
            elsewhere = Path(td) / "elsewhere"
            elsewhere.mkdir(mode=0o700)
            (elsewhere / "read_policy.txt").write_text("blocklist\n")
            (elsewhere / "read_policy.txt").chmod(0o600)
            (elsewhere / "blocked_chats.txt").write_text("+15551234567\n")
            (bridge / "contacts").rmdir()
            (bridge / "contacts").symlink_to(elsewhere)
            policy, log_text = self._load(bridge, "baked")
            self.assertEqual((policy.mode, policy.blocklist, policy.allowlist), ("allowlist", (), ()))
            self.assertIn("read_policy.txt rejected", log_text)

    def test_invalid_read_policy_value_is_never_logged(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bridge = self._bridge(td)
            policy_file = bridge / "contacts" / "read_policy.txt"
            policy_file.write_text(SECRET)
            policy_file.chmod(0o600)
            policy, log_text = self._load(bridge, "baked")
            self.assertEqual(policy.mode, "allowlist")
            self.assertIn("invalid read policy value", log_text)
            self.assertNotIn(SECRET.lower(), log_text)

    def test_unsafe_or_oversized_read_policy_fails_closed_in_baked_mode(self) -> None:
        for contents, file_mode in (("blocklist\n", 0o620), ("blocklist" + " " * 100, 0o600)):
            with self.subTest(file_mode=oct(file_mode)), tempfile.TemporaryDirectory() as td:
                bridge = self._bridge(td)
                policy_file = bridge / "contacts" / "read_policy.txt"
                policy_file.write_text(contents)
                policy_file.chmod(file_mode)
                policy, _ = self._load(bridge, "baked")
                self.assertEqual(policy.mode, "allowlist")

    def test_valid_read_policy_is_still_honored(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bridge = self._bridge(td)
            policy_file = bridge / "contacts" / "read_policy.txt"
            policy_file.write_text("Blocklist\n")
            policy_file.chmod(0o600)
            policy, _ = self._load(bridge, "baked")
            self.assertEqual(policy.mode, "blocklist")


def _write_stub(directory: Path, name: str, body: str) -> None:
    path = directory / name
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def _run_standard_install(root: Path, script: Path) -> tuple[subprocess.CompletedProcess, Path]:
    home = root / "home"
    home.mkdir()
    stubs = root / "stubs"
    stubs.mkdir()
    _write_stub(stubs, "uname", "echo Darwin\n")
    _write_stub(stubs, "xcode-select", "echo /Library/Developer\n")
    _write_stub(stubs, "codesign", "exit 0\n")
    _write_stub(stubs, "launchctl", '[[ "$1" == print ]] && exit 1; exit 0\n')
    _write_stub(
        stubs,
        "clang",
        f'printf "%s\\n" "$@" >> "{root}/clang.args"\n'
        'while [[ $# -gt 0 ]]; do [[ "$1" == -o ]] && : > "$2"; shift; done\n',
    )
    env = {"HOME": str(home), "PATH": f"{stubs}:/usr/bin:/bin", "IMESSAGE_PYTHON": "/usr/bin/python3"}
    result = subprocess.run(["bash", str(script)], capture_output=True, text=True, check=False, env=env)
    return result, home


def _clone(root: Path) -> Path:
    clone = root / "clone"
    shutil.copytree(
        REPO_ROOT, clone, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests", "docs")
    )
    return clone


@unittest.skipUnless(Path("/usr/bin/python3").exists(), "/usr/bin/python3 is required")
class StandardInstallerCodeRootTests(unittest.TestCase):
    def test_refuses_tampered_sources_in_a_clone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-install-") as td:
            root = Path(os.path.realpath(td))
            skill = _clone(root) / "skills" / "imessage-review"
            with (skill / "bin" / "send_gate.py").open("a") as handle:
                handle.write("#")
            result, home = _run_standard_install(root, skill / "install.sh")
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("do not match shared-core.json", result.stderr)
            self.assertFalse((home / "Library" / "Application Support").exists())

    def test_wrapper_runs_code_outside_the_bridge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-install-") as td:
            root = Path(os.path.realpath(td))
            bridge = root / "unrelated" / "bridge"
            (root / "shared-core.json").write_text("{}")  # manifest of an unrelated checkout
            boot = subprocess.run(
                ["bash", str(SKILL_ROOT / "bootstrap.sh"), str(bridge)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(boot.returncode, 0, boot.stderr)
            result, home = _run_standard_install(root, bridge / "install.sh")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            code_bin = home / "Library" / "Application Support" / "ClaudeCoworkIMessage" / "libexec" / "bin"
            baked = dict(
                arg[2:].split("=", 1) for arg in (root / "clang.args").read_text().splitlines()
                if arg.startswith(("-DHELPER_SCRIPT=", "-DSEND_GATE_SCRIPT=", "-DCONFIRM_HELPER="))
            )
            self.assertEqual(baked, {
                "HELPER_SCRIPT": f'"{code_bin}/helper.py"',
                "SEND_GATE_SCRIPT": f'"{code_bin}/send_gate.py"',
                "CONFIRM_HELPER": f'"{code_bin}/claude-cowork-imessage-confirm"',
            })
            for name in ("helper.py", "send_gate.py"):
                installed = code_bin / name
                self.assertEqual(installed.read_bytes(), (SKILL_ROOT / "bin" / name).read_bytes())
                self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o500)
            for path in (code_bin, code_bin.parent, code_bin.parent.parent):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)

            plist_path = home / "Library" / "LaunchAgents" / "com.jeffhuber.claudecowork-imessage.plist"
            with plist_path.open("rb") as handle:
                plist = plistlib.load(handle)
            self.assertEqual(plist["ProgramArguments"], [str(code_bin / "claude-cowork-imessage-helper")])
            self.assertEqual(plist["WatchPaths"], [str(bridge / "control" / "requests")])


class PythonProbeIsolationTests(unittest.TestCase):
    def test_probe_ignores_python_startup_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "ran"
            (Path(td) / "sitecustomize.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
            selector = SKILL_ROOT / "tools" / "select_python.sh"
            result = subprocess.run(
                ["bash", "-c", f'source "{selector}"; _imessage_python_is_supported "{sys.executable}"'],
                capture_output=True, text=True, check=False, cwd=td,
                env=dict(os.environ, PYTHONPATH=td),
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())


class HardenedInstallerSourceTrustTests(unittest.TestCase):

    def test_refuses_to_run_from_inside_the_bridge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-hardened-") as td:
            bridge = Path(os.path.realpath(td)) / "bridge"
            boot = subprocess.run(
                ["bash", str(SKILL_ROOT / "bootstrap.sh"), str(bridge)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(boot.returncode, 0, boot.stderr)
            for args in ([str(bridge)], []):
                with self.subTest(args=args):
                    env = dict(os.environ, CLAUDE_COWORK_IMESSAGE_BRIDGE=str(bridge))
                    result = subprocess.run(
                        ["bash", str(bridge / "install-hardened.sh"), *args],
                        capture_output=True, text=True, check=False, env=env,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("inside the bridge folder", result.stderr)

    def test_refuses_a_bridge_inside_the_source_clone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-hardened-") as td:
            clone = _clone(Path(os.path.realpath(td)))
            for bridge in (clone / "docs", clone / "skills" / "imessage-review" / "bin"):
                bridge.mkdir(exist_ok=True)
                with self.subTest(bridge=bridge):
                    result = subprocess.run(
                        ["bash", str(clone / "skills" / "imessage-review" / "install-hardened.sh"),
                         str(bridge)],
                        capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("must not be inside the source clone", result.stderr)

    def test_manifest_is_verified_before_any_sudo(self) -> None:
        script = (SKILL_ROOT / "install-hardened.sh").read_text()
        verify = script.index('-I "$SHARED_CORE_CHECKER" "$REPO_ROOT"')
        self.assertLess(verify, script.index("sudo -v"))
        self.assertLess(verify, script.index("sudo /usr/bin/install"))
        self.assertLess(script.index("inside the bridge folder"), script.index('source "$PYTHON_SELECTOR"'))
        self.assertNotIn("CLAUDE_COWORK_IMESSAGE_BRIDGE:-$SOURCE_ROOT", script)
        self.assertLess(script.index("not a bootstrapped bridge"), script.index('chmod 700 "$BRIDGE_ROOT"'))
        self.assertIn('"$HOME/Library/Application Support/ClaudeCoworkIMessage/libexec/bin"; do', script)

    @unittest.skipUnless(sys.platform == "darwin", "hardened installer runs on macOS only")
    def test_refuses_tampered_source_or_non_bridge_folder(self) -> None:
        for tamper, error in ((True, "do not match"), (False, "not a bootstrapped bridge")):
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory(prefix="claude-imessage-hardened-") as td:
                root = Path(os.path.realpath(td))
                clone = _clone(root)
                bridge = root / "bridge"
                bridge.mkdir(mode=0o700)
                if tamper:
                    with (clone / "skills" / "imessage-review" / "bin" / "helper.py").open("a") as handle:
                        handle.write("#")
                result = subprocess.run(
                    ["bash", str(clone / "skills" / "imessage-review" / "install-hardened.sh"), str(bridge)],
                    capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(error, result.stderr)
                self.assertNotIn("Requesting administrator access", result.stdout)
                self.assertFalse((bridge / "control").exists())


if __name__ == "__main__":
    unittest.main()
