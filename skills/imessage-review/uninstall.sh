#!/bin/bash
# uninstall.sh — remove the Claude Cowork iMessage LaunchAgent.
#
# Removes the per-user code root. Leaves files under bin/, control/, and
# contacts/ in place so any captured data is preserved. Also leaves the FDA
# grant — you must remove that manually in System Settings -> Privacy &
# Security -> Full Disk Access.

set -euo pipefail

LABEL="com.jeffhuber.claudecowork-imessage"
PLIST_DEST="$HOME/Library/LaunchAgents/$LABEL.plist"
CODE_ROOT="$HOME/Library/Application Support/ClaudeCoworkIMessage/libexec"

if launchctl print "gui/$UID/$LABEL" >/dev/null 2>&1; then
    launchctl bootout "gui/$UID/$LABEL" || true
    echo "  launchd agent unloaded"
fi

if [[ -f "$PLIST_DEST" ]]; then
    rm -f "$PLIST_DEST"
    echo "  removed $PLIST_DEST"
fi

# Remove only the files install.sh puts there; never recurse into the tree.
if [[ -d "$CODE_ROOT/bin" && ! -L "$(dirname "$CODE_ROOT")" && ! -L "$CODE_ROOT" &&
    ! -L "$CODE_ROOT/bin" ]]; then
    for name in helper.py send_gate.py claude-cowork-imessage-helper \
        claude-cowork-imessage-confirm; do
        if [[ -f "$CODE_ROOT/bin/$name" && ! -L "$CODE_ROOT/bin/$name" ]]; then
            rm -f "$CODE_ROOT/bin/$name"
        fi
    done
    [[ -L "$CODE_ROOT/bin/__pycache__" ]] || rm -f "$CODE_ROOT/bin/__pycache__"/send_gate.*.pyc
    rmdir "$CODE_ROOT/bin/__pycache__" "$CODE_ROOT/bin" "$CODE_ROOT" 2>/dev/null || true
    echo "  removed installed code from $CODE_ROOT"
fi

cat <<EOF

Uninstalled the launchd agent.

To fully remove the helper:
  - Delete this folder.
  - Open System Settings -> Privacy & Security -> Full Disk Access and
    revoke 'claude-cowork-imessage-helper'.
EOF
