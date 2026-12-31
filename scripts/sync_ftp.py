#!/usr/bin/env python3
# Uploads changed files from this repo to the staze.pss.rs FTP host.
#
# "Changed" is tracked locally, not by comparing against the remote host:
# each deployed file's sha256 is kept in .ftp-sync-manifest.json (committed,
# so deploy history - what changed on the live site and when - is visible in
# git log/blame, not just local-machine state) after a successful upload,
# and only files whose current hash differs from that (or that were never
# uploaded) are sent. The deployable file set is `git ls-files` minus
# EXCLUDE_PREFIXES below - so anything untracked or gitignored is never
# uploaded, same as what's actually in the repo; the manifest itself is in
# EXCLUDE_PREFIXES too, it's sync bookkeeping, not site content.
#
# Credentials are not stored in this repo (it's public) - read from the
# PSS_RS_FTP_STAZE environment variable, a single full connection URL
# (ftp://<user>:<password>@<host> - <user> itself contains a literal "@",
# e.g. "user@staze.pss.rs", so it's parsed by splitting on the *last*
# "@" rather than the first one). Set via `launchctl setenv PSS_RS_FTP_STAZE
# '...'` (visible to background/non-shell-forked processes too, unlike a
# plain `export`) or `export PSS_RS_FTP_STAZE=...` for just the current
# shell.
#
# Usage:
#   python3 scripts/sync_ftp.py [--dry-run]

import hashlib
import json
import os
import subprocess
import sys
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST_PATH = os.path.join(REPO_ROOT, ".ftp-sync-manifest.json")

# not meant to be served on the live site / not useful there
EXCLUDE_PREFIXES = [
    ".gitignore", "LICENSE", "dataset/history/", "scripts/", ".ftp-sync-manifest.json"
]


def deployable_files():
    out = subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout
    files = []
    for line in out.splitlines():
        if not line:
            continue
        if any(line == p.rstrip("/") or line.startswith(p) for p in EXCLUDE_PREFIXES):
            continue
        files.append(line)
    return files


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest():
    if os.path.exists(MANIFEST_PATH):
        with open(MANIFEST_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_manifest(manifest):
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
        f.write("\n")


def upload(netrc_path, host, rel_path):
    local_path = os.path.join(REPO_ROOT, rel_path)
    url = "ftp://" + host + "/" + rel_path
    subprocess.run(
        [
            "curl",
            "-s",
            "-S",
            "--netrc-file",
            netrc_path,
            "--ftp-create-dirs",
            "-T",
            local_path,
            url,
        ],
        check=True,
    )


def credentials_from_env():
    raw = os.environ.get("PSS_RS_FTP_STAZE")
    if not raw:
        print(
            "PSS_RS_FTP_STAZE not set - launchctl setenv PSS_RS_FTP_STAZE "
            "'ftp://<user>:<password>@<host>'",
            file=sys.stderr,
        )
        sys.exit(1)
    without_scheme = raw[len("ftp://"):] if raw.startswith("ftp://") else raw
    # rsplit on the last "@" - <user> contains its own "@" (an email-style
    # FTP login), host/password never do
    creds, host = without_scheme.rsplit("@", 1)
    user, password = creds.split(":", 1)
    return host, user, password


def main():
    dry_run = "--dry-run" in sys.argv

    if dry_run:
        host = user = password = None
    else:
        host, user, password = credentials_from_env()

    manifest = load_manifest()
    files = deployable_files()

    to_upload = []
    for rel_path in files:
        local_path = os.path.join(REPO_ROOT, rel_path)
        current_hash = sha256_of(local_path)
        if manifest.get(rel_path) != current_hash:
            to_upload.append((rel_path, current_hash))

    if not to_upload:
        print("nothing changed, " + str(len(files)) + " files checked")
        return

    print(str(len(to_upload)) + " changed file(s) of " + str(len(files)) + " checked:")
    for rel_path, _ in to_upload:
        print("  " + rel_path)

    if dry_run:
        print("--dry-run, not uploading")
        return

    netrc_fd, netrc_path = tempfile.mkstemp(prefix="pss-map-v1-ftp-")
    try:
        with os.fdopen(netrc_fd, "w") as f:
            f.write("machine " + host + "\n")
            f.write("login " + user + "\n")
            f.write("password " + password + "\n")
        os.chmod(netrc_path, 0o600)

        for rel_path, new_hash in to_upload:
            print("uploading " + rel_path)
            upload(netrc_path, host, rel_path)
            manifest[rel_path] = new_hash
            save_manifest(manifest)
    finally:
        os.remove(netrc_path)

    print("done, " + str(len(to_upload)) + " file(s) uploaded")


if __name__ == "__main__":
    main()
