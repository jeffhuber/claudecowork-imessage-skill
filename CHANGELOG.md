# Changelog

Notable changes are documented here. Releases use semantic versioning for the
plugin, skill, and helper. The bridge protocol has its own compatibility version
reported by the `status` action.

## Unreleased

- Security: `install.sh` installs code in `~/Library/Application Support/ClaudeCoworkIMessage/libexec`, not the bridge (re-grant FDA).
- Security: clone installs require a matching `shared-core.json` (hardened refuses the bridge); policy files are read without following symlinks and never logged.
- Security: read allowlists decide on the chat, so an allowlisted sender no longer opens unlisted group chats; review labels and send results show only allowlisted contact names; send dialogs name a contact only on an exact E.164/email match; the osascript send script carries the body and recipient as code points, never script text or argv; the automated-message regexes are bounded.
- Security: `configure_allowlist.py` feeds the policy to `sudo tee` on stdin instead of a user-writable staging file, and fails unless the installed content matches the requested entries.

## 1.4.8 - 2026-09-13

- Sync shared-core from grokbot-imessage-skill v1.4.8 (post-iMessage #54): fixed
  `configure_allowlist.py` to work with hardened install layout where the
  allowlist parent directory is root-owned; the tool now stages its tempfile in
  a user-owned private directory (under `/tmp`) instead of attempting to write
  to the root-owned config directory, while maintaining all security checks and
  using `sudo install` to atomically place the file in its final location;
  added pre-install and post-install symlink checks to prevent TOCTOU attacks;
  added validation tests for allowlist configuration with root-owned parent
  directories.

## 1.4.7 - 2026-09-13

- Sync shared-core from grokbot-imessage-skill v1.4.7 (post-iMessage #53): raised
  default snapshot size limit from 500 MB to 1024 MB (DEFAULT_SNAPSHOT_MAX_MB) to
  accommodate larger local chat.db files without manual override; improved group
  chat ID matching to prevent collision between "chat1234567890" group IDs and
  phone numbers ending in those digits (exact case-insensitive match required for
  group IDs, never via last-10 digits); allowlist/blocklist handling now checks
  group status independently for chat_id and sender before applying last-10 phone
  matching rules; updated helper.py docstring to accurately reflect in-memory
  snapshot implementation (SQLite backup API) rather than outdated tempfile
  description.

## 1.3.1 - 2026-09-12

- Restore shared-core parity with grokbot-imessage-skill v1.4.4: add snapshot
  size limit (DEFAULT_SNAPSHOT_MAX_MB = 500, overridable via IMESSAGE_SNAPSHOT_MAX_MB)
  with WAL-inclusive pre-backup check to prevent OOM on large databases; migrate
  to in-memory snapshots (eliminates same-UID tempfile exposure); FDA wrapper
  pass-through for IMESSAGE_SNAPSHOT_MAX_MB in both product and baked modes.

## 1.3.0 - 2026-08-16

- Bridge protocol 1.2: add the `list_chats` action, which enumerates threads
  with recent activity for policy discovery and never selects message bodies
  (a sentinel-body fixture asserts this); add worker-enforced bridge roles
  (`IMESSAGE_BRIDGE_ROLE`, default `host`) — `list_chats` is served only on a
  `manager` bridge, body-returning and send actions only on a `host` bridge,
  and unknown roles serve nothing; `status` reports `bridge_role` and
  `allowed_actions`. DIY installs are unaffected: nothing sets the role, so
  every existing action behaves as before.
- CORE-5a follow-ups (claudecowork #28, port of chatgpt #35): `read_policy.txt`
  applies the same uid/mode ownership check as `list_chats`; root-owned files
  satisfy `require_uid_owner` with defense-in-depth against unowned policy;
  `_load_send_gate()` validates ownership before import; env-plumbing re-import
  test uses `os.path.realpath()` for symlink-safe comparison.
- CORE-8: align Claude helper parity with chatgpt-codex and grokbot-imessage-skill
  for shared-core coordination.
- CORE-6: per-bridge flock in `helper.py` main() for safe concurrent operation
  when multiple bridges exist on one host.
- CORE-5b: role gating, `send_policy.txt`, manager bridges run without nonces.
- CORE-5a: product-mode environment and paths validated before every helper invocation.
- CORE-4: product seal validation during wrapper setup.
- CORE-3: product-mode path derivation parity.
- CORE-2: product-mode wrapper parity.
- Fix attributedBody span decoding for messages with rich text formatting.

## 1.2.2 - 2026-08-14

- Harden hardened-install Python selection by validating interpreter ownership
  and path permissions before executing a compatibility probe.
- Report shell-only `chat.db` access accurately in `doctor.py`; the wrapper's Full
  Disk Access remains verified by the smoke test.
- Pin setup-python by commit and prevent release checkout credential persistence.
- Add a supported-interpreter test entrypoint and announcement-ready install,
  upgrade, release-integrity, and host-support documentation.
- Require a GitHub-verified signed tag and draft-first publication for immutable
  release assets.
- Make repeated Claude bridge bootstraps atomically replace the helper's
  intentionally read-only installed files while rejecting unsafe destinations.

## 1.2.1 - 2026-08-13

- Select and validate one supported Python interpreter for installer tasks and
  the FDA wrapper, even when an older `python3` appears first on `PATH`.
- Fail closed on an invalid `IMESSAGE_PYTHON`; hardened installs require a
  root-owned interpreter path that another user process cannot replace.
- Validate one deterministic ISO-dated changelog heading during release checks.

## 1.2.0 - 2026-08-13

- Clarify standard and hardened installation as an explicit threat-model choice.
- Add a deterministic shared-core manifest and CI check for security parity
  with the Grok Bot and ChatGPT/Codex sibling repositories.
- Fail closed when `IMESSAGE_BRIDGE_DIR` is empty (the retired `~/cowork-imessage`
  default no longer falls through silently).
- Document standard installation as the default-recommended posture in README;
  hardened remains available for organizations requiring defense-in-depth.
- Bridge protocol remains at 1.1 (no changes).

## 1.1.1 - 2026-08-12

- Rename wrapper source from `cowork_imessage_helper.c` to `imessage_helper.c`.
- Export `IMESSAGE_BRIDGE_DIR`; keep `COWORK_IMESSAGE_BRIDGE_DIR` as a one-release alias.
- Refuse the retired `~/cowork-imessage` send-gate default; `COWORK_IMESSAGE_BRIDGE_DIR` is now required.
- Document three-host coexistence (Grok Bot, Claude Cowork, ChatGPT/Codex).
- Lead with standard install in README (hardened is optional, not default-recommended).
- Add native send-confirmation dialog screenshot to documentation.

## 1.1.0 - 2026-08-12

- Give Claude Cowork an independent LaunchAgent, plist, wrapper, confirmation
  helper, and hardened product root so it can run beside Grok Bot.
- Add native, fail-closed full-message confirmation before every send.
- Restrict outbound recipients to individual phone numbers and conservative
  ASCII email addresses; group identifiers and names are rejected.
- Add private atomic request, response, log, and nonce handling with bounded
  retention and no-follow runtime path validation.
- Use SQLite's online backup API for consistent snapshots of Messages data.
- Open completed Messages snapshots as immutable, read-only databases so
  WAL-marked snapshots do not require writable `-wal` or `-shm` sidecars.
- Add `status`, a non-destructive doctor, protocol compatibility reporting,
  tests, CI, and checksummed source/plugin release artifacts.
- Add an optional hardened install with root-owned executable code, wrapper
  validation of every loaded component, and a root-owned default-deny read
  allowlist.
- Migrate the old shared LaunchAgent only when its plist points to the exact
  Claude installation being upgraded.

## 0.4.0 - 2026-04-18

- Add a helper-side, single-use nonce gate bound to the exact send preview.

## 0.3.0 - 2026-04-18

- Add plain-text iMessage and SMS sending through Messages AppleScript.

## 0.2.0 - 2026-04-17

- Initial public read, search, triage, redaction, and privacy controls.
