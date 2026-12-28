#!/usr/bin/env python3
"""Delete older GitHub releases matching a tag prefix, preserving Git tags."""

# ruff: noqa: T201 `print` found
# ruff: noqa: S607 Starting a process with a partial executable path

import argparse
import json
import os
import subprocess
import sys


def list_releases(repo: str) -> list[dict]:
    cmd = [
        "gh",
        "api",
        "--paginate",
        "--slurp",
        f"repos/{repo}/releases",
    ]
    raw = subprocess.check_output(cmd, text=True)

    releases = []
    for page in json.loads(raw):
        releases.extend(page)
    return releases


def delete_release(repo: str, tag: str, *, dry_run: bool = False) -> None:
    if dry_run:
        print(f"[dry-run] Would delete release: {tag}")
        return

    print(f"Deleting release: {tag}")
    subprocess.run(
        ["gh", "release", "delete", tag, "--repo", repo, "--yes"],
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Delete older GitHub releases while keeping Git tags intact."
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("GITHUB_REPOSITORY"),
        help="Target repository in owner/name format (defaults to GITHUB_REPOSITORY).",
    )
    parser.add_argument(
        "--prefix",
        default="wheel-",
        help="Only consider releases whose tag starts with this prefix.",
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=5,
        help="Number of most recent matching releases to keep.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print releases that would be deleted without deleting them.",
    )
    args = parser.parse_args()

    if not args.repo:
        print("Error: --repo or GITHUB_REPOSITORY must be set.", file=sys.stderr)
        return 1

    matching = [
        r for r in list_releases(args.repo) if r["tag_name"].startswith(args.prefix)
    ]
    matching.sort(key=lambda r: r["created_at"], reverse=True)

    outdated = matching[args.keep :]
    if not outdated:
        print(f"Found {len(matching)} matching release(s); nothing to delete.")
        return 0

    for release in outdated:
        delete_release(args.repo, release["tag_name"], dry_run=args.dry_run)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
