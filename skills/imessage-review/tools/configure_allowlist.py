#!/usr/bin/env python3
"""Safely list or update the hardened install's root-owned read allowlist."""

from __future__ import annotations

import argparse
import os
import pwd
import re
import stat
import subprocess
from pathlib import Path


PRODUCT_ROOT = Path("/Library/Application Support/ClaudeCoworkIMessage")
HEADER = "# Root-owned read allowlist. Managed by configure_allowlist.py.\n"
PHONE_RE = re.compile(r"^[ (]*(?:\+[ (]*)?[0-9][0-9().\- ]*$")
EMAIL_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
EMAIL_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
EMAIL_RE = re.compile(
    rf"^{EMAIL_ATOM}(?:\.{EMAIL_ATOM})*@{EMAIL_LABEL}(?:\.{EMAIL_LABEL})+$"
)
CHAT_RE = re.compile(r"^chat[A-Za-z0-9;_+.-]+$")


def allowlist_path() -> Path:
    return PRODUCT_ROOT / "users" / str(os.getuid()) / "config" / "allowed_chats.txt"


def validate_entry(value: str) -> str:
    entry = value.strip()
    if not entry or len(entry) > 200 or any(ord(char) < 32 for char in entry):
        raise ValueError("entry must be 1..200 characters with no control characters")
    if PHONE_RE.fullmatch(entry):
        if _phone_has_country(entry):
            return entry
        raise ValueError(
            "phone numbers outside the US/Canada need a country code, e.g. +44 7700 900123"
        )
    if EMAIL_RE.fullmatch(entry) or CHAT_RE.fullmatch(entry):
        return entry
    raise ValueError("entry must be a phone number, email address, or chat identifier")


def _phone_has_country(entry: str) -> bool:
    """Mirror helper._phone_e164: +CC/00CC, or an unambiguous bare NANP number."""
    digits = re.sub(r"[^0-9]", "", entry)
    if entry.lstrip("( ").startswith("+"):
        return len(digits) >= 7
    if digits.startswith("00"):
        return len(digits) - 2 >= 7
    if len(digits) == 10:
        return digits[0] in "23456789" and digits[3] in "23456789"
    return (
        len(digits) == 11
        and digits[0] == "1"
        and digits[1] in "23456789"
        and digits[4] in "23456789"
    )


def read_entries(path: Path) -> list[str]:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        raise RuntimeError(f"hardened allowlist missing: {path}")
    if (
        not stat.S_ISREG(metadata.st_mode)
        or metadata.st_uid != 0
        or metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    ):
        raise RuntimeError(f"hardened allowlist missing or invalid: {path}")
    return sorted(
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    )


def install_entries(path: Path, entries: list[str]) -> None:
    expected_path = allowlist_path()
    if path != expected_path:
        raise RuntimeError("refusing an unexpected policy destination")
    _check_installed_file(path, expected_path)

    # Feed the policy to root on stdin; a user-writable staging file could be
    # rewritten by same-user processes while sudo waits for a password. The
    # root-owned sibling is verified, then renamed over the live policy.
    content = HEADER + "".join(f"{entry}\n" for entry in sorted(set(entries), key=str.casefold))
    sudo = "/usr/bin/sudo"
    user = pwd.getpwuid(os.getuid()).pw_name
    staged = subprocess.run(
        [sudo, "/usr/bin/mktemp", str(path.with_name(f".{path.name}.XXXXXX"))],
        stdout=subprocess.PIPE,
        check=True,
    ).stdout.decode("utf-8").strip()
    if Path(staged).parent != path.parent:
        raise RuntimeError("unexpected allowlist staging location")
    try:
        subprocess.run(
            [sudo, "/usr/bin/tee", staged],
            input=content.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            check=True,
        )
        installed = subprocess.run(
            [sudo, "/bin/cat", staged], stdout=subprocess.PIPE, check=True
        ).stdout
        if installed != content.encode("utf-8"):
            raise RuntimeError("staged allowlist content does not match the requested entries")
        subprocess.run([sudo, "/bin/chmod", "-N", staged], check=True)
        subprocess.run([sudo, "/bin/chmod", "+a", f"user:{user} allow read", staged], check=True)
        subprocess.run([sudo, "/bin/mv", "-f", staged, str(path)], check=True)
    finally:
        subprocess.run([sudo, "/bin/rm", "-f", staged], check=False)
    _check_installed_file(path, expected_path)


def _check_installed_file(path: Path, expected_path: Path) -> None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        raise RuntimeError(f"hardened allowlist missing: {path}")
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0:
        raise RuntimeError("allowlist must be a root-owned regular file, not a symlink")
    if path != expected_path or os.path.abspath(str(path)) != os.path.realpath(str(path)):
        raise RuntimeError("allowlist path must not traverse a symlink")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("add", "remove", "list"))
    parser.add_argument("entry", nargs="?")
    args = parser.parse_args()
    path = allowlist_path()
    entries = read_entries(path)

    if args.action == "list":
        if args.entry is not None:
            parser.error("list does not accept an entry")
        print("\n".join(entries))
        return 0
    if args.entry is None:
        parser.error(f"{args.action} requires an entry")

    # Remove matches stored text as-is so entries that no longer validate can be removed.
    entry = validate_entry(args.entry) if args.action == "add" else args.entry.strip()
    if args.action == "add":
        entries.append(entry)
    else:
        entries = [existing for existing in entries if existing.casefold() != entry.casefold()]
    install_entries(path, entries)
    print(f"{args.action} complete: {entry}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
