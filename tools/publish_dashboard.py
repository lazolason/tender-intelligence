#!/usr/bin/env python3
"""Publish the local dashboard snapshot to the hosted repository.

This runs on the Mac after the daily scan, so the hosted dashboard is built
from the same scan the digest reads. The commit is assembled in a throwaway
worktree of origin/main: an uncommitted working copy, or a checkout that is
behind the remote, cannot block or corrupt a publish.

Usage:
    python tools/publish_dashboard.py --dry-run
    python tools/publish_dashboard.py
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOT_FILES = (
    "dashboard/tenders.json",
    "dashboard/public/tenders-latest.json",
)
REMOTE = "origin"
BRANCH = "main"
GIT_TIMEOUT = 180


def _git(args, cwd=PROJECT_DIR, check=True):
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    if check and result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(message or f"git {' '.join(args)} failed")
    return result


def _snapshot_meta(path):
    try:
        with open(path, encoding="utf-8") as file_obj:
            return (json.load(file_obj) or {}).get("meta") or {}
    except (OSError, ValueError):
        return {}


def _write_commit_message(meta):
    data_as_of = meta.get("data_as_of") or "unknown"
    synced = meta.get("last_sync") or datetime.now().strftime("%Y-%m-%d %H:%M")
    return f"Publish dashboard snapshot {synced} (Treasury data as of {data_as_of})"


def _stage_and_commit(worktree, meta):
    for relative_path in SNAPSHOT_FILES:
        source = os.path.join(PROJECT_DIR, relative_path)
        if not os.path.isfile(source):
            raise RuntimeError(f"Missing snapshot file: {relative_path}")
        destination = os.path.join(worktree, relative_path)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copyfile(source, destination)

    _git(["add", "--", *SNAPSHOT_FILES], cwd=worktree)
    status = _git(["status", "--porcelain", "--", *SNAPSHOT_FILES], cwd=worktree).stdout.strip()
    if not status:
        return None

    _git(["commit", "-m", _write_commit_message(meta)], cwd=worktree)
    return _git(["rev-parse", "HEAD"], cwd=worktree).stdout.strip()


def publish(dry_run=False):
    """Publish the current snapshot. Returns a status dict; raises on failure."""
    meta = _snapshot_meta(os.path.join(PROJECT_DIR, SNAPSHOT_FILES[0]))
    if not meta.get("data_as_of"):
        print(
            "Warning: snapshot has no data_as_of stamp, publishing anyway",
            file=sys.stderr,
        )

    _git(["fetch", REMOTE, BRANCH])
    worktree = tempfile.mkdtemp(prefix="tender-publish-")
    added = False
    try:
        _git(["worktree", "add", "--detach", worktree, f"refs/remotes/{REMOTE}/{BRANCH}"])
        added = True

        commit = _stage_and_commit(worktree, meta)
        if commit is None:
            return {
                "status": "unchanged",
                "data_as_of": meta.get("data_as_of"),
                "commit": None,
            }

        if dry_run:
            return {
                "status": "dry_run",
                "data_as_of": meta.get("data_as_of"),
                "commit": commit,
            }

        _git(["push", REMOTE, f"HEAD:{BRANCH}"], cwd=worktree)
        return {
            "status": "published",
            "data_as_of": meta.get("data_as_of"),
            "commit": commit,
        }
    finally:
        if added:
            _git(["worktree", "remove", "--force", worktree], check=False)
        _git(["worktree", "prune"], check=False)
        shutil.rmtree(worktree, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Publish the dashboard snapshot to the hosted repo.")
    parser.add_argument("--dry-run", action="store_true", help="build the commit but do not push")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)

    try:
        result = publish(dry_run=args.dry_run)
    except Exception as exc:  # noqa: BLE001 - reported to the daily run status
        result = {"status": "error", "message": str(exc)}

    if args.json:
        print(json.dumps(result))
    else:
        print(f"Publish: {result['status']}")
        if result.get("commit"):
            print(f"   commit: {result['commit'][:7]}")
        if result.get("data_as_of"):
            print(f"   Treasury data as of: {result['data_as_of']}")
        if result.get("message"):
            print(f"   {result['message']}")

    return 0 if result["status"] in {"published", "unchanged", "dry_run"} else 1


if __name__ == "__main__":
    sys.exit(main())
