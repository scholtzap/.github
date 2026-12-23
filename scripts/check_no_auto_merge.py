#!/usr/bin/env python3
"""Fail pr-gate when a PR's added lines introduce `gh pr merge --auto`.

Reads a unified diff from --diff-file, --stdin, or `git diff --unified=0`
against a local checkout (--repo/--base/--head). Allows an explicit opt-out
only when the PR body contains a standalone `<!-- allow-auto-merge -->` line
outside fenced code blocks and inline code.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys

AUTO_MERGE_LINE = re.compile(r"\bgh\s+pr\s+merge\b.*--auto(?=$|[^A-Za-z0-9_-])")
OPT_OUT_LINE = re.compile(r"^[ \t]*<!--\s*allow-auto-merge\s*-->[ \t]*$")
FENCE = re.compile(r"^\s*(```|~~~)")
FAILURE_MESSAGE = (
    "gh pr merge --auto merges at once on repos without required checks; "
    "follow ~/.agents/AGENTS.md § 4"
)


def normalize(text: str | None) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n")


def has_opt_out(body: str | None) -> bool:
    """Return True if PR body has a standalone <!-- allow-auto-merge --> line."""
    in_fence = False
    for line in normalize(body).split("\n"):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if OPT_OUT_LINE.match(line):
            return True
    return False


def find_added_auto_merge(diff_text: str) -> list[tuple[str, str]]:
    """Return (file_path, added_line) tuples matching `gh pr merge ... --auto`."""
    findings: list[tuple[str, str]] = []
    current_file = "<unknown>"
    for raw_line in normalize(diff_text).split("\n"):
        if raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            if target.startswith("b/"):
                current_file = target[2:]
            else:
                current_file = target
            continue
        if not raw_line.startswith("+"):
            continue
        added = raw_line[1:]
        if AUTO_MERGE_LINE.search(added):
            findings.append((current_file, added))
    return findings


def load_git_diff(repo: str, base: str, head: str) -> str:
    result = subprocess.run(
        ["git", "-C", repo, "diff", "--unified=0", f"{base}...{head}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            f"git diff failed for {base}...{head} (exit {result.returncode}): {detail}"
        )
    return result.stdout


def check_diff(diff_text: str, body: str | None = None) -> tuple[int, str]:
    findings = find_added_auto_merge(diff_text)
    if not findings:
        return 0, "no-auto-merge check passed"
    if has_opt_out(body):
        return (
            0,
            "no-auto-merge check skipped (<!-- allow-auto-merge --> present in PR body)",
        )
    lines = [
        f"no-auto-merge check failed: {FAILURE_MESSAGE}",
        "To opt out on a repository with required checks, add a standalone line "
        "'<!-- allow-auto-merge -->' to the PR body.",
        "Added lines:",
        *[f"- {path}: {content.strip()}" for path, content in findings],
    ]
    return 1, "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--diff-file", help="Path to a unified diff file")
    source.add_argument("--stdin", action="store_true", help="Read unified diff from stdin")
    parser.add_argument("--repo", default=".", help="Git checkout path when using --base/--head")
    parser.add_argument("--base", help="Base ref/SHA for `git diff --unified=0 <base>...<head>`")
    parser.add_argument("--head", default="HEAD", help="Head ref/SHA (default: HEAD)")
    parser.add_argument("--body", default=None, help="PR body; defaults to PR_BODY")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    body = args.body if args.body is not None else os.environ.get("PR_BODY")
    if args.diff_file:
        with open(args.diff_file, encoding="utf-8") as fh:
            diff_text = fh.read()
    elif args.stdin:
        diff_text = sys.stdin.read()
    elif args.base:
        try:
            diff_text = load_git_diff(args.repo, args.base, args.head)
        except RuntimeError as exc:
            print(f"no-auto-merge check failed: {exc}", file=sys.stderr)
            return 2
    else:
        print(
            "no-auto-merge check failed: specify --diff-file, --stdin, or --base",
            file=sys.stderr,
        )
        return 2

    code, message = check_diff(diff_text, body)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
