#!/usr/bin/env python3
"""Validate a pull request description for the shared pr-gate workflow.

Reads PR_BODY and PR_AUTHOR from the environment (GitHub Actions) or from
optional CLI flags for local runs and tests.
"""

from __future__ import annotations

import argparse
import os
import re
import sys

CURSOR_BEGIN = "<!-- CURSOR_AGENT_PR_BODY_BEGIN -->"
CURSOR_END = "<!-- CURSOR_AGENT_PR_BODY_END -->"
TASK_ID = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)+")
FOLLOW_UP = re.compile(r"follow-up:\s*#\d+")
# Real markdown task-list items only: optional indent, list marker, unticked box.
UNTICKED_ITEM = re.compile(r"^\s*[-*+]\s+\[ \]")
FENCE = re.compile(r"^\s*(```|~~~)")
INLINE_CODE = re.compile(r"`[^`]*`")
EXAMPLE_TASK = re.compile(r"e\.g\.\s*[A-Z0-9]+(?:-[A-Z0-9]+)+")
# Full-line HTML comments, including a comment that spans several lines.
FULL_LINE_COMMENT = re.compile(
    r"^[ \t]*<!--(?:(?!-->)[\s\S])*-->[ \t]*$",
    flags=re.MULTILINE,
)


def normalize(body: str | None) -> str:
    return (body or "").replace("\r\n", "\n").replace("\r", "\n")


def hide_html_comments(body: str) -> str:
    """Blank out comment-only lines but keep Cursor wrapper markers."""

    def hide_comment(match: re.Match[str]) -> str:
        comment = match.group(0)
        if comment.strip() in (CURSOR_BEGIN, CURSOR_END):
            return comment
        return "\n" * comment.count("\n")

    return FULL_LINE_COMMENT.sub(hide_comment, body)


def comment_hidden_lines(body: str) -> list[str]:
    return hide_html_comments(normalize(body)).split("\n")


def visible_lines(body: str) -> list[str]:
    return [
        "" if line.strip() in (CURSOR_BEGIN, CURSOR_END) else line
        for line in comment_hidden_lines(body)
    ]


def section_for_metadata(body: str) -> list[str]:
    lines = comment_hidden_lines(body)
    markers = [line.strip() for line in lines]
    visible = ["" if marker in (CURSOR_BEGIN, CURSOR_END) else line for marker, line in zip(markers, lines)]
    if CURSOR_BEGIN in markers:
        start = markers.index(CURSOR_BEGIN) + 1
        if CURSOR_END in markers[start:]:
            return visible[start : markers.index(CURSOR_END, start)]
    return visible


def strip_inline_code(line: str) -> str:
    return INLINE_CODE.sub("", line)


def find_unticked_items(lines: list[str]) -> list[str]:
    errors: list[str] = []
    in_fence = False
    for number, line in enumerate(lines, 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        candidate = strip_inline_code(line)
        if UNTICKED_ITEM.match(candidate) and not FOLLOW_UP.search(line):
            errors.append(
                f"line {number} has an unticked item without follow-up: #<number>"
            )
    return errors


def find_task_id(lines: list[str]) -> bool:
    for line in lines:
        if "Task:" not in line:
            continue
        scrubbed = EXAMPLE_TASK.sub("", line)
        after = scrubbed.split("Task:", 1)[1]
        if TASK_ID.search(after):
            return True
    return False


def check_body(body: str | None, author: str | None = None) -> list[str]:
    """Return a list of gate errors. Empty means the description passed."""
    # Dependabot cannot write Done when / Task lines. Its bumps are tracked by
    # the repo's standing dependency task and still need green CI and Code
    # Review before merge.
    if (author or "") == "dependabot[bot]":
        return []

    visible = visible_lines(body or "")
    description = section_for_metadata(body or "")
    nonempty = [line for line in description if line.strip()]
    errors: list[str] = []
    if not nonempty or not nonempty[0].lstrip().startswith("Done when:"):
        errors.append("first non-empty line must start with 'Done when:'")
    if not find_task_id(description):
        errors.append("missing Task: line with a board Task ID like PROJECT-TASK")
    # Visible checklist items still count anywhere in the PR body.
    errors.extend(find_unticked_items(visible))
    return errors


def format_result(errors: list[str], author: str | None = None) -> tuple[int, str]:
    if (author or "") == "dependabot[bot]":
        return 0, "pr-gate passed (dependabot[bot] PR: Done when/Task check skipped)"
    if errors:
        lines = ["pr-gate failed:", *[f"- {error}" for error in errors]]
        return 1, "\n".join(lines)
    return 0, "pr-gate passed"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--body", default=None, help="PR body; defaults to PR_BODY")
    parser.add_argument("--author", default=None, help="PR author; defaults to PR_AUTHOR")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    body = args.body if args.body is not None else os.environ.get("PR_BODY")
    author = args.author if args.author is not None else os.environ.get("PR_AUTHOR")
    errors = check_body(body, author)
    code, message = format_result(errors, author)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
