#!/usr/bin/env python3
"""Validate a pull request description for the shared pr-gate workflow.

Reads PR_BODY and PR_AUTHOR from the environment (GitHub Actions) or from
optional CLI flags for local runs and tests.

A pull request that changes code needs a test plan, or one line saying why it
needs none. GitHub's own file list decides that, never the description. Docs
and images are exempt, and so is a change whose files could not be read.

Check a description before opening the pull request:
  python3 scripts/pr_gate.py --body-file body.md --files $(git diff --name-only origin/main...)
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.request
from collections.abc import Mapping
from pathlib import PurePosixPath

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

HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
CHECKLIST_ITEM = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s*(.*)$")
TEST_PLAN = re.compile(r"^test(?:ing)? plan\b:?\s*", flags=re.IGNORECASE)
NOT_NEEDED = re.compile(
    r"^(?:n/?a|not needed)\b\s*(?:[-\u2013\u2014:,.]+|because\b)?\s*(.*)$",
    flags=re.IGNORECASE,
)
# Text that fills the reason's place without giving one.
NOT_A_REASON = re.compile(r"^(?:<.*>|n/?a|none|nothing|tbd|todo|not needed)?\W*$", flags=re.IGNORECASE)

# Files that need no test plan. Anything not listed counts as code, because a
# missed exemption costs its author one line and a missed code file costs a test.
EXEMPT_SUFFIXES = frozenset(
    # Written docs. Keep in step with the docs-only CI list in the global rules.
    ".md .mdx .mdc .markdown .rst .adoc "
    # Pictures, design files, audio, video, fonts and PDFs.
    ".png .jpg .jpeg .gif .webp .avif .svg .ico .bmp .tif .tiff .heic .psd .fig "
    ".drawio .excalidraw .mp3 .wav .ogg .mp4 .webm .mov .woff .woff2 .ttf .otf .pdf".split()
)
EXEMPT_NAMES = frozenset({".gitignore", ".editorconfig"})
EXEMPT_STEMS = frozenset({"changelog", "license", "licence", "notice"})

# GitHub's compare API lists at most this many files, with no sign of a cut.
COMPARE_FILE_LIMIT = 300
TEST_GUIDE_URL = "https://github.com/scholtzap/skills/blob/main/writing-tests/SKILL.md"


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


def blank_fences(lines: list[str]) -> list[str]:
    """Blank out fenced code but keep line numbers."""
    kept: list[str] = []
    in_fence = False
    for line in lines:
        is_marker = bool(FENCE.match(line))
        kept.append("" if is_marker or in_fence else line)
        if is_marker:
            in_fence = not in_fence
    return kept


def find_checklist_errors(lines: list[str], ignore_empty: bool = False) -> list[str]:
    """Check every checklist item. ignore_empty skips unfilled template boxes."""
    errors: list[str] = []
    for number, line in enumerate(blank_fences(lines), 1):
        candidate = strip_inline_code(line)
        has_follow_up = bool(FOLLOW_UP.search(line))
        if UNTICKED_ITEM.match(candidate):
            item = CHECKLIST_ITEM.match(line)
            is_empty = item is not None and not item.group(2)
            if not has_follow_up and not (ignore_empty and is_empty):
                errors.append(
                    f"line {number} has an unticked item without follow-up: #<number>"
                )
        elif CHECKLIST_ITEM.match(candidate) and has_follow_up:
            errors.append(
                f"line {number} is ticked but has a follow-up: untick it (- [ ]) "
                "and keep the follow-up, or remove the follow-up if it is done"
            )
    return errors


def is_exempt(path: str) -> bool:
    """True for a docs, image or housekeeping file, judged by its name."""
    name = PurePosixPath(path).name.lower()
    if name in EXEMPT_NAMES:
        return True
    stem, dot, suffix = name.rpartition(".")
    if not dot:
        return name in EXEMPT_STEMS
    if stem in EXEMPT_STEMS and suffix == "txt":
        return True
    return bool(stem) and f".{suffix}" in EXEMPT_SUFFIXES


def code_files(files: list[str] | None) -> list[str]:
    return [path for path in files or [] if not is_exempt(path)]


def gives_reason(text: str) -> bool:
    match = NOT_NEEDED.match(text)
    return bool(match) and not NOT_A_REASON.match(match.group(1))


def has_test_plan(lines: list[str]) -> bool:
    """True for a filled 'Test plan' section or a 'Test plan: n/a - reason' line."""
    section_level = 0  # 0 means outside a test plan section
    for line in blank_fences(lines):
        heading = HEADING.match(line)
        if heading:
            level, title = len(heading.group(1)), heading.group(2)
            if section_level and level > section_level:
                continue
            section_level = level if TEST_PLAN.match(title) else 0
            text = title
        else:
            text = line.strip()
        text = text.replace("**", "").replace("__", "")
        label = TEST_PLAN.match(text)
        if label and gives_reason(text[label.end() :]):
            return True
        if label and not heading and label.end() == len(text):
            section_level = 7  # a plain "Test plan" line; any heading ends it
        elif section_level and not heading:
            item = CHECKLIST_ITEM.match(line)
            if (item and item.group(2)) or gives_reason(text):
                return True
    return False


def missing_plan_error(code: list[str]) -> str:
    # A file name can hold a line break, and a new log line can be a command.
    first = "".join(char if char.isprintable() else "?" for char in code[0])
    more = f" and {len(code) - 1} more" if len(code) > 1 else ""
    return f"""missing test plan, because this pull request changes code ({first}{more}).
  Add this to the description, one item per thing you checked:
    ## Test plan
    - [x] <what you checked, and the command or steps that show it>
  Or, if no test is needed, add this one line instead:
    Test plan: n/a - <why no test is needed>
  How to write good tests: {TEST_GUIDE_URL}"""


def find_task_id(lines: list[str]) -> bool:
    for line in lines:
        if "Task:" not in line:
            continue
        scrubbed = EXAMPLE_TASK.sub("", line)
        after = scrubbed.split("Task:", 1)[1]
        if TASK_ID.search(after):
            return True
    return False


def check_body(
    body: str | None, author: str | None = None, files: list[str] | None = None
) -> list[str]:
    """Return a list of gate errors. Empty means the description passed.

    files are the changed paths, or None when they are not known. An unknown
    list never asks for a test plan.
    """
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
    code = code_files(files)
    if code and not has_test_plan(description):
        errors.append(missing_plan_error(code))
    # Visible checklist items still count anywhere in the PR body.
    errors.extend(find_checklist_errors(visible, ignore_empty=not code))
    return errors


def fetch_changed_files(env: Mapping[str, str]) -> list[str] | None:
    """Ask GitHub which paths the pull request changes. None means unknown.

    Uses the compare API because the callers' token has contents: read only,
    which does not cover the pull request files API on a private repository.
    """
    names = ("GITHUB_REPOSITORY", "GITHUB_TOKEN", "PR_BASE_SHA", "PR_HEAD_SHA")
    repo, token, base, head = (env.get(name) or "" for name in names)
    if not (repo and token and base and head):
        return None
    api = env.get("GITHUB_API_URL") or "https://api.github.com"
    request = urllib.request.Request(
        f"{api}/repos/{repo}/compare/{base}...{head}?per_page=1",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "pr-gate",
        },
    )
    for _attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                listed = json.load(response)["files"]
            files = [entry["filename"] for entry in listed]
            # A rename also counts under its old name, so code moved to a
            # docs name is still code.
            files += [e["previous_filename"] for e in listed if e.get("previous_filename")]
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
            continue
        if len(listed) >= COMPARE_FILE_LIMIT and not code_files(files):
            return None
        return files
    return None


def describe_exemption(files: list[str] | None) -> str:
    if files is None:
        return " (could not read the changed files, so no test plan was asked for)"
    if files and not code_files(files):
        return " (only docs or images changed, so no test plan is needed)"
    return ""


def format_result(
    errors: list[str], author: str | None = None, files: list[str] | None = None
) -> tuple[int, str]:
    if (author or "") == "dependabot[bot]":
        return 0, "pr-gate passed (dependabot[bot] PR: Done when/Task check skipped)"
    if errors:
        lines = ["pr-gate failed:", *[f"- {error}" for error in errors]]
        return 1, "\n".join(lines)
    return 0, "pr-gate passed" + describe_exemption(files)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--body", default=None, help="PR body; defaults to PR_BODY")
    parser.add_argument("--body-file", default=None, help="read the PR body from this file")
    parser.add_argument(
        "--files",
        nargs="*",
        default=None,
        help="changed paths; defaults to asking GitHub about PR_BASE_SHA...PR_HEAD_SHA",
    )
    parser.add_argument("--author", default=None, help="PR author; defaults to PR_AUTHOR")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.body_file is not None:
        # A BOM is kept, so it fails here just as it would on GitHub.
        with open(args.body_file, encoding="utf-8") as handle:
            body = handle.read()
    else:
        body = args.body if args.body is not None else os.environ.get("PR_BODY")
    author = args.author if args.author is not None else os.environ.get("PR_AUTHOR")
    files = args.files if args.files is not None else fetch_changed_files(os.environ)
    errors = check_body(body, author, files)
    code, message = format_result(errors, author, files)
    print(message)
    return code


if __name__ == "__main__":
    sys.exit(main())
