#!/usr/bin/env python3
"""Unit tests for the shared no-auto-merge diff check."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_no_auto_merge.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-gate.yml"

sys.path.insert(0, str(ROOT / "scripts"))
import check_no_auto_merge  # noqa: E402

ADD_DIFF = """\
diff --git a/AGENTS.md b/AGENTS.md
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -1 +1 @@
+Run gh pr merge --auto --squash after opening a PR.
"""

REMOVE_DIFF = """\
diff --git a/AGENTS.md b/AGENTS.md
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -1 +0,0 @@
-Run gh pr merge --auto --squash after opening a PR.
"""


def run_cli(
    diff_text: str,
    body: str = "",
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PR_BODY"] = body
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--stdin"],
        input=diff_text,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


class NoAutoMergeTests(unittest.TestCase):
    def test_add_auto_merge_fails(self) -> None:
        result = run_cli(ADD_DIFF)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(check_no_auto_merge.FAILURE_MESSAGE, result.stdout)
        self.assertIn("AGENTS.md", result.stdout)

    def test_add_auto_flag_after_squash_fails(self) -> None:
        diff = """\
--- a/docs/runbook.md
+++ b/docs/runbook.md
@@ -1 +1 @@
+gh pr merge 42 --squash --auto
"""
        result = run_cli(diff)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("docs/runbook.md", result.stdout)

    def test_add_line_starting_with_plus_fails(self) -> None:
        diff = """\
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -1 +1 @@
++gh pr merge --auto --squash
"""
        result = run_cli(diff)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_remove_auto_merge_passes(self) -> None:
        result = run_cli(REMOVE_DIFF)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("passed", result.stdout)

    def test_merge_without_auto_passes(self) -> None:
        diff = """\
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -1 +1 @@
+gh pr merge 42 --squash
"""
        result = run_cli(diff)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_auto_prefix_word_does_not_false_positive(self) -> None:
        diff = """\
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -1 +1 @@
+gh pr merge --automated-note
"""
        result = run_cli(diff)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_opt_out_comment_line_passes(self) -> None:
        body = "Done when: checked\nTask: GHORG-TEST\n<!-- allow-auto-merge -->\n"
        result = run_cli(ADD_DIFF, body=body)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skipped", result.stdout)

    def test_opt_out_in_fence_does_not_bypass(self) -> None:
        body = "```\n<!-- allow-auto-merge -->\n```\n"
        result = run_cli(ADD_DIFF, body=body)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_opt_out_inline_does_not_bypass(self) -> None:
        body = "Opt out via `<!-- allow-auto-merge -->` if needed.\n"
        result = run_cli(ADD_DIFF, body=body)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_git_repo_diff_mode_add_and_remove(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            git(repo, "init", "-b", "main")
            git(repo, "config", "user.email", "test@example.com")
            git(repo, "config", "user.name", "Test")
            doc = repo / "AGENTS.md"
            doc.write_text("clean instructions\n", encoding="utf-8")
            git(repo, "add", "AGENTS.md")
            git(repo, "commit", "-m", "base")
            base_sha = git(repo, "rev-parse", "HEAD")

            git(repo, "checkout", "-b", "add-auto")
            doc.write_text("gh pr merge --auto --squash\n", encoding="utf-8")
            git(repo, "commit", "-am", "add auto")
            add_sha = git(repo, "rev-parse", "HEAD")

            res_add = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", str(repo), "--base", base_sha, "--head", add_sha],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_add.returncode, 1, res_add.stdout + res_add.stderr)

            git(repo, "checkout", "-b", "remove-auto", add_sha)
            doc.write_text("clean instructions\n", encoding="utf-8")
            git(repo, "commit", "-am", "remove auto")
            remove_sha = git(repo, "rev-parse", "HEAD")

            res_remove = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", str(repo), "--base", add_sha, "--head", remove_sha],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res_remove.returncode, 0, res_remove.stdout + res_remove.stderr)

    def test_workflow_runs_no_auto_merge_check(self) -> None:
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("scripts/check_no_auto_merge.py", text)
        self.assertIn("path: .pr-repo", text)
        self.assertIn("fetch-depth: 0", text)
        self.assertIn("BASE_SHA:", text)
        self.assertIn("HEAD_SHA:", text)


if __name__ == "__main__":
    unittest.main()
