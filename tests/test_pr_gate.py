#!/usr/bin/env python3
"""Unit tests for the shared PR description gate."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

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

# A valid description that says nothing about testing.
NO_PLAN = """\
Done when: the exporter writes one row per order
Task: SHARED-PRGATE-TESTPLAN
"""

CODE = ["src/export.py"]
DOCS = ["README.md", "docs/setup.rst", ".cursor/rules/global.mdc", "CHANGELOG"]
IMAGES = ["public/hero.JPG", "assets/logo.svg"]
MISSING = "missing test plan"

CURSOR_WRAPPED = f"""\
<!-- CURSOR_AGENT_PR_BODY_BEGIN -->
{COMPLETE.rstrip()}
<!-- CURSOR_AGENT_PR_BODY_END -->
"""


def run_script(
    body: str, author: str = "scholtzap", files: list[str] | None = None
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PR_BODY"] = body
    env["PR_AUTHOR"] = author
    # Never reach GitHub from a unit test, even when CI sets these.
    for name in ("GITHUB_TOKEN", "PR_BASE_SHA", "PR_HEAD_SHA"):
        env.pop(name, None)
    changed = [] if files is None else ["--files", *files]
    return subprocess.run(
        [sys.executable, str(SCRIPT), *changed],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class GateCase(unittest.TestCase):
    def assert_passes(
        self, body: str, author: str = "scholtzap", files: list[str] | None = None
    ) -> None:
        errors = pr_gate.check_body(body, author, files)
        self.assertEqual(errors, [], msg=errors)
        result = run_script(body, author, files)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("pr-gate passed", result.stdout)

    def assert_fails(
        self,
        body: str,
        *needles: str,
        author: str = "scholtzap",
        files: list[str] | None = None,
    ) -> None:
        errors = pr_gate.check_body(body, author, files)
        self.assertTrue(errors, "expected the gate to fail")
        result = run_script(body, author, files)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("pr-gate failed:", result.stdout)
        for needle in needles:
            self.assertTrue(
                any(needle in error for error in errors) or needle in result.stdout,
                f"missing {needle!r} in {errors!r} / {result.stdout!r}",
            )

class PrGateTests(GateCase):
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
            files=CODE,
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
        # Without these the gate still passes, but never asks for a test plan.
        self.assertIn("PR_BASE_SHA: ${{ github.event.pull_request.base.sha }}", text)
        self.assertIn("PR_HEAD_SHA: ${{ github.event.pull_request.head.sha }}", text)
        self.assertIn("GITHUB_TOKEN: ${{ github.token }}", text)


class TestPlanTests(GateCase):
    """Which pull requests need a test plan, and what counts as one."""

    # Which changes need one -------------------------------------------------

    def test_code_without_a_plan_fails(self) -> None:
        self.assert_fails(NO_PLAN, MISSING, "src/export.py", files=CODE)

    def test_docs_only_needs_no_plan(self) -> None:
        self.assert_passes(NO_PLAN, files=DOCS)

    def test_images_only_needs_no_plan(self) -> None:
        self.assert_passes(NO_PLAN, files=IMAGES)

    def test_docs_and_images_together_need_no_plan(self) -> None:
        self.assert_passes(NO_PLAN, files=DOCS + IMAGES)

    def test_one_code_file_among_docs_needs_a_plan(self) -> None:
        self.assert_fails(NO_PLAN, MISSING, "src/export.py", files=DOCS + CODE)

    def test_author_claim_does_not_exempt_code(self) -> None:
        self.assert_fails(NO_PLAN + "This is a docs-only change.\n", MISSING, files=CODE)

    def test_files_that_only_look_like_docs_need_a_plan(self) -> None:
        for path in (
            "requirements.txt",
            "docs/conf.py",
            "docs/index.html",
            ".github/workflows/ci.yml",
            "package.json",
            "src/readme.md.ts",
            "png",
        ):
            with self.subTest(path=path):
                self.assert_fails(NO_PLAN, MISSING, files=[path])

    def test_unknown_files_do_not_block(self) -> None:
        self.assert_passes(NO_PLAN, files=None)
        self.assertIn("could not read", run_script(NO_PLAN).stdout)

    def test_no_changed_files_does_not_block(self) -> None:
        self.assert_passes(NO_PLAN, files=[])

    def test_docs_only_still_needs_done_when_and_task(self) -> None:
        self.assert_fails("Fix a typo\n", "Done when:", "missing Task:", files=DOCS)

    def test_untouched_template_box_blocks_code_but_not_docs(self) -> None:
        body = NO_PLAN + "\n## Test plan\n- [ ]\n"
        self.assert_passes(body, files=DOCS)
        self.assert_fails(body, MISSING, "unticked item", files=CODE)

    def test_docs_only_written_item_still_has_to_be_resolved(self) -> None:
        body = NO_PLAN + "\n## Test plan\n- [ ] links open\n"
        self.assert_fails(body, "unticked item", files=DOCS)

    # What counts as a plan ---------------------------------------------------

    def test_ticked_item_under_the_heading_passes(self) -> None:
        self.assert_passes(NO_PLAN + "\n## Test plan\n- [x] exported 3 orders\n", files=CODE)

    def test_unticked_item_with_follow_up_passes(self) -> None:
        body = NO_PLAN + "\n### Test Plan\n- [ ] live export, follow-up: #12\n"
        self.assert_passes(body, files=CODE)

    def test_title_line_without_hashes_counts_as_the_heading(self) -> None:
        for title in ("Test plan", "Test plan:", "**Test plan**", "**Testing plan:**"):
            with self.subTest(title):
                self.assert_passes(f"{NO_PLAN}\n{title}\n- [x] ran it\n", files=CODE)
                self.assert_fails(
                    f"{NO_PLAN}\n{title}\n\n#### Notes\n- [x] tidy\n", MISSING, files=CODE
                )

    def test_items_in_a_subsection_count(self) -> None:
        body = NO_PLAN + "\n## Test plan\n### Local\n- [x] exported 3 orders\n"
        self.assert_passes(body, files=CODE)

    def test_plan_inside_cursor_wrapper_passes(self) -> None:
        body = (
            f"{pr_gate.CURSOR_BEGIN}\n{NO_PLAN}\n## Test plan\n- [x] ran it\n{pr_gate.CURSOR_END}\n"
        )
        self.assert_passes(body, files=CODE)

    def test_not_a_plan(self) -> None:
        for name, extra in {
            "heading only": "\n## Test plan\n",
            "prose only": "\n## Test plan\nI tested it.\n",
            "empty ticked box": "\n## Test plan\n- [x]\n",
            "item under the next heading": "\n## Test plan\n\n## Notes\n- [x] tidy\n",
            "item with no heading": "\n- [x] tidy\n",
            "commented out": "\n<!--\n## Test plan\n- [x] ran it\n-->\n",
            "inside a code fence": "\n```\n## Test plan\n- [x] ran it\n```\n",
        }.items():
            with self.subTest(name):
                self.assert_fails(NO_PLAN + extra, MISSING, files=CODE)

    def test_not_needed_with_a_reason_passes(self) -> None:
        for line in (
            "Test plan: n/a \u2014 renames a log message",
            "Test plan: n/a - renames a log message",
            "Test plan: N/A: renames a log message",
            "**Test plan:** not needed because it renames a log message",
            "## Test plan\nn/a - renames a log message",
        ):
            with self.subTest(line):
                self.assert_passes(NO_PLAN + "\n" + line + "\n", files=CODE)

    def test_not_needed_without_a_reason_fails(self) -> None:
        for line in (
            "Test plan: n/a",
            "Test plan: n/a -",
            "Test plan: n/a - <why no test is needed>",
            "Test plan: n/a - none",
            "Test plan: n/a - n/a",
            "## Test plan\nn/a",
            "`Test plan: n/a - an example`",
        ):
            with self.subTest(line):
                self.assert_fails(NO_PLAN + "\n" + line + "\n", MISSING, files=CODE)

    def test_ticked_item_with_follow_up_fails(self) -> None:
        body = NO_PLAN + "\n## Test plan\n- [x] live export, follow-up: #12\n"
        self.assert_fails(body, "line 5 is ticked but has a follow-up", files=CODE)

    def test_failure_message_can_be_pasted_back(self) -> None:
        """Following the printed advice must turn the check green."""
        printed = run_script(NO_PLAN, files=CODE).stdout
        self.assertIn(pr_gate.TEST_GUIDE_URL, printed)
        heading = next(l.strip() for l in printed.splitlines() if l.strip().startswith("## "))
        item = next(l.strip() for l in printed.splitlines() if l.strip().startswith("- [x]"))
        not_needed = next(l.strip() for l in printed.splitlines() if "n/a" in l)
        self.assert_passes(f"{NO_PLAN}\n{heading}\n{item}\n", files=CODE)
        filled = not_needed.split("<")[0] + "renames a log message"
        self.assert_passes(f"{NO_PLAN}\n{filled}\n", files=CODE)

    def test_line_break_in_a_file_name_stays_on_one_log_line(self) -> None:
        printed = run_script(NO_PLAN, files=["a\n::error::fake.py"]).stdout
        self.assertNotIn("\n::error", printed)

    def test_body_file_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "body.md"
            path.write_text(NO_PLAN, encoding="utf-8")
            command = [sys.executable, str(SCRIPT), "--body-file", str(path), "--files"]
            for files, expected in ((DOCS, 0), (CODE, 1)):
                with self.subTest(files):
                    result = subprocess.run([*command, *files], capture_output=True, check=False)
                    self.assertEqual(result.returncode, expected, result.stdout)

    def test_dependabot_needs_no_plan(self) -> None:
        self.assert_passes("Bumps x\n", author="dependabot[bot]", files=["package.json"])


class ChangedFilesTests(unittest.TestCase):
    """Reading the changed files from a stand-in for GitHub's compare API."""

    def setUp(self) -> None:
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                test.requests.append((self.path, self.headers.get("Authorization")))
                status, payload = test.replies.pop(0)
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.requests: list[tuple[str, str | None]] = []
        self.replies: list[tuple[int, object]] = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        self.env = {
            "GITHUB_API_URL": f"http://127.0.0.1:{server.server_port}",
            "GITHUB_REPOSITORY": "scholtzap/example",
            "GITHUB_TOKEN": "t0ken",
            "PR_BASE_SHA": "a" * 40,
            "PR_HEAD_SHA": "b" * 40,
        }
        for name, value in (("no_proxy", "*"), ("NO_PROXY", "*")):
            patcher = mock.patch.dict(os.environ, {name: value})
            patcher.start()
            self.addCleanup(patcher.stop)

    def gate(self, body: str) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, **self.env, "PR_BODY": body, "PR_AUTHOR": "scholtzap"}
        return subprocess.run(
            [sys.executable, str(SCRIPT)], env=env, capture_output=True, text=True, check=False
        )

    def test_asks_for_this_pull_requests_files(self) -> None:
        self.replies = [(200, {"files": [{"filename": "README.md"}]})]
        self.assertEqual(pr_gate.fetch_changed_files(self.env), ["README.md"])
        path, auth = self.requests[0]
        self.assertTrue(
            path.startswith(f"/repos/scholtzap/example/compare/{'a' * 40}...{'b' * 40}"), path
        )
        self.assertEqual(auth, "Bearer t0ken")

    def test_code_file_from_github_makes_the_gate_ask_for_a_plan(self) -> None:
        self.replies = [(200, {"files": [{"filename": "src/export.py"}]})]
        result = self.gate(NO_PLAN)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(MISSING, result.stdout)

    def test_code_renamed_to_a_doc_still_counts_as_code(self) -> None:
        self.replies = [
            (200, {"files": [{"filename": "docs/old.md", "previous_filename": "src/export.py"}]})
        ]
        self.assertEqual(self.gate(NO_PLAN).returncode, 1)

    def test_github_errors_do_not_block(self) -> None:
        for name, reply in {
            "forbidden": (403, {"message": "Resource not accessible by integration"}),
            "missing": (404, {"message": "Not Found"}),
            "not json": (200, b"<html>"),
            "no file list": (200, {"status": "ahead"}),
            "wrong shape": (200, [1, 2]),
        }.items():
            with self.subTest(name):
                self.replies = [reply, reply]
                result = self.gate(NO_PLAN)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("could not read", result.stdout)
                self.assertNotIn("t0ken", result.stdout + result.stderr)

    def test_one_failed_request_is_retried(self) -> None:
        self.replies = [(502, b"bad gateway"), (200, {"files": [{"filename": "a.py"}]})]
        self.assertEqual(pr_gate.fetch_changed_files(self.env), ["a.py"])

    def test_cut_off_list_of_docs_counts_as_unknown(self) -> None:
        docs = [{"filename": f"docs/{n}.md"} for n in range(pr_gate.COMPARE_FILE_LIMIT)]
        self.replies = [(200, {"files": docs})]
        self.assertIsNone(pr_gate.fetch_changed_files(self.env))

    def test_cut_off_list_with_code_still_counts_as_code(self) -> None:
        files = [{"filename": f"docs/{n}.md"} for n in range(pr_gate.COMPARE_FILE_LIMIT - 1)]
        self.replies = [(200, {"files": [*files, {"filename": "a.py"}]})]
        self.assertEqual(self.gate(NO_PLAN).returncode, 1)

    def test_missing_settings_make_no_request(self) -> None:
        for name in self.env:
            if name == "GITHUB_API_URL":
                continue
            with self.subTest(name):
                self.assertIsNone(pr_gate.fetch_changed_files({**self.env, name: ""}))
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
