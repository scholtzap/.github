#!/usr/bin/env python3
"""Unit tests for the shared PR description gate."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pr_gate.py"
WORKFLOW = ROOT / ".github" / "workflows" / "pr-gate.yml"

sys.path.insert(0, str(ROOT / "scripts"))
import pr_gate  # noqa: E402


COMPLETE = """\
Done when: comment-wrapped descriptions pass and incomplete ones fail
Task: 3BO-REUSE-PRGATE
- [x] unit tests cover the gate
"""

CURSOR_WRAPPED = f"""\
<!-- CURSOR_AGENT_PR_BODY_BEGIN -->
{COMPLETE.rstrip()}
<!-- CURSOR_AGENT_PR_BODY_END -->
"""


def run_script(body: str, author: str = "scholtzap") -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PR_BODY"] = body
    env["PR_AUTHOR"] = author
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class PrGateTests(unittest.TestCase):
    def assert_passes(self, body: str, author: str = "scholtzap") -> None:
        errors = pr_gate.check_body(body, author)
        self.assertEqual(errors, [], msg=errors)
        result = run_script(body, author)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pr-gate passed", result.stdout)

    def assert_fails(self, body: str, *needles: str, author: str = "scholtzap") -> None:
        errors = pr_gate.check_body(body, author)
        self.assertTrue(errors, "expected the gate to fail")
        result = run_script(body, author)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("pr-gate failed:", result.stdout)
        for needle in needles:
            self.assertTrue(
                any(needle in error for error in errors) or needle in result.stdout,
                f"missing {needle!r} in {errors!r} / {result.stdout!r}",
            )

    def test_complete_body_passes(self) -> None:
        self.assert_passes(COMPLETE)

    def test_cursor_wrapped_body_passes(self) -> None:
        self.assert_passes(CURSOR_WRAPPED)

    def test_html_comments_around_description_pass(self) -> None:
        body = (
            "<!-- agent note -->\n"
            + COMPLETE
            + "<!-- leftover wrapper -->\n"
        )
        self.assert_passes(body)

    def test_multiline_html_comment_is_skipped(self) -> None:
        body = (
            "<!--\n"
            "stale agent draft\n"
            "- [ ] hidden leftover\n"
            "-->\n"
            + COMPLETE
        )
        self.assert_passes(body)

    def test_crlf_body_passes(self) -> None:
        self.assert_passes(COMPLETE.replace("\n", "\r\n"))

    def test_follow_up_unticked_item_passes(self) -> None:
        body = COMPLETE + "- [ ] hosted proof follow-up: #3\n"
        self.assert_passes(body)

    def test_prose_checkbox_glyph_passes(self) -> None:
        body = (
            COMPLETE
            + "The template still shows the unticked glyph - [ ] in a sentence.\n"
            + "A code span ` - [ ] ` is also not a real item.\n"
        )
        self.assert_passes(body)

    def test_fenced_checkbox_glyph_passes(self) -> None:
        body = COMPLETE + "```\n- [ ] example from the template\n```\n"
        self.assert_passes(body)

    def test_commented_out_unticked_item_passes(self) -> None:
        body = COMPLETE + "<!-- - [ ] hidden -->\n"
        self.assert_passes(body)

    def test_stale_prefix_outside_cursor_wrapper_still_reads_inside(self) -> None:
        body = "Old intro that is not the finish line\n" + CURSOR_WRAPPED
        self.assert_passes(body)

    def test_missing_done_when_fails(self) -> None:
        self.assert_fails(
            "Task: 3BO-REUSE-PRGATE\n- [x] unit tests cover the gate\n",
            "first non-empty line must start with 'Done when:'",
        )

    def test_cursor_marker_without_done_when_fails(self) -> None:
        body = (
            "<!-- CURSOR_AGENT_PR_BODY_BEGIN -->\n"
            "Task: 3BO-REUSE-PRGATE\n"
            "- [x] unit tests cover the gate\n"
            "<!-- CURSOR_AGENT_PR_BODY_END -->\n"
        )
        self.assert_fails(body, "first non-empty line must start with 'Done when:'")

    def test_done_when_hidden_in_one_line_comment_fails(self) -> None:
        body = (
            "<!-- Done when: hidden finish line -->\n"
            "Task: 3BO-REUSE-PRGATE\n"
            "- [x] unit tests cover the gate\n"
        )
        self.assert_fails(body, "first non-empty line must start with 'Done when:'")

    def test_done_when_hidden_in_multiline_comment_fails(self) -> None:
        body = (
            "<!--\n"
            "Done when: hidden finish line\n"
            "Task: 3BO-REUSE-PRGATE\n"
            "-->\n"
        )
        self.assert_fails(body, "first non-empty line must start with 'Done when:'")

    def test_comments_only_body_fails(self) -> None:
        body = (
            "<!-- CURSOR_AGENT_PR_BODY_BEGIN -->\n"
            "<!-- CURSOR_AGENT_PR_BODY_END -->\n"
        )
        self.assert_fails(
            body,
            "first non-empty line must start with 'Done when:'",
            "missing Task: line with a board Task ID like PROJECT-TASK",
        )

    def test_empty_body_fails(self) -> None:
        self.assert_fails(
            "",
            "first non-empty line must start with 'Done when:'",
            "missing Task: line with a board Task ID like PROJECT-TASK",
        )

    def test_missing_task_fails(self) -> None:
        self.assert_fails(
            "Done when: something checkable\n- [x] unit tests cover the gate\n",
            "missing Task: line with a board Task ID like PROJECT-TASK",
        )

    def test_placeholder_task_example_fails(self) -> None:
        body = (
            "Done when: something checkable\n"
            "Task: <Agent Projects Board Task ID, e.g. 3BO-OFFLINE-CLASS>\n"
            "- [x] unit tests cover the gate\n"
        )
        self.assert_fails(body, "missing Task: line with a board Task ID like PROJECT-TASK")

    def test_task_only_inside_comment_fails(self) -> None:
        body = (
            "Done when: something checkable\n"
            "<!-- Task: 3BO-REUSE-PRGATE -->\n"
            "- [x] unit tests cover the gate\n"
        )
        self.assert_fails(body, "missing Task: line with a board Task ID like PROJECT-TASK")

    def test_real_unticked_item_fails(self) -> None:
        self.assert_fails(
            COMPLETE + "- [ ] still open\n",
            "unticked item without follow-up: #<number>",
        )

    def test_indented_unticked_item_fails(self) -> None:
        self.assert_fails(
            COMPLETE + "  - [ ] nested leftover\n",
            "unticked item without follow-up: #<number>",
        )

    def test_star_and_plus_unticked_items_fail(self) -> None:
        self.assert_fails(
            COMPLETE + "* [ ] star item\n",
            "unticked item without follow-up: #<number>",
        )
        self.assert_fails(
            COMPLETE + "+ [ ] plus item\n",
            "unticked item without follow-up: #<number>",
        )

    def test_unticked_item_outside_cursor_wrapper_fails(self) -> None:
        body = "- [ ] leftover outside\n" + CURSOR_WRAPPED
        self.assert_fails(body, "unticked item without follow-up: #<number>")

    def test_unfilled_template_fails(self) -> None:
        template = (ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md").read_text()
        self.assert_fails(
            template,
            "missing Task: line with a board Task ID like PROJECT-TASK",
            "unticked item without follow-up: #<number>",
        )

    def test_dependabot_skips_body_checks(self) -> None:
        self.assert_passes("chore(deps): bump something\n", author="dependabot[bot]")

    def test_human_author_does_not_get_dependabot_skip(self) -> None:
        self.assert_fails("chore(deps): bump something\n", author="scholtzap")

    def test_workflow_runs_extracted_script(self) -> None:
        text = WORKFLOW.read_text()
        self.assertIn("scripts/pr_gate.py", text)
        self.assertIn("github.repository == 'scholtzap/.github' && github.sha || 'main'", text)
        self.assertNotIn("github.job_workflow_sha", text)
        self.assertIn("repository: scholtzap/.github", text)
        self.assertNotIn("python3 - <<'PY'", text)


if __name__ == "__main__":
    unittest.main()
