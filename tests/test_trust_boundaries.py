"""Regression tests: code and policy the FDA helper trusts never come from the bridge."""

from __future__ import annotations

import json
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
    def _load(self, bridge: Path, mode: str, override: str = "runtime") -> tuple[object, str]:
        contacts = bridge / "contacts"
        log_path = bridge / "control" / "log.txt"
        env = dict(os.environ, COWORK_IMESSAGE_READ_POLICY=override)
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.multiple(
            helper, WRAPPER_MODE=mode, BRIDGE_ROOT=bridge, LOG_PATH=log_path, POLICY_ROOT=contacts,
            READ_POLICY_PATH=contacts / "read_policy.txt", BLOCKLIST_PATH=contacts / "blocked_chats.txt",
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
            policy, _ = self._load(bridge, "baked", override="blocklist")
            self.assertEqual((policy.mode, policy.blocklist), ("allowlist", ()))

    def test_unsafe_blocklist_fails_closed_and_is_checked_before_reading(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bridge = self._bridge(td)
            (bridge / "contacts").rename(bridge / "gone")
            self.assertEqual(self._load(bridge, "baked", override="blocklist")[0].mode, "allowlist")
            (bridge / "gone").rename(bridge / "contacts")
            (bridge / "contacts" / "blocked_chats.txt").symlink_to(Path(td) / "elsewhere")
            policy, _ = self._load(bridge, "baked", override="blocklist")
            self.assertEqual((policy.mode, policy.blocklist, policy.allowlist), ("allowlist", (), ()))
            (bridge / "contacts" / "allowed_chats.txt").write_text("+15551234567\n")
            (bridge / "contacts" / "allowed_chats.txt").chmod(0o620)
            with mock.patch.object(helper, "log"), mock.patch.object(helper.os, "read", side_effect=AssertionError):
                self.assertEqual(helper._load_list(bridge / "contacts" / "allowed_chats.txt", require_uid_owner=True), ())

    def test_unsafe_read_policy_fails_closed_but_keeps_blocklist(self) -> None:
        cases = (("blocklist\n", 0o620, "allowlist"), ("blocklist" + " " * 100, 0o600, "allowlist"),
                 (b"\xff", 0o600, "allowlist"), (SECRET, 0o600, "allowlist"), ("Blocklist\n", 0o600, "blocklist"))
        for contents, file_mode, expected in cases:
            with self.subTest(contents=contents), tempfile.TemporaryDirectory() as td:
                bridge = self._bridge(td)
                policy_file = bridge / "contacts" / "read_policy.txt"
                policy_file.write_bytes(contents if isinstance(contents, bytes) else contents.encode())
                policy_file.chmod(file_mode)
                (bridge / "contacts" / "blocked_chats.txt").write_text("+15551234567\n")
                policy, log_text = self._load(bridge, "baked")
                self.assertEqual((policy.mode, policy.blocklist), (expected, ("+15551234567",)))
                self.assertNotIn(SECRET.lower(), log_text)

    def test_unsafe_blocklist_fails_closed_for_send_preview_and_send(self) -> None:
        for kind in ("symlink", "fifo"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as td:
                bridge = self._bridge(td)
                blocked_path = bridge / "contacts" / "blocked_chats.txt"
                if kind == "symlink":
                    blocked_path.symlink_to(Path(td) / "elsewhere")
                else:
                    os.mkfifo(blocked_path, 0o600)
                policy, _ = self._load(bridge, "baked", override="blocklist")
                self.assertTrue(policy.blocklist_unavailable)
                self.assertTrue(helper.is_blocked("+14155551234", "+14155551234", policy))
                with mock.patch.object(helper, "is_send_policy_enabled", return_value=True), \
                        mock.patch.object(helper, "mint_send_nonce", return_value="nonce-1"), \
                        mock.patch.object(helper, "consume_send_nonce", side_effect=AssertionError("must block before nonce")):
                    preview = helper.action_send_preview(
                        {"to": "+14155551234", "text": "hello"},
                        None,
                        {"+14155551234": "Alice"},
                        policy,
                    )
                    self.assertTrue(preview["preview"]["blocked"])
                    self.assertEqual(preview["preview"]["resolved_name"], "")
                    with self.assertRaisesRegex(ValueError, "refusing to send"):
                        helper.action_send(
                            {"to": "+14155551234", "text": "hello", "send_nonce": "nonce-1"},
                            None,
                            {"+14155551234": "Alice"},
                            policy,
                        )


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
    shutil.copytree(REPO_ROOT, clone, ignore=shutil.ignore_patterns(".git", "__pycache__", "tests", "docs"))
    return clone


@unittest.skipUnless(Path("/usr/bin/python3").exists(), "/usr/bin/python3 is required")
class StandardInstallerCodeRootTests(unittest.TestCase):
    def test_refuses_tampered_or_unlisted_sources_in_a_clone(self) -> None:
        for case in ("tamper", "unlist", "no-manifest"):
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="claude-imessage-") as td:
                root = Path(os.path.realpath(td))
                clone = _clone(root)
                skill = clone / "skills" / "imessage-review"
                if case == "no-manifest":
                    (clone / "shared-core.json").unlink()
                if case == "unlist":
                    manifest = json.loads((clone / "shared-core.json").read_text())
                    manifest["files"] = [f for f in manifest["files"] if not f["path"].endswith("send_gate.py")]
                    (clone / "shared-core.json").write_text(json.dumps(manifest))
                with (skill / "bin" / "send_gate.py").open("a") as handle:
                    handle.write("#")
                result, home = _run_standard_install(root, skill / "install.sh")
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("do not match shared-core.json", result.stderr)
                self.assertFalse((home / "Library" / "Application Support").exists())

    def test_doctor_standard_defaults_to_the_libexec_code_root(self) -> None:
        libexec = "{td}/Library/Application Support/ClaudeCoworkIMessage/libexec"
        for extra in (["--standard"], [], ["--code-root", libexec]):
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as td:
                args = ["--bridge", td, *[arg.format(td=td) for arg in extra], "--json", "--skip-launchd", "--skip-codesign", "--skip-chat-db"]
                report = json.loads(subprocess.run([sys.executable, str(SKILL_ROOT / "tools" / "doctor.py"), *args],
                                                   capture_output=True, text=True, env=dict(os.environ, HOME=td)).stdout)
                self.assertEqual(report["architecture"], "standard")
                self.assertTrue(report["checks"]["code_root"]["detail"].startswith(libexec.format(td=td) + " "))

    def test_wrapper_runs_code_outside_the_bridge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-install-") as td:
            root = Path(os.path.realpath(td))
            bridge = root / "unrelated" / "bridge"
            (root / "shared-core.json").write_text("{}")  # manifest of an unrelated checkout
            boot = subprocess.run(["bash", str(SKILL_ROOT / "bootstrap.sh"), str(bridge)], capture_output=True, text=True)
            self.assertEqual(boot.returncode, 0, boot.stderr)
            result, home = _run_standard_install(root, bridge / "install.sh")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            code_bin = home / "Library" / "Application Support" / "ClaudeCoworkIMessage" / "libexec" / "bin"
            baked = dict(
                arg[2:].split("=", 1) for arg in (root / "clang.args").read_text().splitlines()
                if arg.startswith(("-DHELPER_SCRIPT=", "-DSEND_GATE_SCRIPT=", "-DCONFIRM_HELPER="))
            )
            names = {"HELPER_SCRIPT": "helper.py", "SEND_GATE_SCRIPT": "send_gate.py", "CONFIRM_HELPER": "claude-cowork-imessage-confirm"}
            self.assertEqual(baked, {key: f'"{code_bin}/{name}"' for key, name in names.items()})
            for name in ("helper.py", "send_gate.py"):
                installed = code_bin / name
                self.assertEqual(installed.read_bytes(), (SKILL_ROOT / "bin" / name).read_bytes())
                self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o500)
            for path in (code_bin, code_bin.parent, code_bin.parent.parent):
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
            plist_path = home / "Library" / "LaunchAgents" / "com.jeffhuber.claudecowork-imessage.plist"
            plist = plistlib.loads(plist_path.read_bytes())
            self.assertEqual(plist["ProgramArguments"], [str(code_bin / "claude-cowork-imessage-helper")])
            self.assertEqual(plist["WatchPaths"], [str(bridge / "control" / "requests")])


class PythonProbeIsolationTests(unittest.TestCase):
    def test_probe_ignores_python_startup_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "ran"
            (Path(td) / "sitecustomize.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
            selector = SKILL_ROOT / "tools" / "select_python.sh"
            result = subprocess.run(["bash", "-c", f'source "{selector}"; _imessage_python_is_supported "{sys.executable}"'],
                                    capture_output=True, text=True, cwd=td, env=dict(os.environ, PYTHONPATH=td))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(marker.exists())


class HardenedInstallerSourceTrustTests(unittest.TestCase):
    def test_refuses_to_run_from_inside_the_bridge(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-hardened-") as td:
            bridge = Path(os.path.realpath(td)) / "bridge"
            boot = subprocess.run(["bash", str(SKILL_ROOT / "bootstrap.sh"), str(bridge)], capture_output=True, text=True)
            self.assertEqual(boot.returncode, 0, boot.stderr)
            for args in ([str(bridge)], []):
                with self.subTest(args=args):
                    result = subprocess.run(["bash", str(bridge / "install-hardened.sh"), *args], capture_output=True, text=True,
                                            env=dict(os.environ, CLAUDE_COWORK_IMESSAGE_BRIDGE=str(bridge)))
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("inside the bridge folder", result.stderr)

    def test_refuses_a_bridge_inside_the_source_clone(self) -> None:
        with tempfile.TemporaryDirectory(prefix="claude-imessage-hardened-") as td:
            clone = _clone(Path(os.path.realpath(td)))
            for bridge in (clone / "docs", clone / "skills" / "imessage-review" / "bin"):
                bridge.mkdir(exist_ok=True)
                with self.subTest(bridge=bridge):
                    script = clone / "skills" / "imessage-review" / "install-hardened.sh"
                    result = subprocess.run(["bash", str(script), str(bridge)], capture_output=True, text=True)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("must not be inside the source clone", result.stderr)

    def test_manifest_is_verified_before_any_sudo(self) -> None:
        script = (SKILL_ROOT / "install-hardened.sh").read_text()
        verify = script.index('-I "$SHARED_CORE_CHECKER" "$REPO_ROOT"')
        self.assertLess(verify, script.index("sudo -v"))
        self.assertLess(verify, script.index("sudo /usr/bin/install"))
        self.assertLess(script.index("inside the bridge folder"), script.index('source "$PYTHON_SELECTOR"'))
        self.assertLess(script.index("not a bootstrapped bridge"), script.index('chmod 700 "$BRIDGE_ROOT"'))
        self.assertIn('ClaudeCoworkIMessage/libexec/bin"/claude-cowork-imessage-{helper,confirm}; do', script)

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
                script = clone / "skills" / "imessage-review" / "install-hardened.sh"
                result = subprocess.run(["bash", str(script), str(bridge)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(error, result.stderr)
                self.assertNotIn("Requesting administrator access", result.stdout)
                self.assertFalse((bridge / "control").exists())


if __name__ == "__main__":
    unittest.main()
