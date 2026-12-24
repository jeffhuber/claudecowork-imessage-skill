#!/bin/bash
# Install trusted code root-owned and keep request/response state user-owned.
# Run from a fresh clone, never the bridge: ./install-hardened.sh "<bridge folder>"

set -euo pipefail
PATH="/usr/bin:/bin:/usr/sbin:/sbin"
export PATH

if [[ "$EUID" -eq 0 ]]; then
    echo "Error: run this script as your normal user; it invokes sudo narrowly." >&2
    exit 1
fi

SOURCE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
REPO_ROOT="$(cd "$SOURCE_ROOT/../.." && pwd -P)"
SHARED_CORE_MANIFEST="$REPO_ROOT/shared-core.json"
SHARED_CORE_CHECKER="$REPO_ROOT/tools/check_shared_core.py"
PRODUCT_ROOT="/Library/Application Support/ClaudeCoworkIMessage"
USER_ROOT="$PRODUCT_ROOT/users/$UID"
CODE_ROOT="$USER_ROOT/libexec"
CONFIG_ROOT="$USER_ROOT/config"
# Cowork must be able to see the bridge, so the bridge is untrusted input:
# code installed as root must never be read from it.
BRIDGE_ROOT="${1:-${CLAUDE_COWORK_IMESSAGE_BRIDGE:-}}"
if [[ -z "$BRIDGE_ROOT" ]]; then
    echo "Usage: $0 <bridge folder>  (run from a fresh clone of this repository)" >&2
    exit 2
fi
if [[ -L "$BRIDGE_ROOT" || ! -d "$BRIDGE_ROOT" ]]; then
    echo "Error: bridge must be an existing directory, not a symlink: $BRIDGE_ROOT" >&2
    exit 1
fi
BRIDGE_ROOT="$(cd "$BRIDGE_ROOT" && pwd -P)"
# macOS volumes are usually case-insensitive: compare paths case-insensitively.
shopt -s nocasematch
case "$SOURCE_ROOT/" in
    "$BRIDGE_ROOT"/*)
        echo "Error: refusing to install trusted code from inside the bridge folder." >&2
        echo "Cowork can modify files there. Run this installer from a fresh clone:" >&2
        echo "  git clone https://github.com/jeffhuber/claudecowork-imessage-skill \"\$HOME/claudecowork-imessage-source\"" >&2
        echo "  \"\$HOME/claudecowork-imessage-source/skills/imessage-review/install-hardened.sh\" \"$BRIDGE_ROOT\"" >&2
        exit 1
        ;;
esac
case "$BRIDGE_ROOT/" in
    "$REPO_ROOT"/*)
        echo "Error: the bridge folder must not be inside the source clone: $BRIDGE_ROOT" >&2
        exit 1
        ;;
esac
shopt -u nocasematch
if [[ "$(uname)" != "Darwin" ]]; then
    echo "Error: the hardened installer only runs on macOS." >&2
    exit 1
fi
PLIST_TEMPLATE="$SOURCE_ROOT/com.jeffhuber.claudecowork-imessage.plist.template"
PLIST_DEST="$HOME/Library/LaunchAgents/com.jeffhuber.claudecowork-imessage.plist"
LABEL="com.jeffhuber.claudecowork-imessage"
LEGACY_LABEL="com.user.cowork-imessage"
LEGACY_PLIST="$HOME/Library/LaunchAgents/$LEGACY_LABEL.plist"
LEGACY_WRAPPER="$BRIDGE_ROOT/bin/cowork-imessage-helper"
LEGACY_MIGRATOR="$SOURCE_ROOT/tools/migrate_legacy_launchagent.py"
PYTHON_SELECTOR="$SOURCE_ROOT/tools/select_python.sh"
ALLOWLIST="$CONFIG_ROOT/allowed_chats.txt"
CURRENT_USER="$(id -un)"
BUILD_DIR="$(mktemp -d -t claude-cowork-imessage-build.XXXXXX)"
trap 'rm -rf "$BUILD_DIR"' EXIT

if [[ ! -f "$PYTHON_SELECTOR" || -L "$PYTHON_SELECTOR" ]]; then
    echo "Error: missing regular Python selector: $PYTHON_SELECTOR" >&2
    exit 1
fi
# shellcheck source=skills/imessage-review/tools/select_python.sh
source "$PYTHON_SELECTOR"

require_safe_runtime_entry() {
    local path="$1"
    local kind="$2"
    if [[ -L "$path" ]]; then
        echo "Error: refusing symlinked runtime path: $path" >&2
        exit 1
    fi
    if [[ -e "$path" && "$kind" == "directory" && ! -d "$path" ]]; then
        echo "Error: expected a runtime directory: $path" >&2
        exit 1
    fi
    if [[ -e "$path" && "$kind" == "file" && ! -f "$path" ]]; then
        echo "Error: expected a regular runtime file: $path" >&2
        exit 1
    fi
}

for cmd in clang codesign launchctl sudo; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Error: required command not found: $cmd" >&2
        exit 1
    fi
done
if ! xcode-select -p >/dev/null 2>&1; then
    echo "Error: install Xcode Command Line Tools with xcode-select --install" >&2
    exit 1
fi
if ! PYTHON3_PATH="$(find_supported_python 1)"; then
    echo "Error: hardened mode requires a trusted Python 3.9 or newer" >&2
    echo "with dir_fd support. Its file and parents must be root-owned and protected." >&2
    echo "IMESSAGE_PYTHON, when set, must be an absolute trusted path." >&2
    exit 1
fi
if ! hardened_python_is_trusted "$PYTHON3_PATH"; then
    echo "Error: hardened mode requires a root-owned Python interpreter" >&2
    echo "whose file and parent directories are not symlinks or group/world-writable." >&2
    echo "Use /usr/bin/python3, provide a trusted IMESSAGE_PYTHON path, or run ./install.sh." >&2
    exit 1
fi

for path in \
    "$SHARED_CORE_MANIFEST" \
    "$SHARED_CORE_CHECKER" \
    "$SOURCE_ROOT/bin/helper.py" \
    "$SOURCE_ROOT/bin/send_gate.py" \
    "$SOURCE_ROOT/bin/imessage_helper.c" \
    "$SOURCE_ROOT/bin/confirm_imessage_send.m" \
    "$SOURCE_ROOT/tools/doctor.py" \
    "$SOURCE_ROOT/tools/configure_allowlist.py" \
    "$PYTHON_SELECTOR" \
    "$LEGACY_MIGRATOR" \
    "$SOURCE_ROOT/contacts/blocked_chats.txt.template" \
    "$SOURCE_ROOT/contacts/allowed_chats.txt.template" \
    "$PLIST_TEMPLATE"; do
    if [[ ! -f "$path" ]]; then
        echo "Error: missing source file: $path" >&2
        exit 1
    fi
done

# Refuse to continue unless the helper, send gate, wrapper, and dialog sources
# match the reviewed shared-core SHA-256 manifest.
if ! "$PYTHON3_PATH" -I - "$SHARED_CORE_MANIFEST" <<'PYCHECK' ||
import json, sys
required = {
    f"skills/imessage-review/bin/{name}"
    for name in ("helper.py", "send_gate.py", "imessage_helper.c", "confirm_imessage_send.m")
}
with open(sys.argv[1], encoding="utf-8") as handle:
    listed = {entry.get("path") for entry in json.load(handle).get("files", [])}
raise SystemExit(0 if required <= listed else 1)
PYCHECK
    ! "$PYTHON3_PATH" -I "$SHARED_CORE_CHECKER" "$REPO_ROOT" >/dev/null; then
    echo "Error: source files do not match $SHARED_CORE_MANIFEST; refusing to install." >&2
    echo "Re-clone the repository and run the installer from the fresh clone." >&2
    exit 1
fi

if [[ "$BRIDGE_ROOT" == / || "$BRIDGE_ROOT" -ef "$HOME" || ! -d "$BRIDGE_ROOT/contacts" ]]; then
    echo "Error: not a bootstrapped bridge folder (no contacts/): $BRIDGE_ROOT" >&2
    exit 1
fi
for path in "$BRIDGE_ROOT/control" "$BRIDGE_ROOT/control/requests" \
    "$BRIDGE_ROOT/control/responses" "$BRIDGE_ROOT/contacts"; do
    require_safe_runtime_entry "$path" directory
done
for path in "$BRIDGE_ROOT/control/log.txt" \
    "$BRIDGE_ROOT/contacts/blocked_chats.txt" \
    "$BRIDGE_ROOT/contacts/read_policy.txt"; do
    require_safe_runtime_entry "$path" file
done
mkdir -p "$BRIDGE_ROOT/control/requests" "$BRIDGE_ROOT/control/responses" \
    "$BRIDGE_ROOT/contacts"
touch "$BRIDGE_ROOT/control/log.txt"
chmod 700 "$BRIDGE_ROOT" "$BRIDGE_ROOT/control" \
    "$BRIDGE_ROOT/control/requests" "$BRIDGE_ROOT/control/responses" \
    "$BRIDGE_ROOT/contacts"
chmod 600 "$BRIDGE_ROOT/control/log.txt"

if [[ ! -f "$BRIDGE_ROOT/contacts/blocked_chats.txt" ]]; then
    cp "$SOURCE_ROOT/contacts/blocked_chats.txt.template" \
        "$BRIDGE_ROOT/contacts/blocked_chats.txt"
fi
printf 'allowlist\n' > "$BRIDGE_ROOT/contacts/read_policy.txt"
chmod 600 "$BRIDGE_ROOT/contacts/blocked_chats.txt" \
    "$BRIDGE_ROOT/contacts/read_policy.txt"

echo "Requesting administrator access for the root-owned code and policy..."
sudo -v
sudo /usr/bin/install -d -o root -g wheel -m 755 \
    "$PRODUCT_ROOT" "$PRODUCT_ROOT/users" "$USER_ROOT" "$CODE_ROOT" \
    "$CODE_ROOT/bin" "$CODE_ROOT/tools" "$CONFIG_ROOT"
if [[ -L "$ALLOWLIST" ]]; then
    echo "Error: hardened allowlist must not be a symlink: $ALLOWLIST" >&2
    exit 1
fi
if [[ ! -e "$ALLOWLIST" ]]; then
    sudo /usr/bin/install -o root -g wheel -m 600 \
        "$SOURCE_ROOT/contacts/allowed_chats.txt.template" "$ALLOWLIST"
fi
if ! "$PYTHON3_PATH" -I - "$ALLOWLIST" <<'PYCHECK'; then
import os
import stat
import sys

metadata = os.lstat(sys.argv[1])
valid = stat.S_ISREG(metadata.st_mode) and metadata.st_uid == 0
valid = valid and not metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
raise SystemExit(0 if valid else 1)
PYCHECK
    echo "Error: existing hardened allowlist is not a protected root-owned file." >&2
    exit 1
fi
if ! sudo /bin/chmod -N "$ALLOWLIST" 2>/dev/null; then
    echo "  no existing ACL to clear"
fi
sudo /bin/chmod +a "user:$CURRENT_USER allow read" "$ALLOWLIST"

clang -Wall -Wextra -Werror -fobjc-arc \
    -framework AppKit -framework Foundation \
    -o "$BUILD_DIR/claude-cowork-imessage-confirm" "$SOURCE_ROOT/bin/confirm_imessage_send.m"

clang -Wall -Wextra -Werror -O2 \
    -DHELPER_SCRIPT="\"$CODE_ROOT/bin/helper.py\"" \
    -DSEND_GATE_SCRIPT="\"$CODE_ROOT/bin/send_gate.py\"" \
    -DCONFIRM_HELPER="\"$CODE_ROOT/bin/claude-cowork-imessage-confirm\"" \
    -DBRIDGE_ROOT="\"$BRIDGE_ROOT\"" \
    -DPYTHON_INTERPRETER="\"$PYTHON3_PATH\"" \
    -DEXPECTED_CODE_UID=0 \
    -DREAD_POLICY_MODE='"allowlist"' \
    -DREAD_ALLOWLIST_PATH="\"$ALLOWLIST\"" \
    -DREQUIRE_ROOT_POLICY=1 \
    -DHELPER_DISPLAY_NAME='"claude-cowork-imessage-helper"' \
    -DHOST_DISPLAY_NAME='"Claude Cowork"' \
    -o "$BUILD_DIR/claude-cowork-imessage-helper" \
    "$SOURCE_ROOT/bin/imessage_helper.c"

CODESIGN_IDENTITY="${CODESIGN_IDENTITY:--}"
SIGN_ARGS=(--force --sign "$CODESIGN_IDENTITY" --options runtime)
if [[ "$CODESIGN_IDENTITY" != "-" ]]; then
    SIGN_ARGS+=(--timestamp)
fi
codesign "${SIGN_ARGS[@]}" "$BUILD_DIR/claude-cowork-imessage-helper"
codesign "${SIGN_ARGS[@]}" "$BUILD_DIR/claude-cowork-imessage-confirm"

sudo /usr/bin/install -o root -g wheel -m 444 \
    "$SOURCE_ROOT/bin/helper.py" "$CODE_ROOT/bin/helper.py"
sudo /usr/bin/install -o root -g wheel -m 444 \
    "$SOURCE_ROOT/bin/send_gate.py" "$CODE_ROOT/bin/send_gate.py"
sudo /usr/bin/install -o root -g wheel -m 444 \
    "$SOURCE_ROOT/bin/imessage_helper.c" "$CODE_ROOT/bin/imessage_helper.c"
sudo /usr/bin/install -o root -g wheel -m 444 \
    "$SOURCE_ROOT/bin/confirm_imessage_send.m" "$CODE_ROOT/bin/confirm_imessage_send.m"
sudo /usr/bin/install -o root -g wheel -m 555 \
    "$BUILD_DIR/claude-cowork-imessage-helper" "$CODE_ROOT/bin/claude-cowork-imessage-helper"
sudo /usr/bin/install -o root -g wheel -m 555 \
    "$BUILD_DIR/claude-cowork-imessage-confirm" "$CODE_ROOT/bin/claude-cowork-imessage-confirm"
sudo /usr/bin/install -o root -g wheel -m 555 \
    "$SOURCE_ROOT/tools/doctor.py" "$CODE_ROOT/tools/doctor.py"
sudo /usr/bin/install -o root -g wheel -m 555 \
    "$SOURCE_ROOT/tools/configure_allowlist.py" "$CODE_ROOT/tools/configure_allowlist.py"

mkdir -p "$(dirname "$PLIST_DEST")"
"$PYTHON3_PATH" -I - "$CODE_ROOT" "$BRIDGE_ROOT" "$PLIST_DEST" "$PLIST_TEMPLATE" <<'PYGEN'
import sys
import xml.etree.ElementTree as ET

code_root, bridge_root, destination, template = sys.argv[1:]
tree = ET.parse(template)
for element in tree.getroot().iter("string"):
    if element.text:
        element.text = element.text.replace("{{CODE_ROOT}}", code_root)
        element.text = element.text.replace("{{BRIDGE_ROOT}}", bridge_root)
tree.write(destination, encoding="UTF-8", xml_declaration=True)
PYGEN
chmod 644 "$PLIST_DEST"

if [[ -e "$LEGACY_PLIST" || -L "$LEGACY_PLIST" ]]; then
    if "$PYTHON3_PATH" -I "$LEGACY_MIGRATOR" \
        --plist "$LEGACY_PLIST" \
        --program "$LEGACY_WRAPPER" \
        --watch "$BRIDGE_ROOT/control/requests"; then
        if launchctl print "gui/$UID/$LEGACY_LABEL" >/dev/null 2>&1; then
            launchctl bootout "gui/$UID/$LEGACY_LABEL"
        fi
        rm -f "$LEGACY_PLIST"
        echo "  migrated this Claude install from legacy label $LEGACY_LABEL"
    else
        echo "  retained legacy $LEGACY_LABEL because it belongs to another install"
    fi
elif launchctl print "gui/$UID/$LEGACY_LABEL" >/dev/null 2>&1; then
    echo "  legacy $LEGACY_LABEL is loaded without a verifiable plist; left untouched"
fi

if launchctl print "gui/$UID/$LABEL" >/dev/null 2>&1; then
    launchctl bootout "gui/$UID/$LABEL"
fi
launchctl bootstrap "gui/$UID" "$PLIST_DEST"
launchctl enable "gui/$UID/$LABEL"

# Older standard installs built an FDA wrapper in the bridge or per-user libexec; remove it.
for stale_bin in "$BRIDGE_ROOT/bin" "$HOME/Library/Application Support/ClaudeCoworkIMessage/libexec/bin"; do
    [[ -L "$stale_bin" ]] && continue
    for stale in "$stale_bin/claude-cowork-imessage-helper" "$stale_bin/claude-cowork-imessage-confirm"; do
        if [[ -f "$stale" && ! -L "$stale" ]]; then
            rm -f "$stale"
            echo "  removed old standard-install binary $stale (revoke its old FDA entry)"
        fi
    done
done

cat <<EOF

Hardened install complete.

Trusted code (root-owned): $CODE_ROOT
Runtime bridge (user-owned): $BRIDGE_ROOT
Read policy: root-owned allowlist (default-deny)

Add an allowed contact before reading:
  "$PYTHON3_PATH" "$CODE_ROOT/tools/configure_allowlist.py" add +15551234567

Grant Full Disk Access to:
  $CODE_ROOT/bin/claude-cowork-imessage-helper

Then verify:
  "$PYTHON3_PATH" "$CODE_ROOT/tools/doctor.py" --bridge "$BRIDGE_ROOT" --code-root "$CODE_ROOT"
EOF
